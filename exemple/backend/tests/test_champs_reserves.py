"""Champs réservés à un droit : la marge d'un devis, que Koffi ne voit pas et ne change pas."""

import json
from collections.abc import Awaitable, Callable, Iterator
from decimal import Decimal
from functools import partial
from typing import Annotated, Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from starlette.types import Message, Receive, Scope, Send

from app.base.audit import tenir_le_journal
from app.base.client import SessionDuClient
from app.base.connexion import Base, agir_pour
from app.base.evenements import Annonces, Evenement, Geste
from app.base.isolation import IsolationIncompleteError
from app.base.modeles import DuClient, Modele
from app.base.portees import Limites, dire_les_limites, sans_limite
from app.base.tables import creer_table_du_client, ne_plus_reserver, reserver
from app.comptes.acces import AccesNonDitError, droit, publique, verifier
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from app.forme import Forme, champs_reserves, ouvrir_les_champs
from app.module import Module
from app.principal import creer_api
from app.saisie import SaisieRefuseeError
from app.securite import Protection
from tests.donnees import Adresses, creer_role, jouer
from tests.scene import Scene, connecter

TABLE = "devis_de_test"
LIRE, MARGE = "devis.lire", "devis.marge"


class Devis(Modele, DuClient):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom.
        marge: Champ réservé.
    """

    __tablename__ = TABLE

    nom: Mapped[str]
    marge: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))


class DevisSaisi(Forme):
    """Ce qu'une personne remplit. La marge peut manquer : elle ne change alors pas."""

    nom: str
    marge: Decimal | None = None


class DevisLu(Forme):
    """Un devis, écrit comme « kora gen » l'écrit."""

    id: UUID
    nom: str
    marge: Annotated[Decimal | None, Field(json_schema_extra={"x-droit": MARGE})]


class ListeDeDevis(Forme):
    """Une forme qui en contient d'autres."""

    elements: list[DevisLu]


DROITS = (
    Droit(LIRE, "Voir les devis", membre=True),
    Droit(MARGE, "Voir et changer « Marge »", champ=f"{TABLE}.marge"),
)

routeur = APIRouter(prefix="/api/devis")


def rendre(ligne: Devis) -> DevisLu:
    """Met une ligne dans la forme de l'API, sans penser au champ réservé.

    Args:
        ligne: La ligne.

    Returns:
        Le devis.
    """
    return DevisLu(id=ligne.id, nom=ligne.nom, marge=ligne.marge)


async def lister(session: SessionDuClient) -> ListeDeDevis:
    """Liste les devis.

    Args:
        session: Session de la base.

    Returns:
        Les devis.
    """
    lignes = await session.scalars(sa.select(Devis).order_by(Devis.nom))
    return ListeDeDevis(elements=[rendre(ligne) for ligne in lignes])


async def ajouter(session: SessionDuClient, saisie: DevisSaisi) -> DevisLu:
    """Ajoute un devis.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        Le devis.
    """
    ligne = Devis(**saisie.model_dump())
    session.add(ligne)
    await session.flush()
    return rendre(ligne)


async def modifier(session: SessionDuClient, id: UUID, saisie: DevisSaisi) -> DevisLu:
    """Remplace les champs reçus d'un devis.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses champs.

    Returns:
        Le devis.
    """
    recus = saisie.model_dump(exclude_unset=True)
    ordre = sa.update(Devis).where(Devis.id == id).values(**recus).returning(Devis)
    return rendre((await session.scalars(ordre)).one())


routeur.add_api_route("", lister, dependencies=[droit(LIRE)])
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=[droit(LIRE)])
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=[droit(LIRE)])
routeur.add_api_route("/vitrine", lister, dependencies=[publique()])

MODULE = Module("Devis", DROITS, routeur)


def creer_la_table() -> None:
    """Crée la table de « Devis », dont la marge n'est pas encore réservée."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("marge", sa.Numeric(14, 2)),
    )
    tenir_le_journal(TABLE, nom="nom")


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui administre.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table, lambda: reserver(TABLE, "marge", droit=MARGE))
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=[MODULE], developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


@pytest.fixture
def koffi(scene: Scene, chef: TestClient) -> Iterator[TestClient]:
    """Connecte Koffi, un membre, qui ne voit pas la marge.

    Args:
        scene: L'application.
        chef: Prépare la table.

    Yields:
        Son navigateur.
    """
    assert chef
    scene.inscrire("koffi@exemple.ci", role=MEMBRE)
    with scene.ouvrir(modules=[MODULE], developpement=True) as visite:
        connecter(visite, "koffi@exemple.ci")
        yield visite


def lire(visite: TestClient) -> list[dict[str, Any]]:
    """Lit les devis.

    Args:
        visite: Le navigateur.

    Returns:
        Les devis, sans leur identifiant.
    """
    reponse = visite.get("/api/devis")
    assert reponse.status_code == 200, reponse.text
    return [{c: v for c, v in e.items() if c != "id"} for e in reponse.json()["elements"]]


def test_seul_qui_a_le_droit_voit_la_valeur(chef: TestClient, koffi: TestClient) -> None:
    """Aucune route n'a rien à faire : ni la liste, ni une route ouverte à tous ne la montre."""
    devis = {"nom": "Toit", "marge": "250.00"}
    ajoute = chef.post("/api/devis", json=devis)
    assert (ajoute.status_code, ajoute.json()["marge"]) == (200, "250.00")
    assert lire(chef) == [devis]
    assert lire(koffi) == [devis | {"marge": None}]
    # Awa ne vient pas de laisser son droit au visiteur suivant.
    assert chef.get("/api/devis/vitrine").json()["elements"][0]["marge"] is None


def test_enregistrer_sans_voir_n_efface_rien(chef: TestClient, koffi: TestClient) -> None:
    """La page de Koffi envoie un champ vide : la valeur reste, et celle qu'il donne est refusée."""
    id = chef.post("/api/devis", json={"nom": "Toit", "marge": "250.00"}).json()["id"]
    renomme = koffi.put(f"/api/devis/{id}", json={"nom": "Toiture", "marge": None})
    assert (renomme.status_code, renomme.json()["marge"]) == (200, None)
    assert lire(chef) == [{"nom": "Toiture", "marge": "250.00"}]

    for refus in (
        koffi.put(f"/api/devis/{id}", json={"nom": "Mur", "marge": "1.00"}),
        # La bonne valeur aussi : une réponse différente la ferait deviner, essai après essai.
        koffi.put(f"/api/devis/{id}", json={"nom": "Mur", "marge": "250.00"}),
        koffi.post("/api/devis", json={"nom": "Mur", "marge": "1.00"}),
    ):
        assert refus.status_code == 422, refus.text
        assert [e["champ"] for e in refus.json()["erreurs"]] == ["body.marge"]
    assert lire(chef) == [{"nom": "Toiture", "marge": "250.00"}]

    assert koffi.post("/api/devis", json={"nom": "Mur", "marge": None}).status_code == 200
    # Qui a le droit peut aussi vider le champ.
    assert chef.put(f"/api/devis/{id}", json={"nom": "Toiture", "marge": None}).status_code == 200
    assert lire(chef) == [{"nom": "Mur", "marge": None}, {"nom": "Toiture", "marge": None}]


def test_recevoir_le_droit_pendant_la_saisie_n_efface_rien(
    scene: Scene, chef: TestClient, koffi: TestClient
) -> None:
    """Sa page ne montrait pas la marge, et ne l'envoie pas : la vider effacerait celle d'Awa."""
    id = chef.post("/api/devis", json={"nom": "Toit", "marge": "250.00"}).json()["id"]
    assert lire(koffi) == [{"nom": "Toit", "marge": None}]
    comptable = scene.faire(lambda b: creer_role(b, scene.acme, "Comptable", LIRE, MARGE))
    scene.inscrire("mariam@exemple.ci", role=comptable)
    with scene.ouvrir(modules=[MODULE], developpement=True) as mariam:
        connecter(mariam, "mariam@exemple.ci")
        assert mariam.put(f"/api/devis/{id}", json={"nom": "Toiture"}).status_code == 200
    assert lire(chef) == [{"nom": "Toiture", "marge": "250.00"}]


def test_un_role_ouvre_le_champ(scene: Scene, chef: TestClient) -> None:
    """Un rôle créé par le client donne le droit, à lire comme à remplir."""
    chef.post("/api/devis", json={"nom": "Toit", "marge": "250.00"})
    comptable = scene.faire(lambda b: creer_role(b, scene.acme, "Comptable", LIRE, MARGE))
    scene.inscrire("mariam@exemple.ci", role=[MEMBRE, comptable])
    with scene.ouvrir(modules=[MODULE], developpement=True) as mariam:
        connecter(mariam, "mariam@exemple.ci")
        assert lire(mariam) == [{"nom": "Toit", "marge": "250.00"}]
        assert mariam.post("/api/devis", json={"nom": "Mur", "marge": "1.00"}).status_code == 200
        # Ce droit n'est pas une limite : la page n'a rien à en dire.
        assert mariam.get("/api/session").json()["compte"]["limites"] == []


def test_le_journal_dit_que_la_valeur_a_change_sans_la_donner(
    scene: Scene, chef: TestClient
) -> None:
    id = chef.post("/api/devis", json={"nom": "Toit", "marge": "250.00"}).json()["id"]
    chef.put(f"/api/devis/{id}", json={"nom": "Toiture", "marge": "300.00"})
    auditeur = scene.faire(lambda b: creer_role(b, scene.acme, "Auditeur", "journal.lire"))
    scene.inscrire("mariam@exemple.ci", role=auditeur)
    with scene.ouvrir(modules=[MODULE], developpement=True) as mariam:
        connecter(mariam, "mariam@exemple.ci")
        reponse = mariam.get("/api/journal", params={"source": TABLE})
    change, ajout = reponse.json()["elements"]
    assert (change["avant"], change["apres"]) == ({"nom": "Toit"}, {"nom": "Toiture"})
    assert (change["caches"], ajout["caches"]) == (["marge"], ["marge"])
    # Avec ses décimales : un identifiant tiré au hasard peut contenir « 250 ».
    assert "250.00" not in reponse.text
    assert "300.00" not in reponse.text
    change, _ = chef.get("/api/journal", params={"source": TABLE}).json()["elements"]
    assert (change["apres"]["marge"], change["caches"]) == ("300.00", [])


def test_l_application_remplit_le_champ_elle_meme(scene: Scene, chef: TestClient) -> None:
    """Elle calcule la marge pour Koffi, mais seulement dans « sans_limite »."""
    assert chef
    compte = scene.inscrire("koffi@exemple.ci", role=MEMBRE)

    async def calculer(base: Base, limites: Limites | None, *, libre: bool) -> None:
        """Ajoute un devis avec sa marge, au nom de Koffi.

        Args:
            base: La base ouverte.
            limites: Ses limites. None : personne ne les a dites.
            libre: Vrai pour le faire dans « sans_limite ».
        """
        async with base.session(scene.acme) as session:
            await agir_pour(session, compte.id)
            if limites is not None:
                await dire_les_limites(session, limites)
            if not libre:
                session.add(Devis(nom="Refusé", marge=Decimal(1)))
                return
            ouvrir_les_champs(frozenset())
            devis = DevisLu(id=UUID(int=1), nom="Toit", marge=Decimal(1))
            async with sans_limite(session):
                session.add(Devis(nom="Calculé", marge=Decimal(1)))
                # Une copie gardée par l'application perdrait la marge, et la réécrire l'effacerait.
                assert json.loads(devis.model_dump_json())["marge"] == "1"
            assert json.loads(devis.model_dump_json())["marge"] is None

    # Un oubli ferme : des limites non dites n'ouvrent rien.
    rien_de_dit: tuple[Limites | None, ...] = (None, {})
    for limites in rien_de_dit:
        with pytest.raises(SaisieRefuseeError) as refus:
            scene.faire(partial(calculer, limites=limites, libre=False))
        assert list(refus.value.refus) == ["marge"]
    scene.faire(lambda b: calculer(b, {}, libre=True))
    assert lire(chef) == [{"nom": "Calculé", "marge": "1.00"}]


def test_changer_autre_chose_ne_demande_pas_le_droit(scene: Scene, chef: TestClient) -> None:
    """Un ordre qui ne nomme pas la marge n'y touche pas, comme une mise à la corbeille."""
    chef.post("/api/devis", json={"nom": "Toit", "marge": "250.00"})
    compte = scene.inscrire("koffi@exemple.ci", role=MEMBRE)

    async def renommer(base: Base) -> None:
        """Change le nom seul, au nom de Koffi.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await agir_pour(session, compte.id)
            await dire_les_limites(session, {})
            await session.execute(sa.update(Devis).values(nom="Toiture"))

    scene.faire(renommer)
    assert lire(chef) == [{"nom": "Toiture", "marge": "250.00"}]


def test_hors_d_une_demande_rien_n_est_cache() -> None:
    """Une tâche de fond qui écrit un fichier y met tout ; le schéma de l'API reste le même."""
    devis = DevisLu(id=UUID(int=1), nom="Toit", marge=Decimal("250.00"))
    assert json.loads(devis.model_dump_json())["marge"] == "250.00"
    assert devis.model_dump(mode="json")["marge"] == "250.00"
    assert champs_reserves(DevisLu) == (("marge", MARGE),)
    schema = DevisLu.model_json_schema(mode="serialization")
    assert schema["required"] == ["id", "nom", "marge"]
    assert schema["properties"]["marge"]["x-droit"] == MARGE


@pytest.mark.anyio
async def test_un_canal_ne_montre_rien_de_reserve(scene: Scene) -> None:
    """Un canal WebSocket commence sans aucun droit, comme une demande."""
    ecrits: list[object] = []

    async def canal(_scope: Scope, _receive: Receive, _send: Send) -> None:
        """Écrit un devis.

        Args:
            _scope: Description du canal.
            _receive: Lit la suite.
            _send: Envoie la réponse.
        """
        devis = DevisLu(id=UUID(int=1), nom="Toit", marge=Decimal(1))
        ecrits.append(devis.model_dump(mode="json")["marge"])

    async def rien() -> Message:
        """Ne reçoit rien.

        Returns:
            Un message vide.
        """
        return {}

    async def taire(_message: Message) -> None:
        """N'envoie rien.

        Args:
            _message: Le message.
        """

    await Protection(canal, scene.reglages, {})({"type": "websocket"}, rien, taire)
    assert ecrits == [None]


def test_le_refus_fait_a_un_abonne_nomme_son_module(scene: Scene, chef: TestClient) -> None:
    """Koffi ajoute une fiche, un abonné remplit une marge : la page de Koffi n'a pas ce champ."""
    assert chef
    fiches = Annonces[DevisSaisi]("Fiches")

    async def chiffrer(session: AsyncSession, _evenement: Evenement[DevisSaisi]) -> None:
        """Ajoute un devis avec sa marge, sans « sans_limite ».

        Args:
            session: Session de la base.
            _evenement: Ce qui est arrivé.
        """
        session.add(Devis(nom="Refusé", marge=Decimal(1)))

    async def ajouter_une_fiche(session: SessionDuClient) -> None:
        """Annonce une fiche.

        Args:
            session: Session de la base.
        """
        await fiches.annoncer(session, Evenement(Geste.AJOUTE, DevisSaisi(nom="Fiche")))

    page = APIRouter(prefix="/api/fiches")
    page.add_api_route("", ajouter_une_fiche, methods=["POST"], dependencies=[droit(LIRE)])
    scene.inscrire("koffi@exemple.ci", role=MEMBRE)
    modules = [MODULE, Module("Fiches", (), page)]
    suite = Module("Chiffrage", (), APIRouter(), (fiches.abonner(chiffrer),))
    with scene.ouvrir(modules=modules, developpement=True, abonnes=[suite]) as visite:
        connecter(visite, "koffi@exemple.ci")
        refus = visite.post("/api/fiches")
    assert refus.status_code == 409, refus.text
    assert "« Chiffrage » suit ce changement" in refus.json()["detail"]


class DevisMontre(Forme):
    """Une réponse dont la marge a perdu son « x-droit »."""

    marge: Decimal | None


class DevisMalReserve(Forme):
    """Une saisie qui le porte à la place de la réponse."""

    marge: Annotated[Decimal | None, Field(json_schema_extra={"x-droit": "devis.oublie"})]


class Totaux(Forme):
    """Un total qui le porte aussi. Il ne suffit pas à cacher la marge de chaque devis."""

    total: Annotated[Decimal | None, Field(json_schema_extra={"x-droit": "devis.oublie"})]
    devis: dict[str, list[DevisMontre]] | None


async def recevoir(saisie: DevisMalReserve) -> DevisMontre:
    """Rend la marge reçue.

    Args:
        saisie: La saisie.

    Returns:
        Un devis.
    """
    return DevisMontre(marge=saisie.marge)


async def totaliser() -> Totaux:
    """Rend un total.

    Returns:
        Le total.
    """
    return Totaux(total=None, devis=None)


@pytest.mark.parametrize(
    ("route", "motif"), [(recevoir, "« marge »"), (totaliser, "« marge » de « DevisMontre »")]
)
def test_un_droit_pose_au_mauvais_endroit_empeche_de_demarrer(
    scene: Scene, route: Callable[..., Awaitable[Forme]], motif: str
) -> None:
    oublie = Droit("devis.oublie", "Voir et changer « Marge »", champ=f"{TABLE}.marge")
    page = APIRouter(prefix="/api/oublis")
    page.add_api_route("", route, methods=["POST"], dependencies=[droit(LIRE)])
    api = creer_api(scene.reglages, modules=[Module("Oublis", (oublie, DROITS[0]), page)])
    with pytest.raises(AccesNonDitError, match=motif):
        verifier(api)


def test_un_champ_que_le_contrat_montre_empeche_de_demarrer(scene: Scene) -> None:
    oublie = Droit("devis.cout", "Voir et changer « Coût »", champ=f"{TABLE}.cout")
    api = creer_api(scene.reglages, modules=[Module("Devis", (oublie,), APIRouter())])
    with pytest.raises(AccesNonDitError) as sans_contrat:
        verifier(api)
    assert f"« x-droit: devis.cout » à ce champ dans contrats/{TABLE}.yaml" in str(
        sans_contrat.value
    )


@pytest.mark.anyio
async def test_un_champ_que_la_base_laisse_remplir_empeche_de_demarrer(
    base_a_jour: Adresses,
) -> None:
    async def demarrer() -> bool:
        """Ouvre la base avec les droits du module.

        Returns:
            Vrai si elle sert.
        """
        base = Base(base_a_jour.application)
        base.reserves = {MARGE: f"{TABLE}.marge"}
        try:
            await base.ouvrir()
            return base.prete
        finally:
            await base.fermer()

    jouer(base_a_jour, creer_la_table)
    with pytest.raises(IsolationIncompleteError, match=r"- devis\.marge\n"):
        await demarrer()
    jouer(base_a_jour, lambda: reserver(TABLE, "marge", droit=MARGE))
    assert await demarrer()
    jouer(base_a_jour, lambda: ne_plus_reserver(TABLE, "marge"))
    with pytest.raises(IsolationIncompleteError, match="reserver"):
        await demarrer()
