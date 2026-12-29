"""Un fichier s'envoie, se joint, se relit et s'efface, sur un vrai PostgreSQL et un vrai disque."""

import asyncio
import errno
import json
import os
import time
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Connection, event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import Pool
from starlette.responses import Response as Reponse

from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.corbeille import jeter
from app.base.modeles import Jetable, Modele
from app.base.tables import (
    MIGRATION,
    ajouter_une_corbeille,
    creer_table_du_client,
    suivre_les_changements,
)
from app.comptes.acces import connecte
from app.contrats.commun import FichierJoint
from app.fichiers import antivirus, genres, place
from app.fichiers import envoi as envois
from app.fichiers import menage as menages
from app.fichiers.champ import Champ, decrire, joindre
from app.fichiers.envoi import EnvoiDeFichier, LectureDeFichier
from app.fichiers.rangement import Attente, Disque
from app.fichiers.tables import Joint, creer_les_fichiers
from app.forme import Forme
from app.saisie import SaisieRefuseeError
from tests.clamav import VIRUS, faux_clamav
from tests.donnees import Horloge, en_transaction, executer, jouer
from tests.fichiers import JPEG, PDF, photo_situee
from tests.scene import EMAIL, Scene, connecter
from tests.stockage import FauxStockage, faux_stockage
from tests.test_antivirus import INOFFENSIF

KOFFI = "koffi@exemple.ci"
ADRESSE = "/api/essai-factures"
ENVOI = f"{ADRESSE}/fichiers/scan"
FICHIERS = {
    "scan": Champ("essai_recus.scan"),
    "photo": Champ("essai_recus.photo", (genres.JPEG,), 100),
}


type Ouverture = AbstractContextManager[TestClient]
"""L'application ouverte, avec son navigateur."""


class LigneEssai(Jetable, Modele):
    """Une facture d'essai."""

    __tablename__ = "essai_recus"


class FichierDEssai(Joint, Modele):
    """Un fichier d'une facture d'essai."""

    __tablename__ = "fichiers_de_essai_recus"


class Saisie(Forme):
    """Ce que la page envoie."""

    scan: list[UUID] | None = None
    photo: list[UUID] | None = None


class Rendue(Forme):
    """Ce que l'API rend."""

    id: UUID
    fichiers: dict[str, list[FichierJoint]]


async def lire(session: AsyncSession, id: UUID) -> LigneEssai:
    """Trouve une facture.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        La facture.

    Raises:
        HTTPException: Elle n'existe pas chez ce client : 404.
    """
    ligne = await session.scalar(sa.select(LigneEssai).where(LigneEssai.id == id))
    if ligne is None:
        raise HTTPException(404)
    return ligne


async def rendre(session: AsyncSession, id: UUID) -> Rendue:
    """Décrit une facture.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        La facture, avec ses fichiers.
    """
    return Rendue(id=id, fichiers=(await decrire(session, FichierDEssai, FICHIERS, [id]))[0])


async def envoyer_scan(envoi: EnvoiDeFichier) -> FichierJoint:
    """Reçoit un scan.

    Args:
        envoi: L'envoi.

    Returns:
        Le fichier.
    """
    return await envoi.recevoir(FICHIERS["scan"])


async def envoyer_photo(envoi: EnvoiDeFichier) -> FichierJoint:
    """Reçoit une photo.

    Args:
        envoi: L'envoi.

    Returns:
        Le fichier.
    """
    return await envoi.recevoir(FICHIERS["photo"])


async def ajouter(session: SessionDuClient, saisie: Saisie) -> Rendue:
    """Ajoute une facture.

    Args:
        session: Session de la base.
        saisie: Ses fichiers.

    Returns:
        La facture.
    """
    ligne = LigneEssai()
    session.add(ligne)
    await session.flush()
    await joindre(session, FichierDEssai, FICHIERS, saisie, ligne.id)
    return await rendre(session, ligne.id)


async def modifier(session: SessionDuClient, id: UUID, saisie: Saisie) -> Rendue:
    """Change les fichiers d'une facture.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses fichiers.

    Returns:
        La facture.
    """
    await lire(session, id)
    await joindre(session, FichierDEssai, FICHIERS, saisie, id)
    return await rendre(session, id)


async def supprimer(session: SessionDuClient, id: UUID) -> None:
    """Met une facture dans la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.
    """
    await jeter(session, LigneEssai, id, 1)


async def ouvrir_scan(
    session: SessionDuClient, id: UUID, fichier: UUID, lecture: LectureDeFichier
) -> Reponse:
    """Rend un scan.

    Args:
        session: Session de la base.
        id: Identifiant de la facture.
        fichier: Identifiant du fichier.
        lecture: La lecture.

    Returns:
        Le fichier.
    """
    await lire(session, id)
    return await lecture.rendre(FichierDEssai, "scan", id, fichier)


def brancher(api: FastAPI) -> None:
    """Ajoute à l'API les routes qu'aurait le module.

    Args:
        api: L'API.
    """
    ouverte = [connecte()]
    api.add_api_route(ENVOI, envoyer_scan, methods=["POST"], status_code=201, dependencies=ouverte)
    api.add_api_route(
        f"{ADRESSE}/fichiers/photo",
        envoyer_photo,
        methods=["POST"],
        status_code=201,
        dependencies=ouverte,
    )
    api.add_api_route(ADRESSE, ajouter, methods=["POST"], status_code=201, dependencies=ouverte)
    api.add_api_route(ADRESSE + "/{id}", modifier, methods=["PUT"], dependencies=ouverte)
    api.add_api_route(ADRESSE + "/{id}", supprimer, methods=["DELETE"], dependencies=ouverte)
    api.add_api_route(
        ADRESSE + "/{id}/fichiers/scan/{fichier}",
        ouvrir_scan,
        dependencies=ouverte,
        response_model=None,
    )


def creer_la_table() -> None:
    """Crée la table des factures d'essai, comme la migration d'un module."""
    creer_table_du_client(
        "essai_recus", sa.Column("version", sa.Integer, nullable=False, server_default="1")
    )
    suivre_les_changements("essai_recus")
    ajouter_une_corbeille("essai_recus")
    creer_les_fichiers("essai_recus")


@pytest.fixture
def donnees(tmp_path: Path) -> Path:
    """Donne le dossier de l'application.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier, pas encore créé.
    """
    return tmp_path / "donnees"


@pytest.fixture
def ouvrir(scene: Scene, donnees: Path) -> Callable[..., Ouverture]:
    """Prépare deux personnes et la table, et donne de quoi ouvrir l'application.

    Args:
        scene: L'application.
        donnees: Son dossier.

    Returns:
        De quoi l'ouvrir chez un client, « acme » par défaut.
    """
    jouer(scene.adresses, creer_la_table)
    scene.inscrire()
    scene.inscrire(KOFFI)
    scene.inscrire(client=scene.globex)

    def lancer(
        client: str = "acme",
        dossier: Path | None = donnees,
        **reglages: Any,  # noqa: ANN401
    ) -> Ouverture:
        """Ouvre l'application.

        Args:
            client: Client visité.
            dossier: Son dossier, ou None.
            **reglages: Réglages à remplacer. Aucune limite de place par client au départ.

        Returns:
            Le navigateur, à prendre avec « with ».
        """
        reglages = {"place_par_client": None, **reglages}
        return scene.ouvrir(client, ajouter=brancher, donnees=dossier, **reglages)

    return lancer


@pytest.fixture
def awa(ouvrir: Callable[..., Ouverture]) -> Iterator[TestClient]:
    """Ouvre l'application, où Awa est connectée.

    Args:
        ouvrir: De quoi l'ouvrir.

    Yields:
        Son navigateur.
    """
    with ouvrir() as visite:
        connecter(visite)
        yield visite


def envoyer(
    visite: TestClient,
    contenu: bytes | Iterator[bytes] = PDF,
    nom: str = "scan.pdf",
    champ: str = "scan",
) -> Response:
    """Envoie un fichier, comme la page.

    Args:
        visite: Le navigateur.
        contenu: Son contenu.
        nom: Son nom.
        champ: Champ pour lequel il est envoyé.

    Returns:
        La réponse.
    """
    return visite.post(
        f"{ADRESSE}/fichiers/{champ}", content=contenu, headers={"x-nom-du-fichier": quote(nom)}
    )


def enregistrer(visite: TestClient, *ids: str, champ: str = "scan") -> Response:
    """Enregistre une facture avec des fichiers.

    Args:
        visite: Le navigateur.
        *ids: Identifiants des fichiers.
        champ: Champ qui les reçoit.

    Returns:
        La réponse.
    """
    return visite.post(ADRESSE, json={champ: ids})


def sur_le_disque(donnees: Path) -> list[Path]:
    """Liste les fichiers gardés, rangés ou en attente.

    Args:
        donnees: Dossier de l'application.

    Returns:
        Leurs chemins.
    """
    return [chemin for chemin in (donnees / "fichiers").rglob("*") if chemin.is_file()]


def lire_la_base(scene: Scene, requete: str) -> list[Any]:
    """Lit la base avec le compte propriétaire, chez le client « acme ».

    Args:
        scene: L'application.
        requete: Requête d'une seule colonne.

    Returns:
        Les valeurs.
    """

    def lire(connexion: Connection) -> list[Any]:
        """Choisit le client et lit.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les valeurs.
        """
        connexion.execute(
            sa.text("select set_config('kora.tenant', :id, true)"), {"id": str(scene.acme)}
        )
        return list(connexion.scalars(sa.text(requete)))

    return en_transaction(scene.adresses, lire)


def test_envoyer_joindre_relire(scene: Scene, awa: TestClient, donnees: Path) -> None:
    contenu = PDF + b"%" * 3_000_000
    recu = envoyer(awa, contenu, "Reçu n° 12.pdf")
    assert recu.status_code == 201, recu.text
    fichier = recu.json()
    attendu = {
        "nom": "Reçu n° 12.pdf",
        "genre": "application/pdf",
        "taille": len(contenu),
        "montrable": True,
    }
    assert fichier == {"id": fichier["id"], **attendu}
    facture = enregistrer(awa, fichier["id"]).json()
    assert facture["fichiers"] == {"scan": [fichier], "photo": []}
    lu = awa.get(f"{ADRESSE}/{facture['id']}/fichiers/scan/{fichier['id']}")
    assert (lu.status_code, lu.content) == (200, contenu)
    assert lu.headers["content-type"] == "application/pdf"
    assert (
        lu.headers["content-disposition"]
        == f"inline; filename*=UTF-8''{quote('Reçu n° 12.pdf', safe='')}"
    )
    assert lu.headers["cache-control"] == "private, no-store"
    assert "default-src 'none'" in lu.headers["content-security-policy"]
    # Un long PDF s'ouvre à sa première page, sans tout attendre.
    partie = awa.get(
        f"{ADRESSE}/{facture['id']}/fichiers/scan/{fichier['id']}", headers={"range": "bytes=0-4"}
    )
    assert (partie.status_code, partie.content) == (206, b"%PDF-")
    (range_,) = sur_le_disque(donnees)
    assert (
        range_
        == donnees / "fichiers" / "ranges" / str(scene.acme) / fichier["id"][-2:] / fichier["id"]
    )
    assert lire_la_base(scene, "select empreinte from fichiers_joints") == [
        sha256(contenu).hexdigest()
    ]
    if os.name == "posix":
        assert (range_.stat().st_mode & 0o777, range_.parent.stat().st_mode & 0o777) == (
            0o600,
            0o700,
        )


def test_ce_qui_ne_se_montre_pas_se_telecharge(awa: TestClient) -> None:
    fichier = envoyer(awa, b"a;b\n", "prix.csv").json()
    facture = enregistrer(awa, fichier["id"]).json()
    lu = awa.get(f"{ADRESSE}/{facture['id']}/fichiers/scan/{fichier['id']}")
    assert lu.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in lu.headers["content-security-policy"]


def test_seule_la_personne_qui_l_a_envoye_le_joint(
    ouvrir: Callable[..., Ouverture], awa: TestClient
) -> None:
    id = envoyer(awa).json()["id"]
    for client, email in (("acme", KOFFI), ("globex", EMAIL)):
        with ouvrir(client) as autre:
            connecter(autre, email)
            refus = enregistrer(autre, id)
            assert refus.status_code == 422, refus.text
            assert "n'est plus disponible" in refus.json()["erreurs"][0]["message"]
    # Ni pour un autre champ, qui n'accepte pas ce genre, ni s'il n'existe pas.
    assert enregistrer(awa, id, champ="photo").status_code == 422
    assert enregistrer(awa, str(uuid4())).status_code == 422
    assert enregistrer(awa, id).status_code == 201


def test_un_fichier_qui_ne_change_pas_reste_permis(
    ouvrir: Callable[..., Ouverture], awa: TestClient, horloge: Horloge
) -> None:
    id = envoyer(awa).json()["id"]
    facture = enregistrer(awa, id).json()["id"]
    horloge.avancer(timedelta(days=3))
    with ouvrir() as koffi:
        connecter(koffi, KOFFI)
        assert koffi.put(f"{ADRESSE}/{facture}", json={"scan": [id]}).status_code == 200
        assert enregistrer(koffi, id).status_code == 422


def test_trop_grand(awa: TestClient, donnees: Path) -> None:
    refus = envoyer(awa, JPEG + b"\0" * 200, "photo.jpg", "photo")
    assert (refus.status_code, refus.json()["title"]) == (413, "Contenu trop volumineux")
    assert "la limite est de" in refus.json()["detail"]

    def sans_le_dire() -> Iterator[bytes]:
        """Envoie trop, sans annoncer la taille.

        Yields:
            Les morceaux.
        """
        for _ in range(30):
            yield b"\0" * 10

    assert envoyer(awa, sans_le_dire(), "photo.jpg", "photo").status_code == 413
    # Les autres routes gardent leur limite.
    assert awa.post(ADRESSE, content=b" " * 2_000_000).status_code == 413
    assert sur_le_disque(donnees) == []


def test_un_genre_refuse_ne_laisse_rien(scene: Scene, awa: TestClient, donnees: Path) -> None:
    refus = envoyer(awa, b"<script>alert(1)</script>", "facture.pdf")
    assert refus.status_code == 415
    assert "n'en est pas un" in refus.json()["detail"]
    assert envoyer(awa, PDF, "scan.pdf", "photo").status_code == 415
    assert envoyer(awa, b"").status_code == 415
    assert sur_le_disque(donnees) == []
    assert lire_la_base(scene, "select nom from fichiers_joints") == []


def recevoir_a_part(awa: TestClient, recevoir: Callable[[], Awaitable[dict[str, Any]]]) -> int:
    """Envoie un fichier dont le test tient lui-même le fil.

    Args:
        awa: Le navigateur.
        recevoir: Rend chaque morceau, comme un serveur ASGI.

    Returns:
        Le code de la réponse.
    """
    codes: list[int] = []

    async def noter(message: Any) -> None:  # noqa: ANN401
        """Retient le code de la réponse.

        Args:
            message: Morceau de réponse.
        """
        if message["type"] == "http.response.start":
            codes.append(message["status"])

    entetes = {
        "host": "acme.exemple.ci",
        "origin": "https://acme.exemple.ci",
        "cookie": "; ".join(f"{nom}={valeur}" for nom, valeur in awa.cookies.items()),
    }
    demande: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": ENVOI,
        "raw_path": ENVOI.encode(),
        "query_string": b"",
        "scheme": "https",
        "http_version": "1.1",
        "root_path": "",
        "client": ("127.0.0.1", 1),
        "server": ("acme.exemple.ci", 443),
        "headers": [(nom.encode(), valeur.encode()) for nom, valeur in entetes.items()],
    }
    assert awa.portal is not None
    awa.portal.call(awa.app, demande, recevoir, noter)
    return codes[0]


def test_un_envoi_coupe_ou_a_l_arret(
    scene: Scene, awa: TestClient, donnees: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(envois, "SILENCE", 0.2)
    ouvertes: list[Any] = []

    def raconter(*messages: dict[str, Any]) -> Callable[[], Awaitable[dict[str, Any]]]:
        """Prépare un envoi qui s'arrête après ces messages.

        Args:
            *messages: Ce que le serveur reçoit.

        Returns:
            La fonction à donner à l'application.
        """
        suite = iter(messages)

        async def recevoir() -> dict[str, Any]:
            """Rend le message suivant, puis plus rien.

            Returns:
                Le message.

            Raises:
                AssertionError: L'envoi a duré trop longtemps.
            """
            message = next(suite, None)
            if message is None:
                # L'envoi dure, et la base n'est à personne pendant ce temps.
                ouvertes.extend(
                    lire_la_base(
                        scene,
                        "select count(*) from pg_stat_activity "
                        "where datname = current_database() and state = 'idle in transaction'",
                    )
                )
                await asyncio.sleep(5)
                raise AssertionError
            return message

        return recevoir

    morceau = {"type": "http.request", "body": PDF, "more_body": True}
    assert recevoir_a_part(awa, raconter(morceau, {"type": "http.disconnect"})) == 408
    assert recevoir_a_part(awa, raconter(morceau)) == 408
    assert ouvertes == [0]
    assert sur_le_disque(donnees) == []


def test_menage(
    scene: Scene,
    ouvrir: Callable[..., Ouverture],
    donnees: Path,
    horloge: Horloge,
) -> None:
    with ouvrir() as awa:
        connecter(awa)
        oublie, garde, remplace, jete = (envoyer(awa, nom=f"{n}.pdf").json()["id"] for n in "abcd")
        enregistrer(awa, garde)
        facture = enregistrer(awa, remplace).json()["id"]
        awa.put(f"{ADRESSE}/{facture}", json={"scan": []})
        awa.delete(f"{ADRESSE}/{enregistrer(awa, jete).json()['id']}")
        envoyer(awa)
        assert len(sur_le_disque(donnees)) == 5
        horloge.avancer(timedelta(hours=26))
        connecter(awa, KOFFI)
        assert envoyer(awa).status_code == 201
    restes = {fichier.name for fichier in sur_le_disque(donnees)}
    assert {garde, jete} <= restes
    assert not {oublie, remplace} & restes
    assert len(restes) == 3
    # Koffi n'a rien effacé : c'est l'application.
    auteurs = (
        "select distinct auteur from audit where source = 'fichiers_joints' and geste = 'supprime'"
    )
    assert lire_la_base(scene, auteurs) == [None]


def test_un_fichier_qui_ne_s_efface_pas_garde_sa_ligne(
    scene: Scene, awa: TestClient, donnees: Path, horloge: Horloge
) -> None:
    id = envoyer(awa).json()["id"]
    (chemin,) = sur_le_disque(donnees)
    chemin.unlink()
    # Un dossier à sa place : l'effacer échoue, comme un fichier que Windows tient.
    chemin.mkdir()
    horloge.avancer(timedelta(hours=26))
    connecter(awa)
    assert envoyer(awa).status_code == 201
    assert UUID(id) in lire_la_base(scene, "select id from fichiers_joints")


def test_pas_de_place(awa: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    plein = SimpleNamespace(total=10**12, free=10**9)

    def lire_la_place(_: Path) -> SimpleNamespace:
        """Dit que le disque est presque plein.

        Args:
            _: Le dossier, inutile ici.

        Returns:
            Sa place.
        """
        return plein

    monkeypatch.setattr("shutil.disk_usage", lire_la_place)
    refus = envoyer(awa)
    assert (refus.status_code, refus.json()["title"]) == (507, "Place insuffisante")


def test_sans_dossier(ouvrir: Callable[..., Ouverture]) -> None:
    with ouvrir(dossier=None) as awa:
        connecter(awa)
        assert envoyer(awa).status_code == 503


def test_trop_d_envois_laisses(awa: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # De quoi remplir le champ deux fois et demie, et pas plus.
    monkeypatch.setitem(FICHIERS, "scan", Champ("essai_recus.scan", taille=len(PDF), nombre=1))
    monkeypatch.setattr(envois, "NON_ENREGISTRES", len(PDF) * 5 // 2)
    id = envoyer(awa).json()["id"]
    envoyer(awa)
    assert envoyer(awa).status_code == 429
    # Enregistrer libère la place.
    enregistrer(awa, id)
    assert envoyer(awa).status_code == 201


def test_un_fichier_disparu_se_dit(awa: TestClient, donnees: Path) -> None:
    id = envoyer(awa).json()["id"]
    facture = enregistrer(awa, id).json()["id"]
    sur_le_disque(donnees)[0].unlink()
    refus = awa.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}")
    assert refus.status_code == 404
    assert "Prévenez l'administrateur" in refus.json()["detail"]


def test_ouvrir_un_fichier_ne_retient_pas_la_base(
    awa: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    id = envoyer(awa).json()["id"]
    facture = enregistrer(awa, id).json()["id"]
    # Qui a pris chaque connexion : les tâches de fond de l'application, comme
    # la copie des droits, se servent aussi de la base, quand elles veulent.
    prises = dict[object, asyncio.Task[Any] | None]()
    demandes, pendant = set[asyncio.Task[Any] | None](), list[tuple[bool, int]]()

    def prendre(_: object, connexion: object, *__: object) -> None:
        """Note qui prend une connexion.

        Args:
            _: Celle du pilote, inutile ici.
            connexion: Celle de la réserve.
            *__: Le reste de l'événement, inutile ici.
        """
        prises[connexion] = asyncio.current_task()
        demandes.add(prises[connexion])

    def remettre(_: object, connexion: object) -> None:
        """Oublie une connexion rendue, souvent par une autre tâche que celle qui l'a prise.

        Args:
            _: Celle du pilote, inutile ici.
            connexion: Celle de la réserve.
        """
        prises.pop(connexion, None)

    rendre = Disque.rendre

    async def regarder(*recus: Any) -> Reponse | None:  # noqa: ANN401
        """Note si la demande s'est servie de la base, et ce qu'elle retient, puis rend le fichier.

        Args:
            *recus: Ce que reçoit « Disque.rendre ».

        Returns:
            Sa réponse.
        """
        demande = asyncio.current_task()
        pendant.append((demande in demandes, list(prises.values()).count(demande)))
        return await rendre(*recus)

    monkeypatch.setattr(Disque, "rendre", regarder)
    event.listen(Pool, "checkout", prendre)
    event.listen(Pool, "checkin", remettre)
    try:
        assert awa.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}").status_code == 200
    finally:
        event.remove(Pool, "checkout", prendre)
        event.remove(Pool, "checkin", remettre)
    assert pendant == [(True, 0)]


def test_plusieurs_pages_dans_l_ordre(awa: TestClient) -> None:
    un, deux, trois = (envoyer(awa, nom=f"page {n}.pdf").json()["id"] for n in (1, 2, 3))
    facture = enregistrer(awa, trois, un, trois).json()
    adresse = f"{ADRESSE}/{facture['id']}"

    def noms(reponse: Response) -> list[str]:
        """Lit le nom des fichiers d'une facture.

        Args:
            reponse: La facture.

        Returns:
            Les noms, dans l'ordre.
        """
        assert reponse.status_code == 200, reponse.text
        return [fichier["nom"] for fichier in reponse.json()["fichiers"]["scan"]]

    assert noms(awa.put(adresse, json={})) == ["page 3.pdf", "page 1.pdf"]
    assert noms(awa.put(adresse, json={"scan": [un, deux, trois]})) == [
        "page 1.pdf",
        "page 2.pdf",
        "page 3.pdf",
    ]
    assert noms(awa.put(adresse, json={"scan": [deux]})) == ["page 2.pdf"]
    # Un fichier n'est qu'à un élément, et ne se lit que par lui.
    assert enregistrer(awa, deux).status_code == 422
    autre = enregistrer(awa, un).json()["id"]
    assert awa.get(f"{ADRESSE}/{autre}/fichiers/scan/{un}").status_code == 200
    assert awa.get(f"{ADRESSE}/{autre}/fichiers/scan/{deux}").status_code == 404


def test_trop_de_fichiers(awa: TestClient) -> None:
    refus = enregistrer(awa, *(str(uuid4()) for _ in range(11)))
    assert refus.status_code == 422
    assert refus.json()["erreurs"][0]["message"] == "10 fichiers au plus."


def test_une_photo_perd_sa_position(scene: Scene, awa: TestClient, donnees: Path) -> None:
    recu = envoyer(awa, photo_situee(), "IMG_1.heic")
    assert recu.json()["nom"] == "IMG_1.jpg"
    (garde,) = sur_le_disque(donnees)
    contenu = garde.read_bytes()
    assert b"GPS" not in contenu
    assert recu.json()["taille"] == len(contenu)
    assert lire_la_base(scene, "select empreinte from fichiers_joints") == [
        sha256(contenu).hexdigest()
    ]


def test_un_client_ne_prend_pas_la_place_des_autres(ouvrir: Callable[..., Ouverture]) -> None:
    with ouvrir(place_par_client=2 * len(PDF)) as awa:
        connecter(awa)
        assert [envoyer(awa).status_code for _ in range(2)] == [201, 201]
        refus = envoyer(awa)
        assert (refus.status_code, refus.json()["title"]) == (507, "Place insuffisante")
        assert "votre entreprise est plein" in refus.json()["detail"]
    with ouvrir("globex", place_par_client=len(PDF)) as autre:
        connecter(autre)
        # Un peu trop grand pour ce qui reste : refusé une fois reçu, et rien n'est gardé.
        assert envoyer(autre, PDF + b"%").status_code == 507
        assert envoyer(autre).status_code == 201


@pytest.mark.parametrize(("limite", "ecrite"), [(None, 0), (5_000, 5_000)])
def test_la_limite_suivie_est_ecrite(
    ouvrir: Callable[..., Ouverture], donnees: Path, limite: int | None, ecrite: int
) -> None:
    # « kora-wrapper tenant place » la lit : voir TestLimiteCommune, dans Kora.
    with ouvrir(place_par_client=limite):
        assert json.loads((donnees / "place.json").read_text()) == {
            "par_client": ecrite,
            "rangement": "disque",
        }


def test_un_client_a_sa_propre_place(ouvrir: Callable[..., Ouverture], scene: Scene) -> None:
    def donner(place: str) -> None:
        """Règle la place d'Acme, comme « kora-wrapper tenant place ».

        Args:
            place: Octets, « 0 » sans limite, ou « null » pour suivre celle de tous.
        """
        ordre = f"update kora.tenants set place = {place} where identifiant = 'acme'"  # noqa: S608
        executer(scene.adresses, ordre)

    with ouvrir(place_par_client=len(PDF)) as awa:
        connecter(awa)
        donner(str(2 * len(PDF)))
        assert [envoyer(awa).status_code for _ in range(3)] == [201, 201, 507]
        # Suivi aussitôt, sans redémarrer.
        donner("0")
        assert envoyer(awa).status_code == 201
        donner("null")
        assert envoyer(awa).status_code == 507
    donner("1")
    # Celle d'Acme ne vaut pas pour les autres.
    with ouvrir("globex", place_par_client=None) as autre:
        connecter(autre)
        assert envoyer(autre).status_code == 201


def test_le_menage_passe_avant_de_refuser(
    ouvrir: Callable[..., Ouverture], horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(menages, "NOMBRE", 2)
    with ouvrir(place_par_client=5 * len(PDF)) as awa:
        connecter(awa)
        assert [envoyer(awa).status_code for _ in range(6)] == [201] * 5 + [507]
        horloge.avancer(timedelta(hours=26))
        connecter(awa)
        # Tout ce qui a vieilli part, même au-delà d'un seul passage.
        assert [envoyer(awa).status_code for _ in range(6)] == [201] * 5 + [507]


def test_deux_envois_ensemble_ne_depassent_pas_la_limite(
    ouvrir: Callable[..., Ouverture], monkeypatch: pytest.MonkeyPatch
) -> None:
    compter = envois.ReceptionDeFichier._exiger_l_espace_du_client  # pyright: ignore[reportPrivateUsage]

    async def lentement(reception: envois.ReceptionDeFichier, taille: int) -> None:
        """Compte, puis laisse à l'autre envoi le temps de compter aussi.

        Args:
            reception: L'envoi.
            taille: Octets à ajouter.
        """
        await compter(reception, taille)
        await asyncio.sleep(0.2)

    monkeypatch.setattr(envois.ReceptionDeFichier, "_exiger_l_espace_du_client", lentement)
    with ouvrir(place_par_client=len(PDF)) as awa, ThreadPoolExecutor() as fils:
        connecter(awa)
        envoyes = [fils.submit(envoyer, awa) for _ in range(2)]
        assert sorted(envoye.result().status_code for envoye in envoyes) == [201, 507]


def test_trois_envois_a_la_fois(awa: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ouvrir = Attente.ouvrir

    def lentement(attente: Attente, taille: int) -> Path:
        """Fait durer l'envoi.

        Args:
            attente: L'attente.
            taille: Octets attendus.

        Returns:
            L'emplacement.
        """
        time.sleep(0.5)
        return ouvrir(attente, taille)

    monkeypatch.setattr(Attente, "ouvrir", lentement)
    with ThreadPoolExecutor() as fils:
        envoyes = [fils.submit(envoyer, awa) for _ in range(4)]
        assert sorted(envoye.result().status_code for envoye in envoyes) == [201, 201, 201, 429]
    # Un envoi fini rend sa place.
    assert envoyer(awa).status_code == 201


def test_la_corbeille_videe_n_accuse_personne(
    scene: Scene, awa: TestClient, donnees: Path, horloge: Horloge
) -> None:
    id = envoyer(awa).json()["id"]
    vieille = enregistrer(awa, id).json()["id"]
    awa.delete(f"{ADRESSE}/{vieille}")
    executer(
        scene.adresses,
        f"select set_config('{MIGRATION}', 'oui', true)",
        "alter table essai_recus no force row level security",
        "update essai_recus set supprime_le = supprime_le - interval '31 days' "
        "where supprime_le is not null",
        "alter table essai_recus force row level security",
    )
    connecter(awa, KOFFI)
    # Koffi supprime la sienne : la vieille s'efface alors pour de bon, avec son lien.
    awa.delete(f"{ADRESSE}/{enregistrer(awa).json()['id']}")
    partis = "from audit where source = 'fichiers_de_essai_recus' and geste <> 'ajoute'"
    assert lire_la_base(scene, f"select auteur {partis}") == [None]
    # Son fichier suit, au ménage d'après.
    horloge.avancer(timedelta(hours=26))
    connecter(awa)
    assert envoyer(awa).status_code == 201
    assert id not in {fichier.name for fichier in sur_le_disque(donnees)}


def test_un_autre_client_ne_lit_rien(awa: TestClient, ouvrir: Callable[..., Ouverture]) -> None:
    id = envoyer(awa).json()["id"]
    facture = enregistrer(awa, id).json()["id"]
    with ouvrir("globex") as autre:
        connecter(autre)
        assert autre.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}").status_code == 404
        sienne = enregistrer(autre).json()["id"]
        assert autre.get(f"{ADRESSE}/{sienne}/fichiers/scan/{id}").status_code == 404


def test_un_envoi_qui_disparait_n_empeche_pas_de_demarrer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    attente = Attente(tmp_path)
    vieux = attente.ouvrir(1)
    vieux.touch()
    os.utime(vieux, (0, 0))
    # Un dossier ne s'efface pas ainsi, comme un fichier que Windows tient.
    (tmp_path / "dossier").mkdir()
    os.utime(tmp_path / "dossier", (0, 0))

    def lire_le_dossier(dossier: Path) -> list[Path]:
        """Donne aussi un fichier qui vient de partir.

        Args:
            dossier: L'attente.

        Returns:
            Ce qu'elle contenait.
        """
        return [dossier / "parti", dossier / "dossier", vieux]

    monkeypatch.setattr(Path, "iterdir", lire_le_dossier)
    attente.vider()
    assert not vieux.exists()
    assert "dossier" in caplog.text
    assert "parti" not in caplog.text


def test_rien_n_entre_sans_antivirus(
    ouvrir: Callable[..., Ouverture], donnees: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        faux_clamav() as service,
        ouvrir(antivirus="exige", clamav=service.adresse) as awa,
    ):
        connecter(awa)
        assert envoyer(awa).status_code == 201
        refus = envoyer(awa, VIRUS)
        assert refus.status_code == 415
        assert "un virus dans ce fichier (Essai.Virus)" in refus.json()["detail"]
        assert "Virus refusé : Essai.Virus" in caplog.text
        # Ce que l'antivirus a lu est ce qui est arrivé, avant tout changement.
        assert envoyer(awa, photo_situee(), "IMG_1.jpg").status_code == 201
        assert photo_situee() in service.recus
    with ouvrir(antivirus="exige", clamav="127.0.0.1:1") as awa:
        connecter(awa)
        muet = envoyer(awa)
        assert muet.status_code == 503
        assert "antivirus" in muet.json()["detail"]
    assert len(sur_le_disque(donnees)) == 2
    assert not list((donnees / "fichiers" / "attente").iterdir())


def test_l_antivirus_du_serveur_bloque_un_envoi(
    ouvrir: Callable[..., Ouverture], donnees: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protege = True
    ouvrir_vraiment: Any = Path.open

    def ouvrir_surveille(fichier: Path, *reste: Any, **options: Any) -> Any:  # noqa: ANN401
        """Remplace « Path.open », comme un antivirus qui regarde tout ce qui s'ouvre.

        Args:
            fichier: Le fichier.
            *reste: La suite des arguments.
            **options: Les arguments nommés.

        Returns:
            Le fichier ouvert.

        Raises:
            PermissionError: Il contient le faux virus.
        """
        attendu = protege and fichier.parent.name == "attente" and fichier.exists()
        if attendu:
            with ouvrir_vraiment(fichier, "rb") as contenu:
                if INOFFENSIF in contenu.read():
                    raise PermissionError(errno.EPERM, "bloqué", str(fichier))
        return ouvrir_vraiment(fichier, *reste, **options)

    monkeypatch.setattr(antivirus, "FAUX_VIRUS", INOFFENSIF)
    monkeypatch.setattr(Path, "open", ouvrir_surveille)
    monkeypatch.setattr(antivirus, "REGARDS", (0.01,))
    with ouvrir(antivirus="systeme") as awa:
        connecter(awa)
        assert envoyer(awa).status_code == 201
        refus = envoyer(awa, b"%PDF-1.7 " + INOFFENSIF)
        assert refus.status_code == 415
        assert "l'antivirus de ce serveur" in refus.json()["detail"]
    protege = False
    with ouvrir(antivirus="systeme") as awa:
        connecter(awa)
        assert envoyer(awa).status_code == 503
    assert len(sur_le_disque(donnees)) == 1
    assert not list((donnees / "fichiers" / "attente").iterdir())


def test_vider_l_attente(tmp_path: Path) -> None:
    attente = Attente(tmp_path / "attente")
    attente.vider()
    vieux, recent = attente.ouvrir(1), attente.ouvrir(1)
    for fichier in (vieux, recent):
        fichier.touch()
    os.utime(vieux, (vieille_date := time.time() - 90_000, vieille_date))
    attente.vider()
    assert not vieux.exists()
    assert recent.exists()


def test_l_application_seule_joint_ce_qu_elle_veut(scene: Scene, awa: TestClient) -> None:
    id = UUID(envoyer(awa).json()["id"])

    async def verifier_seule(base: Base) -> None:
        """Joint un fichier sans agir pour personne.

        Args:
            base: La base.
        """
        async with base.session(scene.acme) as session:
            ligne = LigneEssai()
            session.add(ligne)
            await session.flush()
            await joindre(session, FichierDEssai, FICHIERS, Saisie(scan=[id]), ligne.id)
            with pytest.raises(SaisieRefuseeError):
                await joindre(session, FichierDEssai, FICHIERS, Saisie(photo=[id]), ligne.id)

    scene.faire(verifier_seule)


def test_deux_personnes_joignent_le_meme_fichier(scene: Scene, awa: TestClient) -> None:
    id = UUID(envoyer(awa).json()["id"])

    async def joindre_ensemble(base: Base) -> None:
        """Joint un fichier à deux factures, la seconde avant que la première soit enregistrée.

        Args:
            base: La base.
        """

        async def ajouter_une_facture(jointe: asyncio.Event, attente: float) -> None:
            """Ajoute une facture avec le fichier.

            Args:
                jointe: Dit que le fichier est joint.
                attente: Secondes avant d'enregistrer.
            """
            async with base.session(scene.acme) as session:
                ligne = LigneEssai()
                session.add(ligne)
                await session.flush()
                await joindre(session, FichierDEssai, FICHIERS, Saisie(scan=[id]), ligne.id)
                jointe.set()
                await asyncio.sleep(attente)

        jointe = asyncio.Event()
        async with asyncio.TaskGroup() as groupe:
            groupe.create_task(ajouter_une_facture(jointe, 0.5))
            await jointe.wait()
            with pytest.raises(SaisieRefuseeError):
                await ajouter_une_facture(asyncio.Event(), 0)

    scene.faire(joindre_ensemble)
    assert lire_la_base(scene, "select count(*) from fichiers_de_essai_recus") == [1]


@pytest.fixture
def stockage() -> Iterator[FauxStockage]:
    """Lance un faux stockage S3.

    Yields:
        Le service.
    """
    with faux_stockage() as service:
        yield service


def test_un_stockage_s3_remplace_le_disque(
    ouvrir: Callable[..., Ouverture],
    scene: Scene,
    donnees: Path,
    stockage: FauxStockage,
    horloge: Horloge,
) -> None:
    with ouvrir(stockage=stockage.acces) as awa:
        connecter(awa)
        id = envoyer(awa).json()["id"]
        facture = enregistrer(awa, id).json()["id"]
        assert not sur_le_disque(donnees)
        lue = awa.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}")
        assert (lue.status_code, lue.content) == (200, PDF)
        assert lue.headers["content-disposition"].startswith("inline")
        debut = awa.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}", headers={"range": "bytes=0-3"})
        assert (debut.status_code, debut.content) == (206, PDF[:4])
        # Un envoi oublié s'efface aussi du stockage.
        envoyer(awa)
        horloge.avancer(timedelta(hours=26))
        connecter(awa)
        envoyer(awa)
        cles = {adresse.rsplit("/", 1)[1] for adresse in stockage.gardes}
        assert cles == {str(cle) for cle in lire_la_base(scene, "select id from fichiers_joints")}
        assert len(cles) == 2


def test_un_stockage_en_panne_n_arrete_que_les_fichiers(
    ouvrir: Callable[..., Ouverture], scene: Scene, donnees: Path, stockage: FauxStockage
) -> None:
    with ouvrir(stockage=stockage.acces) as awa:
        connecter(awa)
        id = envoyer(awa).json()["id"]
        facture = enregistrer(awa, id).json()["id"]
        stockage.panne = (403, "AccessDenied")
        refus = envoyer(awa)
        assert refus.status_code == 503
        assert "n'est pas gardé" in refus.json()["detail"]
        # Rien ne compte dans la place du client, et rien ne reste en attente.
        assert lire_la_base(scene, "select id from fichiers_joints") == [UUID(id)]
        assert not sur_le_disque(donnees)
        assert awa.get(f"{ADRESSE}/{facture}/fichiers/scan/{id}").status_code == 503
        assert enregistrer(awa).status_code == 201

        # Il a tout reçu, puis s'est tu : la ligne reste, pour que le ménage efface le fichier.
        stockage.panne, stockage.muet = None, True
        assert envoyer(awa).status_code == 503
        assert len(lire_la_base(scene, "select id from fichiers_joints")) == 2


def test_le_menage_passe_un_fichier_que_le_stockage_refuse(
    ouvrir: Callable[..., Ouverture], stockage: FauxStockage, horloge: Horloge
) -> None:
    with ouvrir(stockage=stockage.acces) as awa:
        connecter(awa)
        for _ in range(3):
            envoyer(awa)
        horloge.avancer(timedelta(hours=26))
        connecter(awa)
        stockage.panne = (403, "AccessDenied")
        stockage.demandes.clear()
        envoyer(awa)
        # Refusé pour l'un ne dit rien des autres : sinon le premier bloquerait tout, pour toujours.
        assert [d.split()[0] for d in stockage.demandes] == ["DELETE"] * 3 + ["PUT"]


def test_le_menage_s_arrete_a_l_heure(
    ouvrir: Callable[..., Ouverture],
    stockage: FauxStockage,
    horloge: Horloge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with ouvrir(stockage=stockage.acces) as awa:
        connecter(awa)
        for _ in range(3):
            envoyer(awa)
        horloge.avancer(timedelta(hours=26))
        connecter(awa)
        stockage.demandes.clear()
        monkeypatch.setattr(envois, "MENAGE", 0)
        assert envoyer(awa).status_code == 201
        assert [d.split()[0] for d in stockage.demandes] == ["DELETE", "PUT"]


def test_le_menage_s_arrete_quand_le_stockage_ne_repond_pas(
    ouvrir: Callable[..., Ouverture], scene: Scene, stockage: FauxStockage, horloge: Horloge
) -> None:
    with ouvrir(stockage=stockage.acces) as awa:
        connecter(awa)
        for _ in range(3):
            envoyer(awa)
        horloge.avancer(timedelta(hours=26))
        connecter(awa)
        stockage.muet = True
        stockage.demandes.clear()
        envoyer(awa)
        # Un seul essai, et non trois : chacun peut durer.
        assert [demande.split()[0] for demande in stockage.demandes] == ["DELETE", "PUT"]
        assert len(lire_la_base(scene, "select id from fichiers_joints")) == 4


def test_le_rangement_suivi_est_ecrit(tmp_path: Path) -> None:
    # « kora-wrapper stockage » le lit : voir RangementSuivi, dans Kora.
    adresse = "https://fichiers.exemple.ci:8333/kora"
    asyncio.run(place.noter(tmp_path, None, adresse))
    assert json.loads((tmp_path / place.ETAT).read_text())["rangement"] == adresse
