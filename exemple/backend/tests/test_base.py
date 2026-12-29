"""Données des clients, sur un vrai PostgreSQL : chacun ne voit que les siennes."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.base import connexion, migrer
from app.base.client import ClientCourant, SessionDuClient
from app.base.connexion import (
    Base,
    BaseIndisponibleError,
    OuvrirSession,
    TravailArreteError,
)
from app.base.isolation import IsolationIncompleteError
from app.base.tables import plusieurs_parmi
from app.comptes.acces import publique
from app.principal import creer_api
from app.reglages import Reglages
from tests.donnees import (
    SECRET,
    TEMPORAIRES,
    Adresses,
    Facture,
    Relais,
    creer_client,
    creer_factures,
    en_transaction,
    executer,
    mettre_a_jour,
    ouverte,
    par_un_relais,
    socle,
)


@pytest.fixture
def factures(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec la table des factures d'exemple.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    creer_factures(base_a_jour)
    return base_a_jour


async def numeros(base: Base, client: UUID) -> list[str]:
    """Lit les factures qu'un client voit.

    Args:
        base: La base ouverte.
        client: Client qui regarde.

    Returns:
        Leurs numéros, triés.
    """
    async with base.session(client) as session:
        return list(await session.scalars(sa.select(Facture.numero).order_by(Facture.numero)))


async def facturer(base: Base, client: UUID, *numeros: str) -> None:
    """Ajoute des factures à un client, dans un même travail.

    Args:
        base: La base ouverte.
        client: Client à qui elles sont.
        *numeros: Leurs numéros.
    """
    async with base.session(client) as session:
        session.add_all(Facture(numero=numero, montant=Decimal(1)) for numero in numeros)


async def executer_chez(
    base: Base, client: UUID, *ordres: str, valeurs: dict[str, str] | None = None
) -> None:
    """Exécute des ordres SQL avec le compte de l'application, dans un même travail.

    Args:
        base: La base ouverte.
        client: Client servi.
        *ordres: Ordres SQL.
        valeurs: Valeurs que les ordres attendent.
    """
    async with base.session(client) as session:
        for ordre in ordres:
            await session.execute(sa.text(ordre), valeurs or {})


async def client_par_defaut(base: Base) -> UUID:
    """Trouve le client créé par la première migration.

    Args:
        base: La base ouverte.

    Returns:
        Son identifiant.
    """
    client = await base.trouver_client("defaut")
    assert client is not None
    return client


async def attendre(condition: Callable[[], bool]) -> None:
    """Attend qu'une condition soit vraie, dix secondes au plus.

    Args:
        condition: Fonction appelée vingt fois par seconde.
    """
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.05)
    pytest.fail("La condition attendue n'arrive pas.")


async def servir(base: Base, client: UUID, nom: str, tour: int) -> None:
    """Ajoute une facture à un client, et vérifie qu'il ne voit que les siennes.

    Args:
        base: La base ouverte.
        client: Client servi.
        nom: Son nom, par lequel commencent ses numéros.
        tour: Suite du numéro.
    """
    async with base.session(client) as session:
        session.add(Facture(numero=f"{nom}-{tour:02}", montant=Decimal("10.50")))
        await session.flush()
        # Laisse l'autre client passer au milieu de ce travail.
        await asyncio.sleep(0)
        vues = await session.scalars(sa.select(Facture.numero))
        assert all(numero.startswith(nom) for numero in vues)


@pytest.mark.anyio
async def test_deux_clients_ne_se_voient_jamais(factures: Adresses) -> None:
    acme, globex = (creer_client(factures, nom) for nom in ("acme", "globex"))

    async with ouverte(factures.application) as base:
        # Bien plus de demandes que de connexions : chacune sert les deux clients.
        async with asyncio.TaskGroup() as groupe:
            for tour in range(40):
                groupe.create_task(servir(base, acme, "acme", tour))
                groupe.create_task(servir(base, globex, "globex", tour))
        assert await numeros(base, acme) == [f"acme-{tour:02}" for tour in range(40)]
        assert await numeros(base, globex) == [f"globex-{tour:02}" for tour in range(40)]


@pytest.mark.anyio
async def test_un_client_n_ecrit_pas_chez_un_autre(factures: Adresses) -> None:
    acme, globex = (creer_client(factures, nom) for nom in ("acme", "globex"))
    vol = "insert into factures_de_test (tenant_id, id, numero, montant) " + (
        "values (cast(cast(:client as text) as uuid), gen_random_uuid(), 'volée', 1)"
    )

    async with ouverte(factures.application) as base:
        await facturer(base, globex, "g")
        with pytest.raises(ProgrammingError, match="row-level security"):
            await executer_chez(base, acme, vol, valeurs={"client": str(globex)})
        await executer_chez(
            base, acme, "update factures_de_test set numero = 'x'", "delete from factures_de_test"
        )
        assert await numeros(base, globex) == ["g"]


@pytest.mark.anyio
async def test_le_client_reste_apres_une_validation_au_milieu(factures: Adresses) -> None:
    acme = creer_client(factures, "acme")

    async with ouverte(factures.application) as base:
        async with base.session(acme) as session:
            session.add(Facture(numero="1", montant=Decimal(1)))
            await session.commit()
            session.add(Facture(numero="2", montant=Decimal(1)))
            await session.rollback()
            session.add(Facture(numero="3", montant=Decimal(1)))
        assert await numeros(base, acme) == ["1", "3"]


async def facturer_puis(base: Base, client: UUID, suite: Callable[[], Awaitable[None]]) -> None:
    """Ajoute une facture, puis fait autre chose avant de valider.

    Args:
        base: La base ouverte.
        client: Client à qui est la facture.
        suite: Ce qui se passe entre l'ajout et la validation.
    """
    async with base.session(client) as session:
        session.add(Facture(numero="1", montant=Decimal(1)))
        await session.flush()
        await suite()


async def oublier_un_fichier() -> None:
    """Échoue comme un code qui cherche un fichier absent.

    Raises:
        FileNotFoundError: Toujours.
    """
    raise FileNotFoundError("modele.pdf")


@pytest.mark.anyio
async def test_une_erreur_defait_tout_le_travail(factures: Adresses) -> None:
    acme = creer_client(factures, "acme")

    async with ouverte(factures.application) as base:
        # Une panne du code, même de la famille des erreurs réseau, n'accuse pas la base.
        with pytest.raises(FileNotFoundError):
            await facturer_puis(base, acme, oublier_un_fichier)
        assert base.prete
        assert await numeros(base, acme) == []


@pytest.mark.anyio
async def test_une_contrainte_refusee_remonte_telle_quelle(factures: Adresses) -> None:
    acme = creer_client(factures, "acme")

    async with ouverte(factures.application) as base:
        with pytest.raises(IntegrityError, match="numero"):
            await facturer(base, acme, "1", "1")
        assert base.prete


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("ecrit", "admis"),
    [
        ("{lait}", True),
        ("{lait,arachide}", True),
        ("{}", False),
        ("{inconnu}", False),
        ("{lait,null}", False),
        # Une liste de listes : l'API ne saurait pas la lire.
        ("{{lait},{arachide}}", False),
    ],
)
async def test_plusieurs_choix_ne_s_ecrivent_que_d_une_facon(
    base_a_jour: Adresses, ecrit: str, admis: bool
) -> None:
    regle = plusieurs_parmi("allergies", ["lait", "arachide"])
    # En texte d'abord, comme dans un script : le pilote attendrait sinon une liste.
    ligne = "select cast(cast(:ecrit as text) as text[]) as allergies"
    demande = f"select {regle} from ({ligne}) as t"  # noqa: S608
    async with ouverte(base_a_jour.application) as base:
        client = await client_par_defaut(base)
        async with base.session(client) as session:
            assert await session.scalar(sa.text(demande), {"ecrit": ecrit}) is admis


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("ordres", "valeurs"),
    [
        (["select cast(:n as integer)"], {"n": "douze"}),
        (["select 1 / 0"], {}),
    ],
    ids=["mauvais type", "calcul impossible"],
)
async def test_une_requete_refusee_ne_ferme_pas_la_base(
    base_a_jour: Adresses, ordres: list[str], valeurs: dict[str, str]
) -> None:
    async with ouverte(base_a_jour.application) as base:
        client = await client_par_defaut(base)
        with pytest.raises(DBAPIError):
            await executer_chez(base, client, *ordres, valeurs=valeurs)
        assert base.prete


@pytest.mark.anyio
async def test_une_requete_trop_longue_est_arretee(
    base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "DUREE", 1)
    async with ouverte(base_a_jour.application) as base:
        client = await client_par_defaut(base)
        with pytest.raises(TravailArreteError) as arret:
            await executer_chez(
                base,
                client,
                "select pg_sleep(cast(cast(:n as text) as float))",
                valeurs={"n": "20"},
            )
        assert not arret.value.occupe
        # Le journal en garde la requête, jamais les valeurs.
        assert "pg_sleep" in arret.value.requete
        assert "20" not in arret.value.requete
        assert base.prete
        # Un long rapport demande plus, pour lui seul.
        await executer_chez(
            base, client, "set local statement_timeout = '5s'", "select pg_sleep(1.2)"
        )
        with pytest.raises(TravailArreteError):
            await executer_chez(base, client, "select pg_sleep(20)")


@pytest.mark.anyio
async def test_on_n_attend_pas_sans_fin_un_element_tenu_par_un_autre(
    factures: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "ATTENTE_ELEMENT", 1)
    acme = creer_client(factures, "acme")
    changer = "update factures_de_test set montant = montant + 1"
    async with ouverte(factures.application) as base:
        await facturer(base, acme, "1")
        async with base.session(acme) as session:
            await session.execute(sa.text(changer))
            with pytest.raises(TravailArreteError) as arret:
                await executer_chez(base, acme, changer)
        assert arret.value.occupe
        assert base.prete
        await executer_chez(base, acme, changer)
        async with base.session(acme) as session:
            assert await session.scalar(sa.select(Facture.montant)) == Decimal(3)


def test_les_migrations_n_ont_pas_de_duree_maximale(base_a_jour: Adresses) -> None:
    def durees(liee: sa.Connection) -> list[str]:
        """Lit les deux durées du compte propriétaire.

        Args:
            liee: Sa connexion.

        Returns:
            Les durées ; « 0 » veut dire « sans limite ».
        """
        return [
            liee.execute(sa.text(f"show {nom}")).scalar_one()
            for nom in ("statement_timeout", "lock_timeout")
        ]

    assert en_transaction(base_a_jour, durees) == ["0", "0"]


@pytest.mark.parametrize(
    ("tenue", "phrase"),
    [
        (False, "Cette demande prend trop de temps"),
        (True, "Quelqu'un d'autre est en train de changer la même chose"),
    ],
)
def test_l_api_dit_pourquoi_un_travail_est_arrete(
    factures: Adresses,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tenue: bool,
    phrase: str,
) -> None:
    monkeypatch.setattr(connexion, "DUREE", 2)
    monkeypatch.setattr(connexion, "ATTENTE_ELEMENT", 1)
    api = socle(
        Reglages(
            hote="127.0.0.1", port=1, secret=SECRET, base=factures.application, resolution="aucune"
        )
    )
    changer = sa.text("update factures_de_test set montant = 2")

    @api.get("/essai", dependencies=[publique()])
    async def essayer(session: SessionDuClient, client: ClientCourant) -> None:  # pyright: ignore[reportUnusedFunction]
        """Fait une requête trop longue, ou attend une facture tenue par un autre travail.

        Args:
            session: Session de la base.
            client: Client de la demande.
        """
        if not tenue:
            await session.execute(sa.text("select pg_sleep(20)"))
            return
        base = cast("Base", api.state.base)
        session.add(Facture(numero="1", montant=Decimal(1)))
        await session.commit()
        async with base.session(client) as autre:
            await autre.execute(changer)
            await session.execute(changer)

    with TestClient(api) as visite:
        reponse = visite.get("/essai")
        assert reponse.status_code == 503, reponse.text
        assert reponse.json()["detail"].startswith(phrase)
        assert visite.get("/api/etat").json()["base"] == "prete"
    assert "Requête arrêtée par PostgreSQL sur GET /essai" in caplog.text


@pytest.mark.anyio
async def test_trouve_un_client_actif_seulement(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    globex = creer_client(base_a_jour, "globex")
    creer_client(base_a_jour, "parti", actif=False)

    async with ouverte(base_a_jour.application) as base:
        trouves = [await base.trouver_client(nom) for nom in ("acme", "globex", "parti", "inconnu")]

    assert trouves == [acme, globex, None, None]


@pytest.mark.anyio
async def test_l_application_ne_lit_pas_la_liste_des_clients(base_a_jour: Adresses) -> None:
    async with ouverte(base_a_jour.application) as base:
        client = await client_par_defaut(base)
        with pytest.raises(ProgrammingError, match="kora"):
            await executer_chez(base, client, "select * from kora.tenants")


@pytest.mark.anyio
async def test_refuse_un_compte_qui_cree_des_tables_temporaires(factures: Adresses) -> None:
    # De quoi tromper une fonction de la base, avec une table qui porte le nom d'une autre.
    executer(factures, TEMPORAIRES.format("grant", "to"))
    base = Base(factures.application)
    try:
        with pytest.raises(IsolationIncompleteError, match="créer des tables temporaires"):
            await base.ouvrir()
    finally:
        await base.fermer()
        executer(factures, TEMPORAIRES.format("revoke", "from"))


@pytest.mark.anyio
async def test_refuse_une_base_qui_ne_separe_pas(factures: Adresses) -> None:
    base = Base(factures.proprietaire)
    with pytest.raises(IsolationIncompleteError, match="possède des tables"):
        await base.ouvrir()
    await base.fermer()

    executer(factures, "alter table factures_de_test disable row level security")
    base = Base(factures.application)
    with pytest.raises(IsolationIncompleteError, match=r"factures_de_test n'a pas de sécurité"):
        await base.ouvrir()
    await base.fermer()


@pytest.mark.anyio
async def test_une_base_en_retard_attend_ses_migrations(
    base_vide: Adresses, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(connexion, "PAUSE", 1)
    caplog.set_level(logging.INFO, "app")

    async with ouverte(base_vide.application) as base:
        assert not base.prete
        with pytest.raises(BaseIndisponibleError):
            await base.trouver_client("defaut")
        mettre_a_jour(base_vide)
        await attendre(lambda: base.prete)

    assert "la base est à la version vide, le code attend la" in caplog.text
    assert "✓ Base de données prête" in caplog.text


@pytest.mark.anyio
async def test_une_base_perdue_revient_seule(
    factures: Adresses, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(connexion, "PAUSE", 1)
    acme = creer_client(factures, "acme")
    relais = Relais(factures.application)
    await relais.ouvrir()

    async with ouverte(par_un_relais(factures.application, relais.port)) as base:
        assert await numeros(base, acme) == []

        # Coupée au milieu d'un travail : rien n'est écrit.
        with pytest.raises(BaseIndisponibleError):
            await facturer_puis(base, acme, relais.couper)
        assert not base.prete
        with pytest.raises(BaseIndisponibleError):
            await numeros(base, acme)

        await relais.ouvrir()
        await attendre(lambda: base.prete)
        assert await numeros(base, acme) == []
    await relais.couper()

    # Une seule ligne au journal, quel que soit le nombre de demandes refusées.
    assert caplog.text.count("PostgreSQL ne répond plus") == 1


@pytest.mark.anyio
async def test_une_base_perdue_pendant_qu_elle_ne_sert_pas(
    factures: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "PAUSE", 1)
    acme = creer_client(factures, "acme")
    relais = Relais(factures.application)
    await relais.ouvrir()

    async with ouverte(par_un_relais(factures.application, relais.port)) as base:
        await relais.couper()
        await relais.ouvrir()
        # Redémarrée entre deux demandes : la suivante ne s'en aperçoit pas.
        assert await numeros(base, acme) == []
        await relais.couper()
        with pytest.raises(BaseIndisponibleError):
            await numeros(base, acme)


@pytest.mark.anyio
async def test_sonder_voit_un_arret_que_rien_n_a_revele(
    base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "PAUSE", 1)
    relais = Relais(base_a_jour.application)
    await relais.ouvrir()

    async with ouverte(par_un_relais(base_a_jour.application, relais.port)) as base:
        assert await base.sonder()
        await relais.couper()
        assert base.prete
        assert not await base.sonder()

        await relais.ouvrir()
        await attendre(lambda: base.prete)
        assert await base.sonder()
    await relais.couper()


@pytest.mark.parametrize("developpement", [True, False])
def test_l_etat_ne_sonde_la_base_qu_en_developpement(
    base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch, *, developpement: bool
) -> None:
    sonder = AsyncMock(return_value=False)
    monkeypatch.setattr(Base, "sonder", sonder)
    reglages = Reglages(
        hote="127.0.0.1",
        port=1,
        secret=SECRET,
        base=base_a_jour.application,
        developpement=developpement,
    )

    with TestClient(creer_api(reglages)) as client:
        etat = client.get("/api/etat").json()["base"]

    assert etat == ("indisponible" if developpement else "prete")
    assert sonder.await_count == developpement


@pytest.mark.anyio
async def test_trop_de_demandes_n_est_pas_une_panne(
    base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Une seconde pour une connexion libre, que l'application retient en se préparant. En
    # ouvrir quinze d'un coup peut prendre plus longtemps sur un poste chargé.
    with monkeypatch.context() as court:
        court.setattr(connexion, "ATTENTE", 1)
        base = Base(base_a_jour.application)
    try:
        await base.ouvrir()
        client = await client_par_defaut(base)
        async with asyncio.TaskGroup() as groupe:
            # Toutes les connexions que l'application s'autorise.
            for _ in range(15):
                groupe.create_task(executer_chez(base, client, "select pg_sleep(1.6)"))
            await asyncio.sleep(0.2)
            with pytest.raises(BaseIndisponibleError):
                await base.trouver_client("defaut")
            assert base.prete
    finally:
        await base.fermer()


@pytest.mark.anyio
async def test_postgresql_sans_connexion_libre_n_est_pas_une_panne(base_a_jour: Adresses) -> None:
    limite = f'alter database "{make_url(base_a_jour.application).database}" connection limit'
    try:
        async with ouverte(base_a_jour.application) as base:
            client = await client_par_defaut(base)
            async with base.session(client) as session:
                # Un autre logiciel a pris toutes les autres connexions du serveur.
                await asyncio.to_thread(executer, base_a_jour, f"{limite} 1")
                with pytest.raises(BaseIndisponibleError):
                    await base.trouver_client("defaut")
                assert base.prete
                # Qui a déjà la sienne continue.
                assert await session.scalar(sa.text("select 1")) == 1
    finally:
        await asyncio.to_thread(executer, base_a_jour, f"{limite} -1")


@pytest.mark.anyio
async def test_un_report_impossible_n_empeche_pas_de_demarrer(
    base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(connexion, "PAUSE", 0.1)
    essais: list[None] = []

    async def reporter(_: OuvrirSession) -> list[UUID]:
        """Échoue deux fois, comme sur une base en lecture seule, puis réussit.

        Args:
            _: De quoi ouvrir une session, inutile ici.

        Returns:
            Aucun client fermé.

        Raises:
            RuntimeError: Aux deux premiers essais.
        """
        essais.append(None)
        if len(essais) < 3:
            raise RuntimeError("lecture seule")
        return []

    base = Base(base_a_jour.application)
    base.au_retour = reporter
    try:
        await base.ouvrir()
        assert not base.prete
        await attendre(lambda: base.prete)
    finally:
        await base.fermer()
    assert len(essais) == 3
    assert caplog.text.count("lecture seule") == 1


def ajouter_routes(api: FastAPI) -> None:
    """Ajoute les routes d'un module d'exemple.

    Args:
        api: API à compléter : « GET » et « POST /api/factures/{numero} », et
            « GET /api/moi ».
    """

    @api.get("/api/factures")
    async def lister(session: SessionDuClient) -> list[str]:  # pyright: ignore[reportUnusedFunction]
        """Liste les factures du client.

        Args:
            session: Session du client.

        Returns:
            Leurs numéros.
        """
        return list(await session.scalars(sa.select(Facture.numero)))

    @api.post("/api/factures/{numero}")
    async def ajouter(numero: str, session: SessionDuClient) -> str:  # pyright: ignore[reportUnusedFunction]
        """Ajoute une facture.

        Args:
            numero: Son numéro.
            session: Session du client.

        Returns:
            Le même numéro.
        """
        session.add(Facture(numero=numero, montant=Decimal(1)))
        return numero

    @api.get("/api/moi")
    async def moi(client: ClientCourant) -> UUID:  # pyright: ignore[reportUnusedFunction]
        """Rend le client de la demande.

        Args:
            client: Client de la demande.

        Returns:
            Le même identifiant.
        """
        return client


def test_une_route_sert_le_client_de_l_adresse(factures: Adresses) -> None:
    acme = creer_client(factures, "acme")
    creer_client(factures, "globex")
    api = socle(
        Reglages(
            hote="127.0.0.1",
            port=1,
            secret=SECRET,
            base=factures.application,
            domaine="exemple.ci",
            resolution="sous-domaine",
        )
    )
    ajouter_routes(api)

    def chez(nom: str) -> dict[str, str]:
        """Vise un client.

        Args:
            nom: Nom court du client.

        Returns:
            L'en-tête à envoyer.
        """
        return {"host": f"{nom}.exemple.ci"}

    # Une erreur interne doit rendre une réponse, comme chez le client.
    with TestClient(api, raise_server_exceptions=False) as client:
        assert client.get("/api/etat").json()["base"] == "prete"
        assert client.get("/api/moi", headers=chez("acme")).json() == str(acme)
        assert client.post("/api/factures/1", headers=chez("acme")).status_code == 200
        assert client.get("/api/factures", headers=chez("acme")).json() == ["1"]
        assert client.get("/api/factures", headers=chez("globex")).json() == []
        for inconnu in ("inconnu", "a.b"):
            assert client.get("/api/factures", headers=chez(inconnu)).status_code == 404
        # Le doublon n'est vu qu'à la validation : la réponse ne dit pas « c'est fait ».
        assert client.post("/api/factures/1", headers=chez("acme")).status_code == 500


def test_sans_base_les_donnees_repondent_503() -> None:
    api = socle(Reglages(hote="127.0.0.1", port=1, secret=SECRET, resolution="aucune"))
    ajouter_routes(api)

    with TestClient(api) as client:
        assert client.get("/api/etat").json()["base"] == "indisponible"
        reponse = client.get("/api/factures")

    assert reponse.status_code == 503
    assert reponse.headers["retry-after"] == str(connexion.ATTENTE)
    assert reponse.json()["title"] == "Service indisponible"
    assert "PostgreSQL" not in reponse.text


@pytest.mark.anyio
async def test_une_erreur_sql_ne_montre_pas_les_valeurs(base_a_jour: Adresses) -> None:
    fautive = sa.text("select 1 / 0, cast(:v as text)"), {"v": "valeur-secrete"}
    erreurs: list[pytest.ExceptionInfo[DBAPIError]] = []

    async with ouverte(base_a_jour.application) as base:
        client = await base.trouver_client("defaut")
        assert client
        with pytest.raises(DBAPIError) as erreur:
            async with base.session(client) as session:
                await session.execute(*fautive)
        erreurs.append(erreur)
    moteur = migrer.ouvrir(base_a_jour.proprietaire)
    async with moteur.connect() as connexion_du_proprietaire:
        with pytest.raises(DBAPIError) as erreur:
            await connexion_du_proprietaire.execute(*fautive)
        erreurs.append(erreur)
    await moteur.dispose()

    # Une erreur imprévue s'écrit au journal, avec sa requête : jamais les valeurs, où
    # il peut y avoir un nom, une adresse ou l'empreinte d'un mot de passe.
    for erreur in erreurs:
        assert "select 1 / 0" in str(erreur.value)
        assert "valeur-secrete" not in str(erreur.value)
