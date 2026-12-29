"""Documents imprimés : ce qu'ils montrent, ce qu'ils cachent, et leurs pages."""

import io
import re
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from datetime import time as heure
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
from pydantic import Field
from pypdf import PdfReader
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from sqlalchemy.ext.asyncio import AsyncSession

from app import projet
from app.base.connexion import Base
from app.comptes.acces import connecte
from app.erreurs import ProblemeError
from app.forme import Forme, ouvrir_les_champs, tous_les_champs
from app.impression import entete as module_entete
from app.impression import rendu
from app.impression.document import (
    Champs,
    Format,
    Impression,
    Piece,
    Signatures,
    Tableau,
    Texte,
    Total,
    Validations,
)
from app.impression.entete import Entete, entete_du_projet
from app.impression.rendu import Accord, Suivi, dessiner, ecrire_la_valeur, nommer
from app.impression.sortie import SortiePdf, fabriquer
from app.tableur.classeur import Colonne
from app.travaux.travail import Travail
from tests.papier import lire_les_pages
from tests.scene import Scene, connecter
from tests.test_circuits_routes import TABLE, Clinique
from tests.test_circuits_routes import clinique as clinique
from tests.test_remplacants import choisir

ADRESSE = "/api/billets/pdf"
LE = datetime(2026, 12, 28, 15, 5, tzinfo=UTC)
THEATRE = Entete("Théâtre Lagune", ("Rue des Jardins, Abidjan", "Tél. 27 22 00 00 00"))


class Genre(StrEnum):
    """Genre d'un billet."""

    PLEIN = "plein"
    ENFANT = "enfant"


class Place(Forme):
    """Une place d'un billet."""

    rang: str
    nombre: int
    prix: Decimal
    remise: Decimal | None = Field(default=None, json_schema_extra={"x-droit": "billets.remise"})


class Billet(Forme):
    """Un billet de théâtre."""

    id: UUID
    numero: str
    client: str
    jour: date
    note: str | None
    marge: Decimal | None = Field(default=None, json_schema_extra={"x-droit": "billets.marge"})
    places: list[Place]
    montant: Decimal
    genre: Genre = Genre.PLEIN


PIECES: tuple[Piece, ...] = (
    Champs(
        (
            Colonne("Client", "client"),
            Colonne("Date", "jour"),
            Colonne("Note", "note"),
            Colonne("Marge", "marge"),
        )
    ),
    Tableau(
        "Places",
        "places",
        (
            Colonne("Rang", "rang"),
            Colonne("Remise", "remise"),
            Colonne("Nombre", "nombre"),
            Colonne("Prix", "prix"),
        ),
        totaux=("nombre", "prix"),
    ),
    Total("À payer", "montant"),
    Total("Marge du théâtre", "marge"),
    Validations("billets"),
    Texte("Merci de votre visite."),
    Signatures(("La caisse", "Le client")),
)
BILLET = Impression("Billet", Billet, "numero", PIECES)


def billet(lignes: int = 2, **changements: object) -> Billet:
    """Donne un billet.

    Args:
        lignes: Nombre de ses places.
        **changements: Ses autres champs.

    Returns:
        Le billet.
    """
    champs: dict[str, Any] = {
        "id": UUID(int=1),
        "numero": "B-12",
        "client": "Awa Koné",
        "jour": date(2026, 12, 31),
        "note": None,
        "marge": Decimal(777),
        "places": [
            Place(rang=f"Rang {rang}", nombre=2, prix=Decimal(12_500), remise=Decimal(333))
            for rang in range(lignes)
        ],
        "montant": Decimal(25_000),
    }
    return Billet.model_validate(champs | changements)


def imprimer(
    element: Billet, format: Format = Format.A4, *, suivi: Suivi | None = None
) -> list[str]:
    """Imprime un billet.

    Args:
        element: Le billet.
        format: Le papier.
        suivi: Où il en est dans son circuit.

    Returns:
        Le texte de chaque page.
    """
    return lire_les_pages(dessiner(BILLET, element, THEATRE, le=LE, format=format, suivi=suivi))


@pytest.mark.parametrize(
    ("valeur", "ecrit"),
    [
        (None, ""),
        (True, "Oui"),
        (False, "Non"),
        (0, "0"),
        (12_500, "12 500"),
        (-1_250, "-1 250"),
        (Decimal("12500.00"), "12 500"),
        (Decimal("1234567.50"), "1 234 567,50"),
        (Decimal(99_999_999_999_999), "99 999 999 999 999"),
        (Decimal("0.125"), "0,125"),
        (Decimal("-0.00"), "0"),
        (Decimal("1E+3"), "1 000"),
        (date(2026, 1, 5), "05/01/2026"),
        (date(1, 1, 5), "05/01/0001"),
        (heure(8, 5), "8 h 05"),
        (datetime(2026, 3, 12, 20, 30), "12/03/2026 à 20 h 30"),  # noqa: DTZ001
        (" Awa\0 Koné ", "Awa Koné"),
    ],
)
def test_une_valeur_s_ecrit_comme_elle_se_lit(valeur: object, ecrit: str) -> None:
    assert ecrire_la_valeur(valeur).replace("\u00a0", " ") == ecrit


@pytest.mark.parametrize(
    ("valeur", "colonne", "ecrit"),
    [
        (Decimal("37.8"), Colonne("Température", "t", unite="°C", decimales=1), "37,8 °C"),
        (Decimal("12.500"), Colonne("Poids", "p", unite="kg", decimales=3), "12,5 kg"),
        (Decimal("18.0"), Colonne("Remise", "r", unite="%", decimales=1), "18 %"),
        (Decimal("1250.25"), Colonne("Indice", "i", decimales=2), "1 250,25"),
        (30, Colonne("Durée", "d", unite="min"), "30 min"),
        (None, Colonne("Durée", "d", unite="min"), ""),
        # Une somme d'argent montre ses centimes quand une autre en a, un nombre jamais.
        (Decimal(18), Colonne("Remise", "r", unite="%", decimales=1), "18 %"),
        (Decimal(18), Colonne("Prix", "p"), "18,00"),
    ],
)
def test_un_nombre_s_ecrit_avec_son_unite(valeur: object, colonne: Colonne, ecrit: str) -> None:
    lu = ecrire_la_valeur(valeur, centimes=True, colonne=colonne)
    # L'unité ne passe pas seule à la ligne.
    assert " " not in lu
    assert lu.replace("\u00a0", " ") == ecrit


class Mesure(Forme):
    """Une ligne d'une pesée."""

    poids: Decimal
    prix: Decimal


class Pesee(Forme):
    """Une pesée, avec ses mesures."""

    numero: str
    humidite: Decimal
    mesures: list[Mesure]


def test_les_decimales_d_un_nombre_ne_donnent_pas_de_centimes_aux_sommes() -> None:
    impression = Impression(
        "Pesée",
        Pesee,
        "numero",
        (
            Champs((Colonne("Humidité", "humidite", unite="%", decimales=1),)),
            Tableau(
                "Mesures",
                "mesures",
                (Colonne("Poids", "poids", unite="kg", decimales=1), Colonne("Prix", "prix")),
                totaux=("poids", "prix"),
            ),
        ),
    )
    mesures = [Mesure(poids=Decimal("12.5"), prix=Decimal(2000))] * 2
    element = Pesee(numero="P-1", humidite=Decimal("11.5"), mesures=mesures)
    (texte,) = lire_les_pages(dessiner(impression, element, THEATRE, le=LE))
    for attendu in ("11,5 %", "12,5 kg", "25 kg", "2 000", "4 000"):
        assert attendu in texte
    assert ",00" not in texte


@pytest.mark.parametrize("format", list(Format))
def test_un_document_montre_tout_ce_que_le_module_a_choisi(format: Format) -> None:
    accord = Accord("Fatou Diallo", datetime(2026, 12, 28, 9, 5, tzinfo=UTC))
    (texte,) = imprimer(billet(), format, suivi=Suivi("Validé", (accord,)))
    for attendu in (
        "Théâtre Lagune",
        "Rue des Jardins, Abidjan",
        "Billet B-12",
        "Client",
        "Awa Koné",
        "31/12/2026",
        "Rang 0",
        "Rang 1",
        "12 500",
        "À payer",
        "25 000",
        "Validations",
        "État",
        "Validé",
        "Fatou Diallo",
        "28/12/2026 à 9 h 05",
        "Merci de votre visite.",
        "La caisse",
        "Imprimé le 28/12/2026 à 15 h 05",
    ):
        assert attendu in texte
    # Un champ vide n'a pas de titre tout seul.
    assert "Note" not in texte


@pytest.mark.parametrize("format", list(Format))
def test_un_champ_reserve_ne_s_imprime_que_pour_qui_peut_le_voir(format: Format) -> None:
    with tous_les_champs():
        (ouvert,) = imprimer(billet(), format)
        ouvrir_les_champs(frozenset())
        (ferme,) = imprimer(billet(), format)
        # Une somme cachée ne se devine pas non plus aux centimes des autres.
        (autre,) = imprimer(billet(marge=Decimal("777.50")), format)
    assert "777" in ouvert
    assert "333" in ouvert
    for cache in ("777", "333", "Marge", "Remise"):
        assert cache not in ferme
    assert autre == ferme


@pytest.mark.parametrize("format", list(Format))
def test_ce_qu_une_personne_saisit_reste_du_texte(format: Format) -> None:
    saisi = '<b>Awa</b> & "Fils" <para> <img src="/etc/passwd"/> &amp;'
    (texte,) = imprimer(billet(client=saisi, numero="<i>1</i>"), format)
    assert saisi in texte
    assert "Billet <i>1</i>" in texte


def test_les_centimes_se_montrent_partout_ou_nulle_part() -> None:
    (francs,) = imprimer(billet())
    assert ",00" not in francs
    (euros,) = imprimer(billet(montant=Decimal("25000.50")))
    assert "12 500,00" in euros
    assert "25 000,50" in euros
    # Quatre places restent quatre places.
    assert "4 25 000,00" in euros
    assert "4,00" not in euros


def test_un_long_tableau_continue_avec_ses_titres() -> None:
    pages = imprimer(billet(150))
    assert len(pages) > 2
    for numero, page in enumerate(pages, 1):
        assert f"{numero} / {len(pages)}" in page
        assert "Imprimé le" in page
    tableaux = [page for page in pages if "12 500" in page]
    assert all("Rang Remise Nombre Prix" in page for page in tableaux)
    assert sum(page.count("Rang ") for page in pages) == 150 + len(tableaux)
    # Le total ne reste pas seul en haut d'une page.
    (derniere,) = (page for page in pages if "1 875 000" in page)
    assert "Rang 149" in derniere
    assert "Total" in derniere


def test_le_total_n_est_jamais_seul() -> None:
    # Quel que soit l'endroit où la page finit.
    for nombre in range(25, 60):
        for page in imprimer(billet(nombre)):
            if f"{nombre * 12_500:,}".replace(",", " ") in page:
                assert f"Rang {nombre - 1} " in page


def test_un_recu_tient_sur_une_page_a_sa_mesure() -> None:
    hauteurs: list[float] = []
    for nombre in (0, 2, 200):
        pdf = dessiner(BILLET, billet(nombre), THEATRE, le=LE, format=Format.RECU)
        (page,) = PdfReader(io.BytesIO(pdf)).pages
        assert float(page.mediabox.width) == pytest.approx(80 * mm)
        hauteurs.append(float(page.mediabox.height))
    assert hauteurs[0] < hauteurs[1] < hauteurs[2]


def test_un_recu_demesure_continue_sur_une_autre_page() -> None:
    pages = imprimer(billet(1500), Format.RECU)
    assert len(pages) > 1
    assert "Rang 1499" in pages[-1]


@pytest.mark.parametrize("format", list(Format))
@pytest.mark.parametrize(
    "texte", ["mot " * 8000, "x" * 3000, "a\nb\n" * 400, "ɛ ɔ ŋ é œ € « »", "دعوة 🎭 招待"]
)
def test_un_texte_difficile_ne_casse_rien(format: Format, texte: str) -> None:
    places = [Place(rang=texte, nombre=1, prix=Decimal(1), remise=None)]
    pages = imprimer(billet(note=texte, client=texte, numero=texte[:500], places=places), format)
    assert "Merci de votre visite." in " ".join(pages)


@pytest.mark.parametrize("format", list(Format))
def test_un_texte_enorme_se_dessine_en_quelques_secondes(format: Format) -> None:
    texte = "\n".join(f"ligne {rang}" for rang in range(5000))
    places = [Place(rang=texte, nombre=1, prix=Decimal(1))]
    debut = time.perf_counter()
    pages = imprimer(billet(note=texte, places=places), format)
    # D'un seul bloc, il y faudrait plusieurs minutes.
    assert time.perf_counter() - debut < 30
    tout = " ".join(pages)
    for rang in (0, 9, 10, 11, 4999):
        assert len(re.findall(rf"ligne {rang}\b", tout)) == 2


def test_un_long_texte_garde_tous_ses_mots_dans_l_ordre() -> None:
    mots = [f"mot{rang}" for rang in range(2000)]
    places = [Place(rang=" ".join(mots), nombre=1, prix=Decimal(1))]
    for format in Format:
        tout = " ".join(imprimer(billet(places=places), format))
        assert re.findall(r"\bmot\d+", tout) == mots


@pytest.mark.parametrize("format", list(Format))
def test_un_document_demesure_est_refuse_en_le_disant(format: Format) -> None:
    places = [Place(rang="a\n" * 5000, nombre=1, prix=Decimal(1))] * 10
    with pytest.raises(ProblemeError, match="trop long à imprimer"):
        imprimer(billet(places=places), format)


@pytest.mark.parametrize("format", list(Format))
def test_une_lettre_que_la_police_n_a_pas_se_voit(format: Format) -> None:
    (texte,) = imprimer(billet(client="Awa 招 🎭\ufe0f\tKoné e\u0301"), format)
    assert "Awa � � Koné é" in texte


@pytest.mark.parametrize("format", list(Format))
def test_une_tres_grande_somme_n_est_jamais_coupee(format: Format) -> None:
    grande = Decimal("99999999999999.99")
    places = [Place(rang="Balcon", nombre=1, prix=grande)]
    (texte,) = imprimer(billet(montant=grande, places=places), format)
    assert texte.count("99 999 999 999 999,99") == 3


class Bilan(Forme):
    """Un bilan de douze mois."""

    id: UUID
    nom: str
    mois: list[Place]


def test_beaucoup_de_colonnes_de_sommes_tiennent_sur_la_feuille() -> None:
    colonnes = tuple(Colonne(f"Mois {rang}", "prix") for rang in range(12))
    tableau = Tableau("Mois", "mois", (*colonnes, Colonne("Rang", "rang")), totaux=("prix",))
    impression = Impression("Bilan", Bilan, "nom", (tableau,))
    lignes = [Place(rang="Parterre", nombre=1, prix=Decimal("12345678.90"))] * 2
    bilan = Bilan(id=UUID(int=1), nom="2026", mois=lignes)
    (texte,) = lire_les_pages(dessiner(impression, bilan, THEATRE, le=LE))
    assert texte.count("12 345 678,90") == 24
    # La première colonne est additionnée : le mot « Total » y est quand même.
    assert "Total : 24 691 357,80" in texte
    assert texte.count("24 691 357,80") == 12


def test_la_police_a_les_lettres_des_langues_du_pays() -> None:
    (texte,) = imprimer(billet(client="Bɛlɛ Ŋɔnŋɔ, N'Guessan Œuvre"))
    assert "Bɛlɛ Ŋɔnŋɔ, N'Guessan Œuvre" in texte


def test_un_document_sans_ligne_n_a_pas_de_tableau() -> None:
    (texte,) = imprimer(billet(0))
    assert "Places" not in texte
    # Ce module n'a pas de circuit.
    assert "Validations" not in texte


def test_plusieurs_documents_se_dessinent_en_meme_temps(monkeypatch: pytest.MonkeyPatch) -> None:
    # ReportLab ne protège pas ses polices : deux dessins ensemble ne ratent qu'une fois sur mille.
    ensemble: list[int] = []
    composer = rendu._Dessin.composer  # pyright: ignore[reportPrivateUsage]
    en_cours = 0

    def suivre(*arguments: Any) -> bytes:  # noqa: ANN401
        """Note combien de dessins sont en cours.

        Args:
            *arguments: Ceux du dessin.

        Returns:
            Le PDF.
        """
        nonlocal en_cours
        en_cours += 1
        ensemble.append(en_cours)
        time.sleep(0.01)
        try:
            return composer(*arguments)
        finally:
            en_cours -= 1

    monkeypatch.setattr(rendu._Dessin, "composer", suivre)  # pyright: ignore[reportPrivateUsage]
    clients = [f"Personne {rang}" for rang in range(24)]
    with ThreadPoolExecutor(8) as fils:
        rendus = list(fils.map(imprimer, [billet(40, client=client) for client in clients]))
    for client, pages in zip(clients, rendus, strict=True):
        assert client in pages[0]
        assert "Rang 39" in " ".join(pages)
    assert ensemble == [1] * len(clients)


def test_un_nombre_nomme_le_document_avec_son_unite() -> None:
    pesee = Colonne("Poids", "montant", unite="kg", decimales=3)
    impression = Impression("Pesée", Billet, "montant", (Champs((pesee,)),))
    assert nommer(impression, billet(montant=Decimal("12.500"))) == "12,5\u00a0kg"


@pytest.mark.parametrize(
    ("nom", "pieces", "raison"),
    [
        ("code", (), "« code » n'est pas un champ de Billet"),
        ("numero", (Champs((Colonne("Salle", "salle"),)),), "« salle » n'est pas un champ"),
        ("numero", (Total("Somme", "somme"),), "« somme » n'est pas un champ"),
        ("numero", (Tableau("Client", "client", ()),), "« client » ne porte pas de lignes"),
        ("numero", (Tableau("P", "places", (Colonne("S", "siege"),)),), "« siege » n'est pas"),
        ("numero", (Tableau("P", "places", (), totaux=("prix",)),), "« prix » n'a pas de colonne"),
        # Leurs champs réservés seraient dans le titre.
        ("places", (), "« places » ne peut pas nommer un élément"),
        ("genre", (), "« genre » ne peut pas nommer un élément"),
    ],
)
def test_une_description_fausse_se_voit_au_demarrage(
    nom: str, pieces: tuple[Piece, ...], raison: str
) -> None:
    with pytest.raises(ValueError, match=raison):
        Impression("Billet", Billet, nom, pieces)


def poser_un_logo(dossier: Path) -> Path:
    """Écrit une petite image PNG.

    Args:
        dossier: Où l'écrire.

    Returns:
        Le fichier.
    """
    from PIL import Image

    logo = dossier / "logo.png"
    Image.new("RGBA", (60, 20), (11, 110, 79, 128)).save(logo)
    return logo


@pytest.mark.parametrize("format", list(Format))
def test_le_logo_s_imprime(format: Format, tmp_path: Path) -> None:
    entete = Entete("Théâtre", logo=poser_un_logo(tmp_path))
    pdf = dessiner(BILLET, billet(), entete, le=LE, format=format)
    assert len(PdfReader(io.BytesIO(pdf)).pages[0].images) == 1


def test_une_photo_choisie_comme_logo_est_reduite(tmp_path: Path) -> None:
    from PIL import Image

    logo = tmp_path / "logo.jpg"
    Image.effect_noise((3000, 2000), 80).convert("RGB").save(logo)
    assert logo.stat().st_size > 2_000_000
    lu = module_entete.lire_le_logo(logo)
    assert (lu.largeur, lu.hauteur) == (600, 400)
    pdf = dessiner(BILLET, billet(), Entete("Théâtre", logo=logo), le=LE)
    assert len(pdf) < 1_000_000
    # Un nouveau logo du même nom se voit sans redémarrer.
    Image.new("RGB", (30, 10)).save(logo)
    assert module_entete.lire_le_logo(logo).largeur == 30


def test_des_coordonnees_sans_virgule_sont_une_ligne(monkeypatch: pytest.MonkeyPatch) -> None:
    lire = module_entete._lire_les_coordonnees  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(projet, "COORDONNEES", "Rue des Jardins", raising=False)
    assert lire() == ("Rue des Jardins",)
    monkeypatch.setattr(projet, "COORDONNEES", ["Rue des Jardins", "Abidjan"])
    assert lire() == ("Rue des Jardins", "Abidjan")


def test_le_pdf_ne_nomme_que_qui_le_donne() -> None:
    lu = PdfReader(io.BytesIO(dessiner(BILLET, billet(), THEATRE, le=LE))).metadata
    assert lu is not None
    assert (lu.author, lu.creator, lu.title) == (THEATRE.nom, THEATRE.nom, "Billet B-12")


def test_un_logo_absent_ou_d_un_autre_genre_se_voit_au_demarrage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trouver = module_entete._trouver_le_logo  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(projet, "__file__", str(tmp_path / "projet.py"))
    monkeypatch.setattr(projet, "LOGO", "", raising=False)
    assert trouver() is None
    logo = poser_un_logo(tmp_path)
    monkeypatch.setattr(projet, "LOGO", logo.name)
    assert trouver() == logo
    assert ImageReader(logo).getSize() == (60, 20)
    (tmp_path / "logo.svg").write_text("<svg/>")
    (tmp_path / "abime.png").write_bytes(b"ceci n'est pas une image")
    for nom in ("absent.png", "logo.svg", "abime.png"):
        monkeypatch.setattr(projet, "LOGO", nom)
        with pytest.raises(ValueError, match="Posez un fichier PNG ou JPEG"):
            trouver()


def lire_l_entete(scene: Scene, client: UUID) -> Entete:
    """Lit l'en-tête que reçoit un client.

    Args:
        scene: L'application.
        client: Le client.

    Returns:
        L'en-tête.
    """

    async def travail(base: Base) -> Entete:
        """Ouvre la session du client.

        Args:
            base: La base ouverte.

        Returns:
            L'en-tête.
        """
        async with base.session(client) as session:
            return await entete_du_projet(session)

    return scene.faire(travail)


def test_chaque_client_met_son_nom_en_haut(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(projet, "RESOLUTION", "aucune")
    assert lire_l_entete(scene, scene.acme).nom == projet.NOM
    monkeypatch.setattr(projet, "RESOLUTION", "sous-domaine")
    noms = {lire_l_entete(scene, client).nom for client in (scene.acme, scene.globex)}
    assert len(noms) == 2
    assert projet.NOM not in noms
    # Un client que la base ne connaît pas : le nom de l'application, et non une page sans nom.
    assert lire_l_entete(scene, uuid4()).nom == projet.NOM


@pytest.fixture
def visite(scene: Scene) -> Iterator[TestClient]:
    """Connecte une personne à une application qui imprime un billet.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """

    def brancher(api: FastAPI) -> None:
        """Ajoute la route qui l'imprime.

        Args:
            api: L'API.
        """

        async def imprimer_le_billet(sortie: SortiePdf) -> Response:
            """Imprime le billet.

            Args:
                sortie: Sortie de la demande.

            Returns:
                Le document.
            """
            return await sortie.rendre(BILLET, billet(numero='B/12: "gala"\r\n d\'été 🎭'))

        api.add_api_route(ADRESSE, imprimer_le_billet, dependencies=[connecte()])

    scene.inscrire()
    with scene.ouvrir(ajouter=brancher) as ouverte:
        connecter(ouverte)
        yield ouverte


def test_la_route_rend_un_pdf_que_le_navigateur_ouvre(visite: TestClient) -> None:
    recu = visite.get(ADRESSE)
    assert recu.status_code == 200
    assert recu.headers["content-type"] == "application/pdf"
    disposition = unquote(recu.headers["content-disposition"])
    assert disposition == "inline; filename*=UTF-8''Billet B 12 gala d'été 🎭.pdf"
    assert "default-src 'none'" in recu.headers["content-security-policy"]
    assert recu.headers["cache-control"] == "no-store"
    (texte,) = lire_les_pages(recu.content)
    # Connecté sans aucun droit : les champs réservés n'y sont pas.
    assert "Awa Koné" in texte
    assert "777" not in texte


def test_la_demande_choisit_le_papier(visite: TestClient) -> None:
    recu = visite.get(ADRESSE, params={"format": "recu"})
    (page,) = PdfReader(io.BytesIO(recu.content)).pages
    assert float(page.mediabox.width) == pytest.approx(80 * mm)
    assert visite.get(ADRESSE, params={"format": "a5"}).status_code == 422


class Depense(Forme):
    """Une dépense de la clinique, qui suit un circuit."""

    id: UUID
    objet: str


def lire_les_accords(clinique: Clinique, depense: UUID) -> str:
    """Imprime une dépense, et donne ce qui y est dit des validations.

    Args:
        clinique: La clinique.
        depense: La dépense.

    Returns:
        Les mots après « Validations ».
    """
    pieces = (Validations(TABLE, feminin=True), Texte("Fin"))
    impression = Impression("Dépense", Depense, "objet", pieces)

    async def travail(session: AsyncSession) -> bytes:
        """Fabrique le document.

        Args:
            session: Session de la personne.

        Returns:
            Le PDF.
        """
        return await fabriquer(session, impression, Depense(id=depense, objet="Groupe"))

    (texte,) = lire_les_pages(clinique.par("koffi", travail))
    return texte.partition("Validations ")[2].partition(" Fin")[0]


def test_les_validations_s_impriment_avec_leur_date(c: Clinique) -> None:
    c.regler()
    depense = c.saisir(montant=800_000)
    assert lire_les_accords(c, depense) == "État En préparation"
    demande = c.envoyer("koffi", depense).json()
    assert lire_les_accords(c, depense) == "État À valider"
    c.decider("awa", demande["id"])
    assert lire_les_accords(c, depense).startswith("État À valider Awa")
    c.accueillir("fatou", c.caisse)
    choisir(c, "mariam", "fatou")
    assert c.decider("fatou", demande["id"], numero=2).status_code == 200
    accords = lire_les_accords(c, depense)
    assert accords.startswith("État Validée")
    assert accords.index("Awa") < accords.index("Fatou, à la place de Mariam")
    # L'heure est celle de PostgreSQL.
    assert len(re.findall(r"\d\d/\d\d/\d{4} à \d+ h \d\d", accords)) == 2


def test_un_circuit_repris_depuis_le_debut_efface_les_validations(c: Clinique) -> None:
    c.regler()
    depense = c.saisir(montant=800_000)
    demande = c.envoyer("koffi", depense).json()
    c.decider("awa", demande["id"])
    assert "Awa" in lire_les_accords(c, depense)
    c.decider("mariam", demande["id"], "renvoie", numero=2, motif="Le devis manque")
    assert lire_les_accords(c, depense) == "État En préparation"


def test_un_element_refuse_ne_parait_pas_valide(c: Clinique) -> None:
    c.regler()
    depense = c.saisir(montant=800_000)
    demande = c.envoyer("koffi", depense).json()
    c.decider("awa", demande["id"])
    c.decider("mariam", demande["id"], "refuse", numero=2, motif="Trop cher")
    # Awa l'avait acceptée : son nom seul ferait croire que la dépense l'est.
    assert lire_les_accords(c, depense).startswith("État Refusée Awa")


def test_un_travail_de_fond_fabrique_un_document(scene: Scene) -> None:
    faits: list[str] = []

    async def fabriquer_le_billet(session: AsyncSession, donnees: Billet) -> None:
        """Fabrique le billet, puis se sert encore de la base.

        Args:
            session: Session du travail.
            donnees: Le billet.
        """
        pdf = await fabriquer(session, BILLET, donnees)
        nombre = await session.scalar(sa.text("select 7"))
        faits.append(f"{nombre} {'777' in lire_les_pages(pdf)[0]}")

    travail = Travail("billets.imprimer", "Imprimer un billet", Billet, fabriquer_le_billet)
    # Personne ne le demande : le champ réservé y est.
    scene.travailler(travail, billet())
    assert faits == ["7 True"]


def test_la_base_ne_donne_que_le_nom_du_client_de_la_demande(scene: Scene) -> None:
    async def lire_le_nom(base: Base) -> Mapping[str, object]:
        """Demande le nom, et la liste.

        Args:
            base: La base ouverte.

        Returns:
            Ce que l'application lit.
        """
        async with base.session(scene.acme) as session:
            nom = await session.scalar(sa.text("select public.kora_titre_du_client()"))
            liste = await session.scalar(sa.text("select has_schema_privilege('kora', 'usage')"))
        return {"nom": nom, "liste": liste}

    lu = scene.faire(lire_le_nom)
    assert lu["nom"]
    assert lu["liste"] is False
