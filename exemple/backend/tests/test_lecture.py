"""Lecture d'un fichier Excel reçu : les vrais, et ceux qui cherchent à nuire."""

import io
import zipfile
from collections.abc import Callable
from datetime import date
from typing import Any, cast

import pytest
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]

from app.tableur import lecture
from app.tableur.lecture import FichierRefuseError, ouvrir

FEUILLE = "xl/worksheets/sheet1.xml"


def classeur(remplir: Callable[[Any], None]) -> bytes:
    """Écrit un fichier Excel d'une feuille.

    Args:
        remplir: Y écrit, comme le ferait une personne.

    Returns:
        Le fichier.
    """
    sortie = io.BytesIO()
    with cast("Any", Workbook(sortie, {"in_memory": True})) as fichier:
        remplir(fichier)
    return sortie.getvalue()


def remplacer(contenu: bytes, membre: str, par: bytes) -> bytes:
    """Change un morceau d'un fichier Excel, comme le ferait quelqu'un qui veut nuire.

    Args:
        contenu: Le fichier.
        membre: Le morceau.
        par: Ce qui le remplace.

    Returns:
        Le nouveau fichier.
    """
    sortie = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(contenu)) as avant,
        zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED) as apres,
    ):
        for nom in avant.namelist():
            apres.writestr(nom, par if nom == membre else avant.read(nom))
    return sortie.getvalue()


def feuille(cases: str, entete: str = "") -> bytes:
    """Écrit une feuille à la main, dans un fichier par ailleurs ordinaire.

    Args:
        cases: Ses lignes, en XML.
        entete: Ce qui vient avant, en XML.

    Returns:
        Le fichier.
    """
    espace = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    texte = f"{entete}<worksheet {espace}><sheetData>{cases}</sheetData></worksheet>"
    ordinaire = classeur(lambda fichier: fichier.add_worksheet("Films").write(0, 0, "Titre"))
    return remplacer(ordinaire, FEUILLE, texte.encode())


def test_lit_chaque_feuille_avec_ses_types() -> None:
    def remplir(fichier: Any) -> None:  # noqa: ANN401
        """Écrit deux feuilles.

        Args:
            fichier: Le fichier en cours.
        """
        films, billets = fichier.add_worksheet("Films"), fichier.add_worksheet("Billets")
        films.write_row(1, 0, ["Lagune", 12, 2500.5, True])
        films.write_datetime(1, 4, date(2026, 12, 28), fichier.add_format({"num_format": 14}))
        films.write_formula(2, 1, "=6*7", None, 42)
        billets.write(0, 0, "A 12")

    lues = ouvrir(classeur(remplir))
    assert list(lues) == ["Films", "Billets"]
    # La première ligne, vide, compte : une faute se montre avec le numéro qu'Excel affiche.
    assert lues["Films"][0] == ["", "", "", "", ""]
    assert lues["Films"][1] == ["Lagune", 12, 2500.5, True, date(2026, 12, 28)]
    assert lues["Films"][2][1] == 42
    assert lues["Billets"] == [["A 12"]]


def test_des_cases_sans_place_se_suivent() -> None:
    # Certains logiciels n'écrivent pas « A1 » : la case suit la précédente.
    lues = ouvrir(feuille("<row><c><v>1</v></c><c><v>2</v></c></row><row><c><v>3</v></c></row>"))
    assert lues["Films"] == [[1, 2], [3, ""]]


@pytest.mark.parametrize(
    "contenu", [b"", b"bonjour", b"PK\x03\x04coupe", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" * 99]
)
def test_refuse_ce_qui_n_est_pas_un_classeur(contenu: bytes) -> None:
    with pytest.raises(FichierRefuseError, match="mot de passe"):
        ouvrir(contenu)


@pytest.mark.parametrize(
    "cases",
    [
        '<row r="1"><c r="1A"><v>1</v></c></row>',
        '<row r="1"><c r="A1" t="s"><v>un</v></c></row>',
        '<row r="1"><c r="A1"><v>1</v></row>',
    ],
)
def test_refuse_une_feuille_abimee(cases: str) -> None:
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(feuille(cases))


def test_refuse_un_fichier_trop_lourd() -> None:
    with pytest.raises(FichierRefuseError, match="5 Mo"):
        ouvrir(b"P" * (lecture.TAILLE_MAXIMALE + 1))


def test_refuse_une_archive_qui_se_deplie_sans_fin() -> None:
    contenu = feuille(f"<row><c><v>1</v></c></row>{' ' * (lecture._DEPLIE + 1)}")  # pyright: ignore[reportPrivateUsage]
    assert len(contenu) < 200_000
    with pytest.raises(FichierRefuseError, match="trop lourd une fois ouvert"):
        ouvrir(contenu)


def test_refuse_une_case_au_bout_de_la_feuille() -> None:
    with pytest.raises(FichierRefuseError, match="ligne 1048576"):
        ouvrir(
            feuille(
                '<row r="1"><c r="XFD1"><v>1</v></c></row><row><c r="A1048576"><v>1</v></c></row>'
            )
        )


def test_une_mise_en_forme_au_bout_de_la_feuille_ne_gene_pas() -> None:
    # Une colonne coloriée en entier : Excel écrit une case vide tout en bas.
    vide = '<row r="1048576"><c r="XFD1048576" s="0"/></row>'
    assert ouvrir(feuille(f'<row r="1"><c r="A1"><v>1</v></c></row>{vide}'))["Films"] == [[1]]


def test_refuse_un_long_texte_cite_partout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lecture, "_LETTRES", 100_000)

    def remplir(fichier: Any) -> None:  # noqa: ANN401
        """Écrit deux cents fois le même texte, que le fichier ne contient qu'une fois.

        Args:
            fichier: Le fichier en cours.
        """
        films = fichier.add_worksheet("Films")
        for rang in range(200):
            films.write_string(rang, 0, "x" * 1000)

    with pytest.raises(FichierRefuseError, match="trop de texte"):
        ouvrir(classeur(remplir))


def test_refuse_un_fichier_qui_definit_ses_mots() -> None:
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(feuille("<row><c><v>&a;</v></c></row>", '<!DOCTYPE x [<!ENTITY a "1">]>'))


def test_une_formule_en_erreur_n_est_pas_prise_pour_une_case_vide() -> None:
    with pytest.raises(FichierRefuseError, match="La case B2 contient une formule en erreur"):
        ouvrir(feuille('<row r="2"><c r="B2" t="e"><f>NA()</f><v>#N/A</v></c></row>'))


@pytest.mark.parametrize("membre", [FEUILLE, "xl/sharedStrings.xml", "xl/_rels/workbook.xml.rels"])
def test_aucun_morceau_n_echappe_a_la_mesure(membre: str) -> None:
    # Une lettre devant le XML : ce n'en est plus, et il ne se mesure pas. Il ne se lit donc pas.
    entier = classeur(lambda fichier: fichier.add_worksheet("Films").write(0, 0, "Titre"))
    with zipfile.ZipFile(io.BytesIO(entier)) as archive:
        contenu = archive.read(membre)
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(remplacer(entier, membre, b"x" + contenu))


def test_une_image_ne_gene_pas() -> None:
    entier = io.BytesIO(
        classeur(lambda fichier: fichier.add_worksheet("Films").write(0, 0, "Titre"))
    )
    with zipfile.ZipFile(entier, "a") as archive:
        archive.writestr("xl/media/image1.png", b"\x89PNG\r\n\x1a\n" + bytes(1000))
    assert ouvrir(entier.getvalue()) == {"Films": [["Titre"]]}


def test_refuse_deux_morceaux_du_meme_nom() -> None:
    # Celui qui se mesure ne serait pas forcément celui qui se lit.
    sortie = io.BytesIO(feuille("<row><c><v>1</v></c></row>"))
    with pytest.warns(UserWarning, match="Duplicate"), zipfile.ZipFile(sortie, "a") as archive:
        archive.writestr(FEUILLE, "<worksheet/>")
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(sortie.getvalue())


def test_refuse_trop_de_balises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lecture, "_BALISES", 1000)
    with pytest.raises(FichierRefuseError, match="trop lourd une fois ouvert"):
        ouvrir(feuille("<row/>" * 1001))


def test_refuse_des_balises_l_une_dans_l_autre() -> None:
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(feuille("<a>" * 70 + "</a>" * 70))


def test_refuse_une_balise_sans_fin() -> None:
    attributs = " ".join(f'a{rang}=""' for rang in range(300_000))
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(feuille(f"<row {attributs}/>"))


def test_un_numero_de_texte_demesure() -> None:
    with pytest.raises(FichierRefuseError, match="ne se lit pas"):
        ouvrir(feuille(f'<row><c t="s"><v>{"0" * 1000}</v></c></row>'))


@pytest.mark.parametrize("valeur", ["", "<v/>", "<v></v>"])
def test_une_formule_jamais_calculee_n_est_pas_prise_pour_une_case_vide(valeur: str) -> None:
    with pytest.raises(FichierRefuseError, match="La case B2 contient une formule sans résultat"):
        ouvrir(feuille(f'<row r="2"><c r="B2"><f>A1</f>{valeur}</c></row>'))


def test_une_formule_peut_rendre_un_texte_vide() -> None:
    vide = '<row r="1"><c r="A1"><v>1</v></c><c r="B1" t="str"><f>""</f><v></v></c></row>'
    assert ouvrir(feuille(vide))["Films"] == [[1, ""]]
