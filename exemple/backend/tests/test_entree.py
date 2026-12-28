"""Import d'un fichier Excel par une route : rien n'est ajouté avant le oui, puis tout ou rien."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cache
from threading import Event
from typing import Any
from urllib.parse import unquote
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient

from app.base.evenements import SuiteRefuseeError
from app.comptes.acces import connecte
from app.contrats.commun import ControleDImport, ImportFait
from app.forme import Forme
from app.saisie import SaisieRefuseeError
from app.tableur import entree, lecture
from app.tableur.classeur import Classeur, Colonne
from app.tableur.entree import EntreeExcel
from app.tableur.export import GENRE
from app.tableur.importation import Import
from tests.donnees import attendre
from tests.scene import Scene, connecter
from tests.tableur import relire
from tests.test_audit import lire_chez

ADRESSE = "/api/livres/import"


class Livre(Forme):
    """Un livre."""

    titre: str


def verifier(livre: Livre) -> Livre:
    """Contrôle un livre.

    Args:
        livre: Ses champs.

    Returns:
        Les mêmes.

    Raises:
        SaisieRefuseeError: Son titre est refusé.
    """
    if livre.titre == "Interdit":
        raise SaisieRefuseeError({"titre": "Ce titre est refusé."})
    return livre


LIVRES = Classeur("Livres", Livre, (Colonne("Titre", "titre"),))
IMPORT = Import(LIVRES, Livre, verifier)


@dataclass
class Rayon:
    """Les livres ajoutés.

    Attributes:
        titres: Leurs titres. Ce n'est pas la base : un refus n'y retire rien.
        suite: Ce que « Tome lent » attend pour s'ajouter.
        tours: Vrai si, à l'ajout d'un livre, un autre fichier aurait attendu son tour.
    """

    titres: list[str] = field(default_factory=list[str])
    suite: Event = field(default_factory=Event)
    tours: list[bool] = field(default_factory=list[bool])

    async def ajouter(self, livre: Livre) -> None:
        """Ajoute un livre.

        Args:
            livre: Le livre.

        Raises:
            SaisieRefuseeError: La base n'en veut pas.
            SuiteRefuseeError: Un autre module n'en veut pas.
        """
        await asyncio.sleep(0)
        if livre.titre == "Déjà pris":
            raise SaisieRefuseeError({"titre": "Ce titre vient d'être pris."})
        if livre.titre == "Sans place":
            refus = SaisieRefuseeError({"place": "Ce rayon est plein."})
            raise SuiteRefuseeError("Rayons", refus)
        self.titres.append(livre.titre)
        if livre.titre == "Tome lent":
            # À côté : le navigateur du test est dans un autre fil, et l'application lui répond.
            await asyncio.to_thread(self.suite.wait, 10)

    def brancher(self, api: FastAPI) -> None:
        """Ajoute les trois routes, comme un module.

        Args:
            api: L'API.
        """

        async def modele(recu: EntreeExcel) -> Response:
            """Donne le fichier à remplir.

            Args:
                recu: Fichier reçu dans la demande.

            Returns:
                Le fichier.
            """
            return await recu.donner_le_modele(IMPORT)

        async def controler(recu: EntreeExcel) -> ControleDImport:
            """Contrôle un fichier de livres.

            Args:
                recu: Fichier reçu dans la demande.

            Returns:
                Ce qui ne va pas, et ce qui s'ajouterait.
            """
            return await recu.controler(IMPORT)

        async def importer(recu: EntreeExcel) -> ImportFait:
            """Ajoute les livres d'un fichier.

            Args:
                recu: Fichier reçu dans la demande.

            Returns:
                Combien ont été ajoutés.
            """

            async def ajouter(livre: Livre) -> None:
                """Note si la place est prise, puis ajoute un livre.

                Args:
                    livre: Le livre.
                """
                self.tours.append(api.state.imports.locked())
                await self.ajouter(livre)

            return await recu.ajouter(IMPORT, ajouter)

        for suite, route in (("/modele", modele), ("/controle", controler), ("", importer)):
            api.add_api_route(
                f"{ADRESSE}{suite}", route, methods=["POST"], dependencies=[connecte()]
            )


@pytest.fixture
def rayon() -> Rayon:
    """Donne un rayon vide.

    Returns:
        Le rayon.
    """
    return Rayon()


@pytest.fixture
def visite(scene: Scene, rayon: Rayon) -> Iterator[TestClient]:
    """Connecte une personne à une application qui importe des livres.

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


@cache
def fichier(*titres: str) -> bytes:
    """Écrit un fichier de livres, une seule fois.

    Args:
        *titres: Titre de chaque livre.

    Returns:
        Le fichier. Refait, il porterait une autre heure, et ne serait plus le même envoi.
    """
    return LIVRES.ecrire([Livre(titre=titre) for titre in titres])


def envoyer(visite: TestClient, *titres: str, suite: str = "", cle: UUID | None = None) -> Any:  # noqa: ANN401
    """Envoie un fichier de livres.

    Args:
        visite: Le navigateur.
        *titres: Titre de chaque livre.
        suite: Fin de l'adresse.
        cle: Numéro de l'envoi.

    Returns:
        La réponse.
    """
    entetes = {"content-type": GENRE} | ({"idempotency-key": str(cle)} if cle else {})
    return visite.post(f"{ADRESSE}{suite}", content=fichier(*titres), headers=entetes)


def test_controler_n_ajoute_rien_et_importer_ajoute_tout(
    scene: Scene, visite: TestClient, rayon: Rayon
) -> None:
    controle = envoyer(visite, "Tome 1", "Tome 2", suite="/controle")
    assert controle.status_code == 200
    assert controle.json() == {
        "prets": 2,
        "a_corriger": 0,
        "refus": [],
        "refus_en_tout": 0,
        "remarques": [],
    }
    assert rayon.titres == []
    # Le réseau a coupé avant la réponse : la page renvoie le même fichier, sous le même numéro.
    cle = uuid4()
    assert [envoyer(visite, "Tome 1", "Tome 2", cle=cle).json() for _ in range(2)] == [
        {"ajoutes": 2}
    ] * 2
    assert rayon.titres == ["Tome 1", "Tome 2"]
    assert envoyer(visite, "Tome 3", cle=cle).status_code == 409
    faits = scene.faire(lambda base: lire_chez(base, scene.acme, "comptes"))
    imports = [str(ligne["fait"]) for ligne in faits if "Import" in str(ligne["fait"])]
    assert imports == ["Import Excel dans « Livres » : 2 éléments"]


@pytest.mark.parametrize(
    ("titre", "phrase"),
    [
        ("Interdit", "« Titre » : Ce titre est refusé."),
        ("Déjà pris", "« Titre » : Ce titre vient d'être pris."),
        ("Sans place", ": « Rayons » ne l'accepte pas. place : Ce rayon est plein."),
    ],
)
def test_un_element_refuse_arrete_tout_et_dit_ou(
    scene: Scene, visite: TestClient, titre: str, phrase: str
) -> None:
    recu = envoyer(visite, "Tome 1", titre, "Tome 3")
    assert recu.status_code == 422
    detail = recu.json()["detail"]
    assert detail.startswith("Rien n'a été ajouté. Feuille « Livres », ligne 3")
    assert detail.endswith(phrase)
    faits = scene.faire(lambda base: lire_chez(base, scene.acme, "comptes"))
    assert not [ligne for ligne in faits if "Import" in str(ligne["fait"])]


def test_le_modele_porte_le_nom_du_module(visite: TestClient) -> None:
    recu = visite.post(f"{ADRESSE}/modele")
    assert recu.status_code == 200
    assert unquote(recu.headers["content-disposition"]).endswith("Livres à remplir.xlsx")
    assert relire(recu.content)["Livres"] == [["Titre *"]]


def test_ce_qui_n_est_pas_un_fichier_excel(visite: TestClient) -> None:
    recu = visite.post(f"{ADRESSE}/controle", content=b"Titre;Auteur\nTome 1;Awa")
    assert recu.status_code == 415
    assert "Il faut un classeur Excel" in recu.json()["detail"]


def test_un_fichier_trop_lourd(visite: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # Plus que ce qu'une demande ordinaire peut porter, et moins que ce qu'un import accepte.
    lourd = visite.post(f"{ADRESSE}/controle", content=b"x" * 2_000_000)
    assert lourd.status_code == 415
    for module in (entree, lecture):
        monkeypatch.setattr(module, "TAILLE_MAXIMALE", 1000)
    refus = visite.post(f"{ADRESSE}/controle", content=b"x" * 1001)
    assert refus.status_code == 413
    assert "dépasse 5 Mo" in refus.json()["detail"]


def test_une_seule_lecture_a_la_fois_par_personne(visite: TestClient, scene: Scene) -> None:
    compte = scene.faire(lambda base: lire_chez(base, scene.acme, "comptes"))[0]["element"]
    entree.en_cours[UUID(str(compte))] += 1
    try:
        recu = envoyer(visite, "Tome 1", suite="/controle")
    finally:
        entree.en_cours.clear()
    assert recu.status_code == 429
    assert envoyer(visite, "Tome 1", suite="/controle").status_code == 200


def test_renvoyer_pendant_l_ajout_n_ajoute_pas_deux_fois(visite: TestClient, rayon: Rayon) -> None:
    # Le réseau a coupé : le premier envoi continue, et la personne clique à nouveau.
    cle = uuid4()
    with ThreadPoolExecutor(1) as fils:
        premier = fils.submit(envoyer, visite, "Tome lent", cle=cle)
        try:
            attendre(lambda: rayon.titres == ["Tome lent"])
            second = envoyer(visite, "Tome lent", cle=cle)
        finally:
            rayon.suite.set()
        assert premier.result().json() == {"ajoutes": 1}
    assert second.status_code == 429
    assert "il ne sera pas ajouté deux fois" in second.json()["detail"]
    assert envoyer(visite, "Tome lent", cle=cle).json() == {"ajoutes": 1}
    assert rayon.titres == ["Tome lent"]


def test_les_fichiers_attendent_leur_tour(
    scene: Scene, rayon: Rayon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(entree, "A_LA_FOIS", 1)
    scene.inscrire()
    with scene.ouvrir(ajouter=rayon.brancher) as visite:
        connecter(visite)
        assert envoyer(visite, "Tome 1").json() == {"ajoutes": 1}
        # La place est prise pendant tout l'ajout, puis rendue.
        assert rayon.tours == [True]
        assert envoyer(visite, "Tome 2").json() == {"ajoutes": 1}
