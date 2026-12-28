"""Un envoi répété ne se fait qu'une fois, sur un vrai PostgreSQL."""

import asyncio
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx2 import Response

from app.base import connexion
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.comptes.acces import connecte
from app.comptes.envois import EnvoiDeLaPage
from app.comptes.modeles import Envoi
from app.forme import Forme
from tests.donnees import Facture, Horloge, creer_factures
from tests.scene import EMAIL, Scene, connecter

ADRESSE = "/api/factures-de-test"
KOFFI = "koffi@exemple.ci"


class FactureSaisie(Forme):
    """Ce que la page envoie."""

    numero: str
    montant: Decimal


class FactureRendue(FactureSaisie):
    """Ce que l'API rend."""

    id: UUID


async def ajouter(
    session: SessionDuClient, envoi: EnvoiDeLaPage, saisie: FactureSaisie
) -> FactureRendue:
    """Ajoute une facture, comme la route d'un module.

    Args:
        session: Session de la base.
        envoi: L'envoi de la page.
        saisie: La facture.

    Returns:
        La facture enregistrée.
    """

    async def enregistrer() -> FactureRendue:
        """Écrit la facture, puis laisse à un autre envoi le temps d'arriver.

        Returns:
            La facture enregistrée.

        Raises:
            HTTPException: Le montant est négatif : réponse 409.
        """
        ligne = Facture(numero=saisie.numero, montant=saisie.montant)
        session.add(ligne)
        await session.flush()
        await asyncio.sleep(2 if saisie.numero == "LENTE" else 0.1)
        if saisie.montant < 0:
            raise HTTPException(409, "Refusée après avoir été écrite.")
        return FactureRendue(id=ligne.id, numero=ligne.numero, montant=ligne.montant)

    return await envoi.une_fois(FactureRendue, enregistrer)


def brancher(api: FastAPI) -> None:
    """Ajoute à l'API deux adresses qui font la même chose.

    Args:
        api: L'API.
    """
    for adresse in (ADRESSE, f"{ADRESSE}-bis"):
        api.add_api_route(adresse, ajouter, methods=["POST"], dependencies=[connecte()])


@pytest.fixture
def awa(scene: Scene) -> Iterator[TestClient]:
    """Connecte une personne chez « acme ».

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    creer_factures(scene.adresses)
    scene.inscrire()
    with scene.ouvrir(ajouter=brancher) as visite:
        connecter(visite)
        yield visite


def envoyer(
    visite: TestClient,
    cle: object = None,
    numero: str = "F-1",
    montant: str = "120.50",
    adresse: str = ADRESSE,
) -> Response:
    """Envoie une facture.

    Args:
        visite: Le navigateur.
        cle: Numéro de l'envoi. None : aucun.
        numero: Numéro de la facture.
        montant: Son montant.
        adresse: Route appelée.

    Returns:
        La réponse.
    """
    entetes = {} if cle is None else {"Idempotency-Key": str(cle)}
    return visite.post(adresse, json={"numero": numero, "montant": montant}, headers=entetes)


def compter(scene: Scene, modele: type[Facture | Envoi], client: UUID | None = None) -> int:
    """Compte les lignes d'une table chez un client.

    Args:
        scene: L'application.
        modele: La table.
        client: Le client, « acme » par défaut.

    Returns:
        Leur nombre.
    """

    async def lire(base: Base) -> int:
        """Compte.

        Args:
            base: La base ouverte.

        Returns:
            Le nombre de lignes.
        """
        async with base.session(client or scene.acme) as session:
            return await session.scalar(sa.select(sa.func.count()).select_from(modele)) or 0

    return scene.faire(lire)


def test_un_envoi_repete_rend_la_premiere_reponse(scene: Scene, awa: TestClient) -> None:
    cle = uuid4()
    premiere = envoyer(awa, cle)
    assert premiere.status_code == 200, premiere.text
    assert premiere.json()["montant"] == "120.50"
    for _ in range(2):
        assert envoyer(awa, cle).json() == premiere.json()
    assert compter(scene, Facture) == 1


def test_deux_envois_au_meme_instant_n_en_font_qu_un(scene: Scene, awa: TestClient) -> None:
    cle = uuid4()
    with ThreadPoolExecutor(4) as fils:
        envois = [fils.submit(envoyer, awa, cle) for _ in range(4)]
    reponses = [envoi.result() for envoi in envois]
    assert [reponse.status_code for reponse in reponses] == [200] * 4
    assert len({reponse.json()["id"] for reponse in reponses}) == 1
    assert compter(scene, Facture) == 1


def test_un_premier_envoi_trop_long_ne_passe_pas_pour_perdu(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "ATTENTE_ELEMENT", 0.2)
    creer_factures(scene.adresses)
    scene.inscrire()
    cle = uuid4()
    with scene.ouvrir(ajouter=brancher) as awa, ThreadPoolExecutor(2) as fils:
        connecter(awa)
        envois = [fils.submit(envoyer, awa, cle, "LENTE") for _ in range(2)]
        reponses = sorted((envoi.result() for envoi in envois), key=lambda r: r.status_code)
        assert [reponse.status_code for reponse in reponses] == [200, 503]
        # « Rien n'a été enregistré » serait faux : la première facture l'est.
        assert reponses[1].json()["detail"].startswith("Votre premier envoi n'est pas encore fini.")
        assert envoyer(awa, cle, "LENTE").json() == reponses[0].json()
    assert compter(scene, Facture) == 1


def test_un_autre_numero_est_un_autre_envoi(scene: Scene, awa: TestClient) -> None:
    assert envoyer(awa, uuid4()).json()["id"] != envoyer(awa, uuid4(), "F-2").json()["id"]
    assert compter(scene, Facture) == 2


def test_sans_numero_rien_n_est_garde(scene: Scene, awa: TestClient) -> None:
    assert envoyer(awa).status_code == 200
    assert envoyer(awa, numero="F-2").status_code == 200
    assert (compter(scene, Facture), compter(scene, Envoi)) == (2, 0)


def test_apres_un_echec_le_meme_numero_peut_resservir(scene: Scene, awa: TestClient) -> None:
    cle = uuid4()
    assert envoyer(awa, cle, montant="-1").status_code == 409
    assert (compter(scene, Facture), compter(scene, Envoi)) == (0, 0)
    assert envoyer(awa, cle, montant="1").status_code == 200
    assert compter(scene, Facture) == 1


@pytest.mark.parametrize(
    "autre", [{"montant": "130.00"}, {"adresse": f"{ADRESSE}-bis"}], ids=["contenu", "adresse"]
)
def test_un_numero_deja_employe_pour_autre_chose_est_refuse(
    scene: Scene, awa: TestClient, autre: dict[str, str]
) -> None:
    cle = uuid4()
    envoyer(awa, cle)
    refus = envoyer(awa, cle, **autre)
    assert refus.status_code == 409
    assert refus.json()["type"] == "kora:envoi-deja-fait"
    assert "a bien été enregistré" in refus.json()["detail"]
    assert compter(scene, Facture) == 1


def test_un_numero_mal_ecrit_est_refuse(scene: Scene, awa: TestClient) -> None:
    refus = envoyer(awa, "facture 1")
    assert refus.status_code == 422
    assert compter(scene, Facture) == 0


def test_le_numero_d_une_autre_personne_ne_donne_pas_sa_reponse(
    scene: Scene, awa: TestClient
) -> None:
    cle = uuid4()
    sienne = envoyer(awa, cle).json()
    scene.inscrire(KOFFI)
    scene.inscrire(EMAIL, client=scene.globex)
    for client, email, numero in (("acme", KOFFI, "F-2"), ("globex", EMAIL, "F-1")):
        with scene.ouvrir(client, ajouter=brancher) as visite:
            connecter(visite, email)
            autre = envoyer(visite, cle, numero)
            assert autre.status_code == 200
            assert autre.json()["id"] != sienne["id"]
    assert (compter(scene, Facture), compter(scene, Facture, scene.globex)) == (2, 1)


def test_les_vieux_envois_sont_effaces(scene: Scene, awa: TestClient, horloge: Horloge) -> None:
    envoyer(awa, uuid4())
    horloge.avancer(timedelta(hours=23))
    connecter(awa)
    envoyer(awa, uuid4(), "F-2")
    assert compter(scene, Envoi) == 2
    horloge.avancer(timedelta(hours=2))
    connecter(awa)
    envoyer(awa, uuid4(), "F-3")
    assert (compter(scene, Envoi), compter(scene, Facture)) == (2, 3)
