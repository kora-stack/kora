"""Fichiers Excel : ce qui y va, et sous quelle forme.

Les fichiers sont relus ici par un autre logiciel que celui qui les écrit.
"""

import io
import re
import zipfile
from collections.abc import Sequence
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

import pytest
from pydantic import ConfigDict, Field, NaiveDatetime

from app.forme import Forme, ouvrir_les_champs, tous_les_champs
from app.tableur.cases import choisir_la_lecture
from app.tableur.classeur import Classeur, Colonne, Lignes
from tests.tableur import relire


class Genre(StrEnum):
    """Genres d'une séance, tels que le contrat les écrit."""

    avant_premiere = "avant_premiere"
    ordinaire = "ordinaire"


class Noms(Forme):
    """Noms de ce qu'une séance désigne."""

    film: str | None


class Affiche(Forme):
    """Un fichier joint."""

    nom: str


class Joints(Forme):
    """Fichiers d'une séance."""

    affiches: list[Affiche]


class Billet(Forme):
    """Une ligne d'une séance."""

    place: str
    prix: Decimal


class Seance(Forme):
    """Une séance de cinéma."""

    model_config = ConfigDict(extra="forbid")

    titre: str
    jour: date | None = None
    recette: Decimal | None = None
    places: int = 0
    complete: bool = False
    genre: Genre = Genre.ordinaire
    film: str | None = None
    affiches: list[str] = Field(default_factory=list[str])
    cachet: Decimal | None = Field(default=None, json_schema_extra={"x-droit": "seances.cachet"})
    billets: list[Billet] = Field(default_factory=list[Billet])
    noms: Noms = Noms(film=None)
    joints: Joints = Joints(affiches=[])


SEANCES = Classeur(
    "Séances",
    Seance,
    (
        Colonne("Titre", "titre"),
        Colonne("Jour", "jour"),
        Colonne("Recette", "recette"),
        Colonne("Places", "places"),
        Colonne("Complète", "complete"),
        Colonne("Genre", "genre", {"avant_premiere": "Avant-première", "ordinaire": "Ordinaire"}),
        Colonne("Film", "film"),
        Colonne("Affiches", "affiches"),
        Colonne("Cachet", "cachet"),
    ),
    (Lignes("Billets", "billets", (Colonne("Place", "place"), Colonne("Prix", "prix"))),),
)


def ecrire(*seances: Seance) -> dict[str, list[list[Any]]]:
    """Écrit des séances dans un fichier, et le relit.

    Args:
        *seances: Les séances.

    Returns:
        Les cases de chaque feuille.
    """
    return relire(SEANCES.ecrire(seances))


def test_plusieurs_choix_s_ecrivent_dans_une_case() -> None:
    class Cycle(Forme):
        """Plusieurs séances à la suite."""

        genres: list[Genre] | None

    noms = {"avant_premiere": "Avant-première", "ordinaire": "Ordinaire"}
    cycles = Classeur("Cycles", Cycle, (Colonne("Genres", "genres", noms),))
    deux = Cycle(genres=[Genre.avant_premiere, Genre.ordinaire])
    feuille = relire(cycles.ecrire([deux, Cycle(genres=None)]))["Cycles"]
    assert feuille[1:] == [[1, "Avant-première, Ordinaire"], [2, ""]]
    with pytest.raises(ValueError, match="« ordinaire » de « genres » n'a pas de nom"):
        Classeur("Cycles", Cycle, (Colonne("Genres", "genres", {"avant_premiere": "Avant"}),))
    # L'import couperait ce nom en deux.
    for nom in ("Ordinaire, en salle", "Ordinaire ; en salle", "Ordinaire\nen salle"):
        with pytest.raises(ValueError, match="sépare deux choix"):
            Classeur("Cycles", Cycle, (Colonne("Genres", "genres", noms | {"ordinaire": nom}),))


def test_chaque_valeur_garde_son_genre() -> None:
    feuilles = ecrire(
        Seance(
            titre="Le retour d'Awa",
            jour=date(2026, 12, 28),
            recette=Decimal("150000.50"),
            places=120,
            complete=True,
            genre=Genre.avant_premiere,
            film="0190",
            affiches=["a", "b"],
            noms=Noms(film="Bal poussière"),
            joints=Joints(affiches=[Affiche(nom="recto.pdf"), Affiche(nom="verso.pdf")]),
        ),
        Seance(titre="Sans rien"),
    )
    titres, pleine, vide = feuilles["Séances"]
    assert titres[:4] == ["N°", "Titre", "Jour", "Recette"]
    assert pleine == [
        1,
        "Le retour d'Awa",
        date(2026, 12, 28),
        150000.5,
        120,
        "Oui",
        "Avant-première",
        "Bal poussière",
        "recto.pdf, verso.pdf",
        "",
    ]
    assert vide == [2, "Sans rien", "", "", 0, "Non", "Ordinaire", "", "", ""]


@pytest.mark.parametrize("saisi", ["=1+1", '=HYPERLINK("http://mal.test")', "+225", "-3", "@SOMME"])
def test_un_texte_ne_devient_jamais_une_formule(saisi: str) -> None:
    contenu = SEANCES.ecrire([Seance(titre=saisi)])
    assert relire(contenu)["Séances"][1][1] == saisi
    assert b"<f>" not in _brut(contenu)
    # Sans cette marque, corriger la case dans Excel en ferait une formule.
    assert b'quotePrefix="1"' in _brut(contenu, "xl/styles.xml")


def test_un_nombre_ou_une_adresse_reste_un_texte() -> None:
    _, telephone, adresse = ecrire(Seance(titre="0707"), Seance(titre="https://a.test"))["Séances"]
    assert [telephone[1], adresse[1]] == ["0707", "https://a.test"]


class Colis(Forme):
    """Un colis, qui se pèse et se mesure."""

    code: str
    poids: Decimal | None
    duree: int
    prix: Decimal


COLIS = Classeur(
    "Colis",
    Colis,
    (
        Colonne("Code", "code"),
        Colonne("Poids", "poids", unite="kg", decimales=3),
        Colonne("Durée", "duree", unite="min"),
        Colonne("Prix", "prix"),
    ),
)


def test_l_unite_est_dans_le_titre_et_la_case_se_calcule() -> None:
    lourd = Colis(code="A", poids=Decimal("12.500"), duree=30, prix=Decimal("2.50"))
    contenu = COLIS.ecrire([lourd, Colis(code="B", poids=None, duree=5, prix=Decimal(3))])
    titres, plein, vide = relire(contenu)["Colis"]
    assert titres == ["N°", "Code", "Poids (kg)", "Durée (min)", "Prix"]
    assert plein == [1, "A", 12.5, 30, 2.5]
    assert vide == [2, "B", "", 5, 3]
    # Chaque colonne garde ses décimales : trois pour un poids, deux pour une somme.
    styles = _brut(contenu, "xl/styles.xml")
    assert b'formatCode="#,##0.000"' in styles
    assert b'"#,##0.00"' in styles or b'numFmtId="4"' in styles


def test_un_texte_trop_long_pour_une_case_est_coupe_et_le_dit() -> None:
    lu = ecrire(Seance(titre="é" * 40_000))["Séances"][1][1]
    assert len(lu) == 32_767
    assert lu.endswith("é… (coupé)")


def test_les_lignes_ont_leur_feuille_et_disent_a_qui_elles_sont() -> None:
    awa = [Billet(place="A1", prix=Decimal(2000)), Billet(place="A2", prix=Decimal(2000))]
    koffi = [Billet(place="B7", prix=Decimal("1500.5"))]
    feuilles = ecrire(
        Seance(titre="Matinée", billets=awa),
        Seance(titre="Vide"),
        Seance(titre="Soirée", billets=koffi),
    )
    assert feuilles["Billets"] == [
        ["N°", "Titre", "Place", "Prix"],
        [1, "Matinée", "A1", 2000],
        [1, "Matinée", "A2", 2000],
        [3, "Soirée", "B7", 1500.5],
    ]


def test_un_champ_reserve_n_a_pas_de_colonne_pour_qui_ne_le_voit_pas() -> None:
    seance = Seance(titre="Gala", cachet=Decimal(900000))
    # À la fin du bloc, les droits reviennent comme avant : le test suivant n'en hérite pas.
    with tous_les_champs():
        assert "Cachet" in ecrire(seance)["Séances"][0]
        ouvrir_les_champs(frozenset())
        assert "Cachet" not in ecrire(seance)["Séances"][0]
        assert "900000" not in str(ecrire(seance))
        ouvrir_les_champs(frozenset({"seances.cachet"}))
        assert ecrire(seance)["Séances"][1][-1] == 900000


def test_une_liste_vide_garde_ses_titres() -> None:
    assert ecrire() == {
        "Séances": [["N°", *(colonne.titre for colonne in SEANCES.colonnes)]],
        "Billets": [["N°", "Titre", "Place", "Prix"]],
    }


@pytest.mark.parametrize(
    ("titres", "attendus"),
    [
        (["Prêts / retours : été [1]?"], ["Prêts - retours - été (1)"]),
        (["Consultations du service de pédiatrie"], ["Consultations du service de pé…"]),
        (["Lots", "lots", "LOTS"], ["Lots", "lots (2)", "LOTS (3)"]),
        (["'Été'", "History", "???"], ["Été", "History (2)", "Feuille 3"]),
    ],
)
def test_une_feuille_a_un_nom_qu_excel_accepte(
    titres: Sequence[str], attendus: Sequence[str]
) -> None:
    principal, *autres = titres
    colonnes = (Colonne("Place", "place"),)
    lignes = tuple(Lignes(titre, "billets", colonnes) for titre in autres)
    classeur = Classeur(principal, Seance, (Colonne("Titre", "titre"),), lignes)
    assert list(relire(classeur.ecrire([]))) == attendus


@pytest.mark.parametrize(
    ("colonne", "refus"),
    [
        (Colonne("Prix", "prix"), "« prix » n'est pas un champ de Seance"),
        (Colonne("Billets", "billets"), "« billets »"),
        (Colonne("Genre", "genre", {"ordinaire": "Ordinaire"}), "« avant_premiere »"),
    ],
)
def test_une_colonne_fausse_se_voit_au_demarrage(colonne: Colonne, refus: str) -> None:
    with pytest.raises(ValueError, match=refus):
        Classeur("Séances", Seance, (colonne,))


def test_des_lignes_fausses_se_voient_au_demarrage() -> None:
    with pytest.raises(ValueError, match="« titre »"):
        Classeur("Séances", Seance, (), (Lignes("Titres", "titre", ()),))


def test_la_feuille_s_imprime_sur_la_largeur_d_une_page() -> None:
    feuille = _brut(SEANCES.ecrire([Seance(titre="Lagune")]))
    assert b'<pageSetUpPr fitToPage="1"/>' in feuille
    assert b'orientation="landscape"' in feuille
    assert b'fitToHeight="0"' in feuille


def test_un_nombre_a_six_decimales_tient_dans_sa_colonne() -> None:
    # Trop étroite, la case montrerait « ### » à la place du nombre.
    def largeur(debit: str) -> float:
        """Lit la largeur de la colonne quand elle porte ce nombre.

        Args:
            debit: Le nombre, écrit en chiffres.

        Returns:
            Sa largeur, en caractères.
        """
        colonnes = (Colonne("T", "titre"), Colonne("D", "recette", decimales=6))
        classeur = Classeur("Débits", Seance, colonnes)
        feuille = _brut(classeur.ecrire([Seance(titre="Lagune", recette=Decimal(debit))])).decode()
        return float(re.findall(r'<col min="3" max="3" width="([0-9.]+)"', feuille)[0])

    assert largeur("123456.643125") >= len("123 456,643125")
    assert largeur("123456") < largeur("123456.643125")


def _brut(contenu: bytes, membre: str = "xl/worksheets/sheet1.xml") -> bytes:
    """Lit un morceau d'un fichier Excel, tel qu'il est écrit.

    Args:
        contenu: Le fichier.
        membre: Le morceau.

    Returns:
        Son contenu.
    """
    with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
        return archive.read(membre)


def test_une_date_qu_excel_ne_connait_pas_reste_lisible() -> None:
    jours = [date(1857, 4, 15), date(26, 1, 5), date(1900, 3, 1)]
    lignes = ecrire(*(Seance(titre="x", jour=jour) for jour in jours))["Séances"][1:]
    assert [ligne[2] for ligne in lignes] == ["15/04/1857", "05/01/0026", date(1900, 3, 1)]


def test_un_nombre_trop_long_garde_ses_derniers_chiffres() -> None:
    lignes = ecrire(Seance(titre="x", places=9_007_199_254_740_991))["Séances"]
    assert lignes[1][4] == "9007199254740991"
    assert (
        ecrire(Seance(titre="x", places=-123_456_789_012_345))["Séances"][1][4] == -123456789012345
    )


def test_un_emoji_compte_pour_deux() -> None:
    texte = ecrire(Seance(titre="🚀" * 20_000))["Séances"][1][1]
    assert texte.endswith("🚀… (coupé)")
    assert len(texte.encode("utf-16-le")) // 2 <= 32_767


class SeanceFermee(Forme):
    """Une séance dont tous les billets sont réservés à un droit."""

    titre: str
    billets: list[Billet] | None = Field(json_schema_extra={"x-droit": "seances.billets"})


def test_un_groupe_de_lignes_reserve_n_a_pas_de_feuille() -> None:
    classeur = Classeur("Séances", SeanceFermee, (Colonne("Titre", "titre"),), SEANCES.lignes)
    vendus = [Billet(place="A1", prix=Decimal(500))]
    seances = [SeanceFermee(titre="Soir", billets=vendus), SeanceFermee(titre="Nuit", billets=None)]
    with tous_les_champs():
        ouvrir_les_champs(frozenset())
        assert list(relire(classeur.ecrire(seances))) == ["Séances"]
        ouvrir_les_champs(frozenset({"seances.billets"}))
        assert len(relire(classeur.ecrire(seances))["Billets"]) == 2


class Consultation(Forme):
    """Une consultation : ses heures sont celles du lieu."""

    debut: NaiveDatetime
    duree: time | None = None


def test_une_heure_reste_une_heure_dans_excel() -> None:
    classeur = Classeur(
        "Consultations", Consultation, (Colonne("Début", "debut"), Colonne("Durée", "duree"))
    )
    debuts = [
        datetime(2026, 3, 12, 20, 30),  # noqa: DTZ001
        # Excel ne distingue pas minuit d'une date seule : l'heure s'écrit alors en lettres.
        datetime(2026, 3, 12),  # noqa: DTZ001
        datetime(1857, 4, 15, 8, 5),  # noqa: DTZ001
    ]
    consultations = [Consultation(debut=debut, duree=time(0, 45)) for debut in debuts]
    lignes = relire(classeur.ecrire(consultations))["Consultations"][1:]
    assert [ligne[2] for ligne in lignes] == [time(0, 45)] * 3
    lus = [ligne[1] for ligne in lignes]
    assert lus[0] == debuts[0]
    assert [str(lu).replace("\u00a0", " ") for lu in lus[1:]] == [
        "12/03/2026 à 0 h 00",
        "15/04/1857 à 8 h 05",
    ]
    # Ce qui s'exporte se relit.
    lire = choisir_la_lecture({NaiveDatetime}, {})
    assert lire is not None
    assert [lire(lu) for lu in lus] == debuts
