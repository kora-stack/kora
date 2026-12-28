"""Export d'une liste en Excel : la limite, et la trace laissée au journal d'audit."""

import asyncio
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from urllib.parse import unquote

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient

from app.base.client import SessionDuClient
from app.comptes.acces import connecte
from app.contrats.commun import DemandeDExport
from app.forme import Forme
from app.tableur.classeur import Classeur, Colonne, Lignes
from app.tableur.export import LIGNES_MAXIMALES, PAQUET, SortieExcel
from tests.scene import Scene, connecter
from tests.tableur import relire
from tests.test_audit import lire_chez

ADRESSE = "/api/livres/export"


class Copie(Forme):
    """Un exemplaire d'un livre."""

    cote: str


class Livre(Forme):
    """Un livre."""

    titre: str
    copies: list[Copie]


LIVRES = Classeur(
    "Livres d'été",
    Livre,
    (Colonne("Titre", "titre"),),
    (Lignes("Copies", "copies", (Colonne("Cote", "cote"),)),),
)


@dataclass
class Rayon:
    """Des livres, et ce qui en a été lu.

    Attributes:
        total: Nombre de livres.
        lus: Nombre et page demandés à chaque lecture.
        copies: Lignes de chaque livre.
    """

    total: int
    lus: list[tuple[int, int]] = field(default_factory=list[tuple[int, int]])
    copies: int = 0

    @property
    def elements(self) -> Sequence[Livre]:
        """Les livres de la dernière lecture."""
        nombre, page = self.lus[-1]
        rangs = range((page - 1) * nombre, min(self.total, page * nombre))
        copies = [Copie(cote="A")] * self.copies
        return [Livre(titre=f"Tome {rang}", copies=copies) for rang in rangs]

    async def lire(self, nombre: int, page: int) -> Rayon:
        """Lit des livres.

        Args:
            nombre: Combien, au plus.
            page: Numéro de la page.

        Returns:
            La page.
        """
        await asyncio.sleep(0)
        self.lus.append((nombre, page))
        return self

    def brancher(self, api: FastAPI) -> None:
        """Ajoute la route qui les exporte.

        Args:
            api: L'API.
        """

        async def exporter(_: DemandeDExport, sortie: SortieExcel) -> Response:
            """Exporte les livres.

            Args:
                _: Ce que la page a filtré. Ces livres ne se filtrent pas.
                sortie: Sortie Excel de la demande.

            Returns:
                Le classeur.
            """
            return await sortie.rendre(LIVRES, self.lire)

        api.add_api_route(ADRESSE, exporter, methods=["POST"], dependencies=[connecte()])


@pytest.fixture
def rayon() -> Rayon:
    """Donne deux livres.

    Returns:
        Le rayon, dont un test peut changer le nombre.
    """
    return Rayon(2)


@pytest.fixture
def visite(scene: Scene, rayon: Rayon) -> Iterator[TestClient]:
    """Connecte une personne à une application qui exporte des livres.

    Args:
        scene: L'application.
        rayon: Les livres.

    Yields:
        Son navigateur.
    """
    scene.inscrire()
    with scene.ouvrir(ajouter=rayon.brancher) as ouverte:
        connecter(ouverte)
        yield ouverte


def exports(scene: Scene) -> list[str]:
    """Lit les exports notés au journal d'audit.

    Args:
        scene: L'application.

    Returns:
        Leurs phrases.
    """
    faits = [
        str(ligne["fait"])
        for ligne in scene.faire(lambda base: lire_chez(base, scene.acme, "comptes"))
    ]
    return [fait for fait in faits if fait.startswith("Export")]


def test_la_liste_arrive_en_entier_et_le_journal_le_note(
    scene: Scene, visite: TestClient, rayon: Rayon
) -> None:
    recu = visite.post(ADRESSE, json={"recherche": "Awa Koné"})
    assert recu.status_code == 200
    assert unquote(recu.headers["content-disposition"]).endswith("Livres d'été.xlsx")
    feuille = relire(recu.content)["Livres d'été"]
    assert feuille == [["N°", "Titre"], [1, "Tome 0"], [2, "Tome 1"]]
    assert rayon.lus == [(PAQUET, 1)]
    # Sans les mots cherchés : le journal ne s'efface pas.
    assert exports(scene) == ["Export Excel de « Livres d'été » : 2 éléments"]


def test_une_liste_trop_longue_est_refusee_sans_etre_lue(
    scene: Scene, visite: TestClient, rayon: Rayon
) -> None:
    rayon.total = 12_430
    recu = visite.post(ADRESSE, json={"recherche": ""})
    assert recu.status_code == 422
    assert "12\u202f430 éléments" in recu.json()["detail"]
    assert "10\u202f000 au plus" in recu.json()["detail"]
    assert rayon.lus == [(PAQUET, 1)]
    assert exports(scene) == []


def test_une_longue_liste_se_lit_par_paquets(visite: TestClient, rayon: Rayon) -> None:
    rayon.total = 2 * PAQUET
    recu = visite.post(ADRESSE, json={"recherche": ""})
    titres = [ligne[1] for ligne in relire(recu.content)["Livres d'été"][1:]]
    assert titres == [f"Tome {rang}" for rang in range(2 * PAQUET)]
    assert rayon.lus == [(PAQUET, 1), (PAQUET, 2)]


def test_trop_de_lignes_arretent_la_lecture(scene: Scene, visite: TestClient, rayon: Rayon) -> None:
    rayon.total, rayon.copies = 10 * PAQUET, LIGNES_MAXIMALES // PAQUET
    recu = visite.post(ADRESSE, json={"recherche": ""})
    assert recu.status_code == 422
    assert "trop de lignes, et un fichier en prend 50\u202f000 au plus" in recu.json()["detail"]
    assert rayon.lus == [(PAQUET, 1), (PAQUET, 2)]
    assert exports(scene) == []


def test_toutes_les_pages_voient_la_base_au_meme_instant(scene: Scene) -> None:
    vus: list[str | None] = []
    rayon = Rayon(1)

    def brancher(api: FastAPI) -> None:
        """Ajoute une route qui note l'état de la base à chaque page.

        Args:
            api: L'API.
        """

        async def exporter(session: SessionDuClient, sortie: SortieExcel) -> Response:
            """Exporte les livres, et regarde la transaction pendant et après.

            Args:
                session: Session de la base.
                sortie: Sortie Excel de la demande.

            Returns:
                Le classeur.
            """

            async def lire(nombre: int, page: int) -> Rayon:
                """Note l'isolation et le client, puis lit une page.

                Args:
                    nombre: Combien de livres, au plus.
                    page: Numéro de la page.

                Returns:
                    La page.
                """
                vus.append(await session.scalar(sa.text("show transaction_isolation")))
                vus.append(await session.scalar(sa.text("select current_setting('kora.tenant')")))
                return await rayon.lire(nombre, page)

            rendu = await sortie.rendre(LIVRES, lire)
            vus.append(await session.scalar(sa.text("show transaction_isolation")))
            return rendu

        api.add_api_route(ADRESSE, exporter, methods=["POST"], dependencies=[connecte()])

    scene.inscrire()
    with scene.ouvrir(ajouter=brancher) as visite:
        connecter(visite)
        assert visite.post(ADRESSE).status_code == 200
    # Le client reste choisi, et le journal s'écrit ensuite dans une transaction ordinaire.
    assert vus == ["repeatable read", str(scene.acme), "read committed"]


def test_un_seul_element_s_ecrit_au_singulier(
    scene: Scene, visite: TestClient, rayon: Rayon
) -> None:
    rayon.total = 1
    assert visite.post(ADRESSE, json={"recherche": ""}).status_code == 200
    assert exports(scene) == ["Export Excel de « Livres d'été » : 1 élément"]
