"""Une table reliée à elle-même ne tourne jamais en rond, tenue par un vrai PostgreSQL."""

import asyncio
import io
import time
from collections.abc import Collection, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any, cast
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, Query
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]

from app.base import corbeille, liens
from app.base.arbre import lire_l_arbre
from app.base.boucles import (
    EN_ROND,
    SOI_MEME,
    interdire_les_boucles,
    nom_de_la_boucle,
    permettre_les_boucles,
    refuser_une_boucle,
)
from app.base.client import SessionDuClient
from app.base.connexion import Base, TravailArreteError, agir_pour
from app.base.corbeille import ouvrir_la_corbeille
from app.base.listes import PAR_PAGE, Nombre, Page
from app.base.modeles import Jetable, Modele
from app.base.portees import dire_les_limites
from app.base.recherche import sans_accent as cle_de_la_base
from app.base.renommage import renommer_une_colonne
from app.base.tables import (
    MIGRATION,
    REGLAGE,
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    relier,
    suivre_les_changements,
)
from app.base.unicite import DejaPrisError
from app.comptes.acces import droit
from app.contrats.commun import Arbre, ImportFait
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from app.saisie import SaisieRefuseeError
from app.tableur.cases import sans_accent
from app.tableur.classeur import Classeur, Colonne
from app.tableur.entree import EntreeExcel
from app.tableur.importation import Import
from tests.donnees import jouer
from tests.scene import Scene, connecter

TABLE = "agents_de_test"
LIRE = "agents.lire"
MODIFIER = "agents.modifier"
ADRESSE = "/api/agents-de-test"


class Agent(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom.
        chef: De qui il dépend, ou rien s'il est tout en haut.
    """

    __tablename__ = TABLE

    nom: Mapped[str]
    chef: Mapped[UUID | None]


class AgentSaisi(Forme):
    """Ce qu'une personne remplit."""

    nom: str
    chef: UUID | None = None


class AgentLu(AgentSaisi):
    """Un agent."""

    id: UUID
    version: int


async def nommer(session: AsyncSession, ids: Collection[UUID]) -> Mapping[UUID, str]:
    """Donne le nom de plusieurs agents.

    Args:
        session: Session de la base.
        ids: Leurs identifiants.

    Returns:
        Leurs noms.
    """
    return await liens.nommer(session, Agent, Agent.nom, ids, "(supprimé)")


def rendre(ligne: Agent) -> AgentLu:
    """Met une ligne dans la forme de l'API.

    Args:
        ligne: La ligne.

    Returns:
        L'agent.
    """
    return AgentLu(id=ligne.id, version=ligne.version, nom=ligne.nom, chef=ligne.chef)


async def ajouter(session: SessionDuClient, saisie: AgentSaisi) -> AgentLu:
    """Ajoute un agent.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        L'agent.
    """
    ligne = Agent(**saisie.model_dump())
    session.add(ligne)
    await session.flush()
    return rendre(ligne)


async def modifier(
    session: SessionDuClient, id: UUID, saisie: AgentSaisi, *, distrait: bool = False
) -> AgentLu:
    """Remplace les champs d'un agent.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses champs.
        distrait: Oublie le contrôle, pour ne laisser que celui de la base.

    Returns:
        L'agent.
    """
    if not distrait:
        await refuser_une_boucle(session, Agent.chef, id, saisie.chef, nommer)
    ordre = sa.update(Agent).where(Agent.id == id).values(**saisie.model_dump())
    return rendre((await session.scalars(ordre.returning(Agent))).one())


async def jeter(session: SessionDuClient, id: UUID, version: Annotated[int, Query()]) -> None:
    """Met un agent dans la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.
        version: Version que la personne a lue.
    """
    assert await corbeille.jeter(session, Agent, id, version)


async def remettre(session: SessionDuClient, id: UUID) -> AgentLu:
    """Sort un agent de la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        L'agent.
    """
    ligne = await corbeille.remettre(session, Agent, id)
    assert ligne
    return rendre(ligne)


async def ouvrir_l_arbre(
    session: SessionDuClient,
    sous: UUID | None = None,
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> Arbre:
    """Donne un étage de l'arbre des agents.

    Args:
        session: Session de la base.
        sous: L'agent que l'on ouvre.
        page: Numéro de la page.
        nombre: Nombre d'agents d'une page.

    Returns:
        L'étage.
    """
    return await lire_l_arbre(session, Agent.nom, Agent.chef, sous, nombre, page)


async def designer(session: AsyncSession, noms: Collection[str]) -> Mapping[str, list[UUID]]:
    """Trouve les agents qui portent chaque nom.

    Args:
        session: Session de la base.
        noms: Les noms écrits.

    Returns:
        Leurs identifiants, par nom.
    """
    return await liens.designer(session, Agent, Agent.nom, noms)


async def rien(*_: object) -> Any:  # noqa: ANN401
    """Tient la place d'une fonction que ces essais n'appellent pas.

    Args:
        *_: Ce qu'elle recevrait.
    """
    await asyncio.sleep(0)


IMPORT = Import(
    Classeur("Agents", AgentLu, (Colonne("Nom", "nom"), Colonne("Chef", "chef"))),
    AgentSaisi,
    lambda saisie: saisie,
    liens={"chef": liens.Lien(rien, nommer, LIRE, designer, soi=True)},
    designer=designer,
)


async def importer(session: SessionDuClient, entree: EntreeExcel) -> ImportFait:
    """Ajoute tout un fichier, ou rien.

    Args:
        session: Session de la base.
        entree: Le fichier.

    Returns:
        Le nombre d'agents ajoutés.
    """

    async def ajouter_sauf_un(saisie: AgentSaisi) -> AgentLu:
        """Ajoute un agent, sauf celui que le métier refuse au dernier moment.

        Args:
            saisie: Ses champs.

        Returns:
            L'agent.

        Raises:
            SaisieRefuseeError: Il s'appelle « Refusé ».
        """
        if saisie.nom == "Refusé":
            raise SaisieRefuseeError({"nom": "Ce nom est refusé."})
        return await ajouter(session, saisie)

    return await entree.ajouter(IMPORT, ajouter_sauf_un)


DROITS = (Droit(LIRE, "Voir les agents", membre=True),)
routeur = APIRouter(prefix=ADRESSE)
_ACCES = [droit(LIRE)]
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=_ACCES, status_code=201)
routeur.add_api_route("/arbre", ouvrir_l_arbre, methods=["GET"], dependencies=_ACCES)
routeur.add_api_route("/import", importer, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=_ACCES)
routeur.add_api_route("/{id}", jeter, methods=["DELETE"], dependencies=_ACCES, status_code=204)
routeur.add_api_route("/corbeille/{id}", remettre, methods=["POST"], dependencies=_ACCES)

MODULES = (Module("Agents", DROITS, routeur),)


def creer_la_table() -> None:
    """Crée la table des agents, reliée à elle-même, sans encore de règle."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("chef", sa.Uuid),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    relier(TABLE, "chef", TABLE)


def creer_la_regle() -> None:
    """Interdit qu'un agent dépende de lui-même."""
    interdire_les_boucles(TABLE, "chef")


@pytest.fixture
def awa(scene: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui tient le personnel.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table, creer_la_regle)
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=MODULES, developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


def embaucher(visite: TestClient, nom: str, chef: str | None = None) -> str:
    """Ajoute un agent.

    Args:
        visite: Navigateur de qui l'ajoute.
        nom: Son nom.
        chef: L'identifiant de son chef.

    Returns:
        Son identifiant.
    """
    reponse = visite.post(ADRESSE, json={"nom": nom, "chef": chef})
    assert reponse.status_code == 201, reponse.text
    return reponse.json()["id"]


def confier(
    visite: TestClient, nom: str, id: str, chef: str | None, *, distrait: bool = False
) -> tuple[int, str]:
    """Change le chef d'un agent.

    Args:
        visite: Navigateur de qui le change.
        nom: Le nom de l'agent.
        id: Son identifiant.
        chef: Celui de son nouveau chef.
        distrait: Laisse la base refuser seule.

    Returns:
        Le code de la réponse, et la phrase sous le champ s'il y en a une.
    """
    reponse = visite.put(
        f"{ADRESSE}/{id}", json={"nom": nom, "chef": chef}, params={"distrait": distrait}
    )
    erreurs = reponse.json().get("erreurs") or [{"champ": "body.chef", "message": ""}]
    assert [erreur["champ"] for erreur in erreurs] == ["body.chef"]
    return reponse.status_code, erreurs[0]["message"]


@pytest.mark.parametrize("distrait", [False, True])
def test_personne_n_est_son_propre_chef(awa: TestClient, *, distrait: bool) -> None:
    """L'application nomme les deux personnes de la saisie. La base refuse aussi, sans nommer."""
    koffi = embaucher(awa, "Koffi")
    binta = embaucher(awa, "Binta", koffi)
    ama = embaucher(awa, "Ama", binta)

    refus = (409, EN_ROND) if distrait else (422, SOI_MEME)
    assert confier(awa, "Koffi", koffi, koffi, distrait=distrait) == refus
    # Binta est entre les deux, et la phrase ne la nomme pas.
    phrase = "« Ama » dépend déjà de « Koffi ». Choisissez-en un autre."
    refus = (409, EN_ROND) if distrait else (422, phrase)
    assert confier(awa, "Koffi", koffi, ama, distrait=distrait) == refus

    # Rien n'a changé. Le reste de la hiérarchie se déplace librement.
    assert confier(awa, "Ama", ama, koffi, distrait=distrait) == (200, "")
    assert confier(awa, "Binta", binta, ama, distrait=distrait) == (200, "")
    assert confier(awa, "Binta", binta, None, distrait=distrait) == (200, "")
    assert confier(awa, "Koffi", koffi, binta, distrait=distrait) == (200, "")


def test_remettre_un_agent_controle_de_nouveau(awa: TestClient) -> None:
    """Un agent de la corbeille ne compte plus. Son retour ne doit pas fermer la boucle."""
    koffi = embaucher(awa, "Koffi")
    ama = embaucher(awa, "Ama", koffi)
    seul = embaucher(awa, "Yao", koffi)
    for id in (ama, seul):
        assert awa.delete(f"{ADRESSE}/{id}", params={"version": 1}).status_code == 204
    binta = embaucher(awa, "Binta")
    assert awa.post(f"{ADRESSE}/corbeille/{ama}").status_code == 200
    assert confier(awa, "Binta", binta, ama) == (200, "")
    version = awa.put(f"{ADRESSE}/{ama}", json={"nom": "Ama", "chef": koffi}).json()["version"]
    assert awa.delete(f"{ADRESSE}/{ama}", params={"version": version}).status_code == 204
    # Ama partie, Koffi peut dépendre de Binta, qui dépendait d'elle.
    assert confier(awa, "Koffi", koffi, binta, distrait=True) == (200, "")
    refus = awa.post(f"{ADRESSE}/corbeille/{ama}")
    assert (refus.status_code, refus.json()["detail"]) == (409, EN_ROND)
    assert awa.post(f"{ADRESSE}/corbeille/{seul}").status_code == 200


def test_deux_changements_a_la_meme_seconde(awa: TestClient) -> None:
    """Chacun est permis seul. Ensemble, ils tourneraient en rond : un seul passe."""
    for tour in range(5):
        koffi, ama = (embaucher(awa, f"{nom} {tour}") for nom in ("Koffi", "Ama"))
        with ThreadPoolExecutor() as ensemble:
            envois = [
                ensemble.submit(confier, awa, "Koffi", koffi, ama),
                ensemble.submit(confier, awa, "Ama", ama, koffi),
            ]
        codes = sorted(envoi.result()[0] for envoi in envois)
        assert codes in ([200, 409], [200, 422])


def test_deux_travaux_qui_s_attendent_ne_laissent_rien(scene: Scene) -> None:
    """Deux imports croisés : l'un est arrêté tout de suite, et rien de lui ne reste."""
    jouer(scene.adresses, creer_la_table, creer_la_regle)

    async def croiser(base: Base) -> tuple[list[object], list[str]]:
        """Change deux agents dans deux travaux, dans l'ordre inverse.

        Args:
            base: La base ouverte.

        Returns:
            Comment chacun finit, et les noms enregistrés.
        """
        prets = asyncio.Barrier(2)
        async with base.session(scene.acme) as session:
            agents = [Agent(nom=nom) for nom in ("Koffi", "Ama")]
            session.add_all(agents)
            await session.flush()
            koffi, ama = (agent.id for agent in agents)

        async def travailler(marque: str, premier: UUID, second: UUID) -> None:
            """Ajoute un agent, change le premier, attend l'autre travail, puis relie le second.

            Args:
                marque: Le nom de l'agent ajouté.
                premier: Le premier agent changé.
                second: Celui qui dépendra du premier.
            """
            async with base.session(scene.acme) as session:
                session.add(Agent(nom=marque, chef=premier))
                await session.flush()
                nom = sa.update(Agent).where(Agent.id == premier).values(nom=marque)
                await session.execute(nom)
                await prets.wait()
                await session.execute(
                    sa.update(Agent).where(Agent.id == second).values(chef=premier)
                )

        finis = await asyncio.gather(
            travailler("Un", koffi, ama), travailler("Deux", ama, koffi), return_exceptions=True
        )
        async with base.session(scene.acme) as session:
            noms = list(await session.scalars(sa.select(Agent.nom).order_by(Agent.nom)))
        return list(finis), noms

    finis, noms = scene.faire(croiser)
    arret = next(fini for fini in finis if fini is not None)
    assert isinstance(arret, TravailArreteError)
    assert arret.occupe
    reste, garde = (("Ama", "Un"), ("Koffi", "Deux"))[finis.index(None)]
    assert noms == sorted([reste, garde, garde])


def test_un_fichier_range_toute_une_equipe_ou_rien(scene: Scene, awa: TestClient) -> None:
    """Chaque agent trouve son chef, écrit plus bas ou déjà là. Un seul refus, et rien n'entre."""
    embaucher(awa, "Patron")

    def envoyer(*lignes: tuple[str, str]) -> tuple[int, Any]:
        """Importe un fichier.

        Args:
            *lignes: Le nom de chacun, et celui de son chef.

        Returns:
            Le code de la réponse, et ce qu'elle dit.
        """
        sortie = io.BytesIO()
        with cast("Any", Workbook(sortie, {"in_memory": True})) as classeur:
            feuille = classeur.add_worksheet("Agents")
            for rang, ligne in enumerate([("Nom", "Chef"), *lignes]):
                feuille.write_row(rang, 0, ligne)
        genre = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        entetes = {"Content-Type": genre, "Idempotency-Key": str(uuid7())}
        reponse = awa.post(f"{ADRESSE}/import", content=sortie.getvalue(), headers=entetes)
        return reponse.status_code, reponse.json()

    async def lire(base: Base) -> dict[str, str | None]:
        """Lit la hiérarchie.

        Args:
            base: La base ouverte.

        Returns:
            Pour chaque agent, le nom de son chef.
        """
        async with base.session(scene.acme) as session:
            agents = list(await session.scalars(sa.select(Agent)))
        noms = {agent.id: agent.nom for agent in agents}
        return {agent.nom: noms[agent.chef] if agent.chef else None for agent in agents}

    code, dit = envoyer(("Yao", "Binta"), ("Refusé", "Yao"), ("Binta", "Koffi"), ("Koffi", ""))
    assert code == 422
    assert "Ce nom est refusé." in dit["detail"]
    assert scene.faire(lire) == {"Patron": None}

    equipe = {"Yao": "Binta", "Binta": "Koffi", "Koffi": "Patron"}
    assert envoyer(*equipe.items()) == (200, {"ajoutes": 3})
    assert scene.faire(lire) == {"Patron": None} | equipe


def test_deux_clients_ne_se_genent_pas(scene: Scene, awa: TestClient) -> None:
    """Deux hiérarchies, une par client. Aucune ne peut entrer dans l'autre."""
    scene.inscrire("ama@exemple.ci", role=ADMINISTRATEUR, client=scene.globex)
    koffi = embaucher(awa, "Koffi")
    with scene.ouvrir("globex", modules=MODULES, developpement=True) as ama:
        connecter(ama, "ama@exemple.ci")
        yao = embaucher(ama, "Yao")
        assert confier(ama, "Yao", yao, embaucher(ama, "Binta")) == (200, "")
        # La clé étrangère contient le client.
        assert ama.post(ADRESSE, json={"nom": "Intrus", "chef": koffi}).status_code >= 400
    assert confier(awa, "Koffi", koffi, embaucher(awa, "Binta")) == (200, "")


def test_une_personne_limitee_se_heurte_a_ce_qu_elle_ne_voit_pas(scene: Scene) -> None:
    """La base regarde tout, ne nomme personne, et rend à chacun ses limites d'avant."""

    def limiter_la_table() -> None:
        """Fait suivre à la table la portée de ses droits, comme la migration d'un module."""
        limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=MODIFIER)

    jouer(scene.adresses, creer_la_table, creer_la_regle, limiter_la_table)
    awa, koffi = (scene.inscrire(f"{nom}@exemple.ci") for nom in ("awa", "koffi"))
    limites = sa.select(sa.func.current_setting("kora.limites", True))

    async def essayer(base: Base) -> tuple[str, dict[str, str]]:
        """Cache un agent entre deux de ceux d'Awa, puis lui fait fermer la boucle.

        Args:
            base: La base ouverte.

        Returns:
            La phrase de la base, et celles de l'application.
        """

        async def voir(session: AsyncSession) -> list[str]:
            """Lit les agents, avec une requête qui ne pense pas aux portées.

            Args:
                session: Session de la base.

            Returns:
                Leurs noms.
            """
            return list(await session.scalars(sa.select(Agent.nom).order_by(Agent.nom)))

        async def fermer(session: AsyncSession) -> None:
            """Ferme la boucle, sans perdre le reste du travail.

            Args:
                session: Session d'Awa.
            """
            async with session.begin_nested():
                await session.execute(sa.update(Agent).where(Agent.id == haut).values(chef=bas))

        async def fermer_seul() -> None:
            """Ferme la boucle, dans un travail à part."""
            async with base.session(scene.acme) as session:
                await agir_pour(session, awa.id)
                await dire_les_limites(session, {LIRE: "siennes", MODIFIER: "siennes"})
                await session.execute(sa.update(Agent).where(Agent.id == haut).values(chef=bas))

        haut, cache, bas = uuid7(), uuid7(), uuid7()
        for qui, id, nom, chef in (
            (awa, haut, "Haut", None),
            (koffi, cache, "Secret de Koffi", haut),
            (awa, bas, "Bas", cache),
        ):
            async with base.session(scene.acme) as session:
                await agir_pour(session, qui.id)
                await dire_les_limites(session, {LIRE: "siennes"})
                session.add(Agent(id=id, nom=nom, chef=chef))
        async with base.session(scene.acme) as session:
            await agir_pour(session, awa.id)
            await dire_les_limites(session, {LIRE: "siennes", MODIFIER: "siennes"})
            avant = await session.scalar(limites)
            # Un contrôle qui passe ne laisse rien voir de plus.
            session.add(Agent(nom="Nouveau", chef=bas))
            await session.flush()
            assert await session.scalar(limites) == avant
            assert await voir(session) == ["Bas", "Haut", "Nouveau"]
            # Un refus rattrapé par un point de reprise non plus.
            with pytest.raises(DBAPIError, match="dépendrait de lui-même") as brut:
                await fermer(session)
            assert await session.scalar(limites) == avant
            assert await voir(session) == ["Bas", "Haut", "Nouveau"]
            for secret in ("Koffi", str(koffi.id), str(cache)):
                assert secret not in str(brut.value)
            with pytest.raises(SaisieRefuseeError) as dit:
                await refuser_une_boucle(session, Agent.chef, haut, bas, nommer)
            assert await session.scalar(limites) == avant
            # Le journal, lui, ne nomme personne.
            assert dit.value.au_journal == {"chef": EN_ROND}
            # Celui que la personne désigne peut lui être caché : il reste sans nom.
            with pytest.raises(SaisieRefuseeError) as sans_nom:
                await refuser_une_boucle(session, Agent.chef, haut, cache, nommer)
            assert sans_nom.value.refus["chef"].startswith(f"« {liens.NON_VISIBLE} » dépend")
        with pytest.raises(DejaPrisError) as refus:
            await fermer_seul()
        return str(refus.value), dit.value.refus

    phrase = "« Bas » dépend déjà de « Haut ». Choisissez-en un autre."
    assert scene.faire(essayer) == (EN_ROND, {"chef": phrase})


def poser_des_agents(scene: Scene, *agents: tuple[UUID, UUID | None]) -> None:
    """Ajoute des agents comme le propriétaire de la table.

    Args:
        scene: L'application.
        *agents: Pour chacun, son identifiant et celui de son chef.
    """
    # Ce que fait « app/migrations/env.py » le temps d'une migration.
    op.execute(f"alter table {TABLE} no force row level security")
    lignes = ", ".join(
        f"('{scene.acme}', '{id}', 'Agent', {f"'{chef}'" if chef else 'null'})"
        for id, chef in agents
    )
    op.execute(f"insert into {TABLE} (tenant_id, id, nom, chef) values {lignes}")  # noqa: S608


def test_la_regle_se_pose_et_se_retire(scene: Scene) -> None:
    """Posée sur des éléments déjà là, elle compte ceux qui tournent en rond, et s'arrête."""
    haut, bas, un, deux, sous = (uuid7() for _ in range(5))

    def remplir() -> None:
        """Ajoute une hiérarchie saine, et deux agents qui dépendent l'un de l'autre."""
        poser_des_agents(scene, (haut, None), (bas, haut), (un, deux), (deux, un), (sous, un))

    jouer(scene.adresses, creer_la_table, remplir)
    with pytest.raises(RuntimeError, match="À regarder : 3"):
        jouer(scene.adresses, creer_la_regle)

    def corriger() -> None:
        """Met l'un des deux dans la corbeille, puis pose, retire et repose la règle."""
        op.execute(f"update {TABLE} set supprime_le = now() where id = '{un}'")  # noqa: S608
        creer_la_regle()
        permettre_les_boucles(TABLE, "chef")
        creer_la_regle()

    jouer(scene.adresses, corriger)


def test_plusieurs_lignes_d_un_seul_ordre(scene: Scene) -> None:
    """Une boucle écrite d'un coup est vue aussi."""
    un, deux, trois = (uuid7() for _ in range(3))
    jouer(scene.adresses, creer_la_table, creer_la_regle)
    jouer(scene.adresses, lambda: poser_des_agents(scene, (un, deux), (deux, None)))
    with pytest.raises(DBAPIError, match="dépendrait de lui-même"):
        jouer(scene.adresses, lambda: poser_des_agents(scene, (trois, trois)))


def test_un_travail_qui_ne_verrait_pas_les_autres_est_refuse(scene: Scene) -> None:
    """En « repeatable read », ce qu'un autre valide entre-temps reste caché : le tour passerait."""
    un, deux = uuid7(), uuid7()
    jouer(scene.adresses, creer_la_table, creer_la_regle)
    jouer(scene.adresses, lambda: poser_des_agents(scene, (un, None), (deux, None)))

    def figer() -> None:
        """Change un lien dans une transaction qui ne verrait pas les autres."""
        op.execute("set transaction isolation level repeatable read")
        op.execute(f"select set_config('{REGLAGE}', '{scene.acme}', true)")
        op.execute(f"update {TABLE} set chef = '{deux}' where id = '{un}'")  # noqa: S608

    with pytest.raises(DBAPIError, match="read committed"):
        jouer(scene.adresses, figer)


def test_une_longue_chaine_se_monte_vite(scene: Scene) -> None:
    """Trois mille étages tout neufs, dont la base n'a encore aucune statistique."""
    ids = [uuid7() for _ in range(3000)]
    chaine = list(zip(ids, [None, *ids], strict=False))

    def remplir() -> None:
        """Pose la chaîne, puis remet la règle des clients au propriétaire."""
        poser_des_agents(scene, *chaine)
        op.execute(f"alter table {TABLE} force row level security")

    jouer(scene.adresses, creer_la_table, remplir, creer_la_regle)

    async def fermer(base: Base) -> float:
        """Fait dépendre le premier du dernier.

        Args:
            base: La base ouverte.

        Returns:
            Le temps des deux refus, en secondes.
        """
        async with base.session(scene.acme) as session:
            depart = time.perf_counter()
            with pytest.raises(SaisieRefuseeError):
                await refuser_une_boucle(session, Agent.chef, ids[0], ids[-1], nommer)
            changement = sa.update(Agent).where(Agent.id == ids[0]).values(chef=ids[-1])
            with pytest.raises(DBAPIError, match="dépendrait de lui-même"):
                async with session.begin_nested():
                    await session.execute(changement)
            return time.perf_counter() - depart

    # Quelques dixièmes de seconde. En relisant toute la table à chaque étage, une dizaine.
    assert scene.faire(fermer) < 3


def test_un_tour_dans_la_corbeille_s_efface(scene: Scene, awa: TestClient) -> None:
    """Deux agents supprimés ne se gardent pas l'un l'autre pour toujours."""
    haut = embaucher(awa, "Haut")
    milieu = embaucher(awa, "Milieu", haut)
    bas = embaucher(awa, "Bas", milieu)
    # Désigné par quelqu'un qui n'est pas supprimé : lui, et celui du dessus, se gardent.
    sommet = embaucher(awa, "Sommet")
    garde = embaucher(awa, "Gardé", sommet)
    embaucher(awa, "Présent", garde)
    seul = embaucher(awa, "Seul")

    def jeter_puis_vieillir(*ids: str, fermer: bool = False) -> None:
        """Met des agents dans la corbeille depuis longtemps.

        Args:
            *ids: Leurs identifiants.
            fermer: Vrai pour refermer le tour, permis dès que « Milieu » est supprimé.
        """

        def ecrire() -> None:
            """Change la table au nom du propriétaire."""
            op.execute(f"select set_config('{MIGRATION}', 'oui', true)")
            op.execute(f"alter table {TABLE} no force row level security")
            for id in ids:
                op.execute(
                    f"update {TABLE} set supprime_le = now() - interval '31 days'"  # noqa: S608
                    f" where id = '{id}'"
                )
                if fermer:
                    op.execute(f"update {TABLE} set chef = '{bas}' where id = '{haut}'")  # noqa: S608
            op.execute(f"alter table {TABLE} force row level security")

        jouer(scene.adresses, ecrire)

    def compter() -> list[str]:
        """Lit les agents qui restent, corbeille comprise.

        Returns:
            Leurs noms.
        """

        async def lire(base: Base) -> list[str]:
            """Lit la table.

            Args:
                base: La base ouverte.

            Returns:
                Les noms, par ordre alphabétique.
            """
            async with base.session(scene.acme) as session, ouvrir_la_corbeille(session):
                return list(await session.scalars(sa.select(Agent.nom).order_by(Agent.nom)))

        return scene.faire(lire)

    jeter_puis_vieillir(milieu, fermer=True)
    jeter_puis_vieillir(haut, bas, garde, sommet)
    assert awa.delete(f"{ADRESSE}/{seul}", params={"version": 1}).status_code == 204
    assert compter() == ["Gardé", "Présent", "Seul", "Sommet"]


def test_les_noms_d_un_fichier_se_comparent_comme_dans_la_base(scene: Scene) -> None:
    noms = [
        "Élise",
        "Œuvre",
        "L’Été",
        "Straße",
        "Chef *",
        "Deux  espaces",
        "Ɔdɔ",
        "A\u2010B \u2013 C",
    ]

    async def lire(base: Base) -> list[str]:
        """Demande à la base la clé de chaque nom.

        Args:
            base: La base ouverte.

        Returns:
            Les clés.
        """
        async with base.session(scene.acme) as session:
            return [
                str(await session.scalar(sa.select(cle_de_la_base(sa.literal(nom)))))
                for nom in noms
            ]

    assert [sans_accent(nom) for nom in noms] == scene.faire(lire)


def test_personne_ne_peut_appeler_la_regle(scene: Scene) -> None:
    jouer(scene.adresses, creer_la_table, creer_la_regle)

    def controler_les_droits() -> None:
        """Lit les droits de la fonction."""
        lue = op.get_bind().execute(
            sa.text(
                "select prosecdef, proconfig, (select count(*) from aclexplode(proacl)"
                " where grantee <> proowner) as autres from pg_proc"
                " where oid = to_regproc('public.kora_boucle')"
            )
        )
        definie, reglee, autres = lue.one()
        assert (definie, reglee, autres) == (False, ["search_path=pg_catalog, pg_temp"], 0)

    jouer(scene.adresses, controler_les_droits)


def test_une_colonne_renommee_garde_sa_regle(scene: Scene) -> None:
    def renommer() -> None:
        """Renomme le lien, et lit le nom de la règle."""
        renommer_une_colonne(TABLE, "chef", "responsable")
        noms = op.get_bind().scalars(
            sa.text(
                "select tgname::text from pg_trigger where tgrelid = to_regclass(:table)"
                " and tgfoid = to_regproc('public.kora_boucle')"
            ),
            {"table": TABLE},
        )
        assert list(noms) == [nom_de_la_boucle(TABLE, "responsable")]

    def deranger() -> None:
        """Essaie la règle sous le nouveau nom."""
        op.execute(f"alter table {TABLE} no force row level security")
        id = uuid7()
        op.execute(
            f"insert into {TABLE} (tenant_id, id, nom, responsable) "  # noqa: S608
            f"values ('{scene.acme}', '{id}', 'Agent', '{id}')"
        )

    jouer(scene.adresses, creer_la_table, creer_la_regle, renommer)
    with pytest.raises(DBAPIError, match="dépendrait de lui-même"):
        jouer(scene.adresses, deranger)


def lire_un_etage(visite: TestClient, sous: str | None = None, **page: int) -> dict[str, Any]:
    """Ouvre un étage de l'arbre.

    Args:
        visite: Navigateur de qui le lit.
        sous: L'agent ouvert. Absent : l'étage du haut.
        **page: « page » et « nombre ».

    Returns:
        L'étage, où chaque agent n'est plus que son nom et le nombre de ceux qui en dépendent.
    """
    reponse = visite.get(f"{ADRESSE}/arbre", params=page | ({"sous": sous} if sous else {}))
    assert reponse.status_code == 200, reponse.text
    lu = reponse.json()
    return lu | {"elements": [(un["nom"], un["dependants"]) for un in lu["elements"]]}


def test_l_arbre_s_ouvre_un_etage_a_la_fois(awa: TestClient) -> None:
    koffi = embaucher(awa, "koffi")
    awa_kone = embaucher(awa, "Awa", koffi)
    embaucher(awa, "Yao", koffi)
    embaucher(awa, "Mariam", awa_kone)
    embaucher(awa, "Binta")
    # Dans l'ordre des noms, sans tenir compte des majuscules.
    haut = {"total": 2, "pages": 1, "elements": [("Binta", 0), ("koffi", 2)]}
    assert lire_un_etage(awa) == haut
    assert lire_un_etage(awa, koffi)["elements"] == [("Awa", 1), ("Yao", 0)]
    assert lire_un_etage(awa, awa_kone)["elements"] == [("Mariam", 0)]
    # Page par page, comme la liste.
    assert lire_un_etage(awa, koffi, page=2, nombre=1) == {
        "total": 2,
        "pages": 2,
        "elements": [("Yao", 0)],
    }
    # Son chef est dans la corbeille : sans ce déplacement, plus rien ne mènerait à Mariam.
    assert awa.delete(f"{ADRESSE}/{awa_kone}", params={"version": 1}).status_code == 204
    assert lire_un_etage(awa)["elements"] == [("Binta", 0), ("koffi", 1), ("Mariam", 0)]
    assert awa.post(f"{ADRESSE}/corbeille/{awa_kone}").status_code == 200
    assert lire_un_etage(awa) == haut


def test_des_numeros_se_rangent_dans_l_ordre_ou_ils_sont_donnes(
    scene: Scene, awa: TestClient
) -> None:
    for rang in range(8, 12):
        embaucher(awa, f"F-{rang}")

    async def lire(base: Base) -> list[list[str]]:
        """Lit l'étage du haut, comme des noms puis comme des numéros.

        Args:
            base: La base ouverte.

        Returns:
            Les deux ordres.
        """
        async with base.session(scene.acme) as session:
            etages = [
                await lire_l_arbre(session, Agent.nom, Agent.chef, None, 50, 1, par_numero=numero)
                for numero in (False, True)
            ]
        return [[un.nom for un in etage.elements] for etage in etages]

    noms, numeros = scene.faire(lire)
    assert noms == ["F-10", "F-11", "F-8", "F-9"]
    assert numeros == ["F-8", "F-9", "F-10", "F-11"]


def test_l_arbre_ne_montre_que_ce_que_la_personne_peut_voir(scene: Scene) -> None:
    def limiter_la_table() -> None:
        """Fait suivre à la table la portée de ses droits, comme la migration d'un module."""
        limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=MODIFIER)

    jouer(scene.adresses, creer_la_table, creer_la_regle, limiter_la_table)
    awa, koffi = (scene.inscrire(f"{nom}@exemple.ci") for nom in ("awa", "koffi"))

    async def essayer(base: Base) -> list[list[tuple[str, int]]]:
        """Range deux agents d'Awa et un de Koffi l'un sous l'autre, puis lit l'arbre d'Awa.

        Args:
            base: La base ouverte.

        Returns:
            L'étage du haut, puis ceux des deux agents d'Awa.
        """
        haut, cache, bas = uuid7(), uuid7(), uuid7()
        for qui, id, nom, chef in (
            (awa, haut, "Haut", None),
            (koffi, cache, "Secret de Koffi", haut),
            (awa, bas, "Bas", cache),
        ):
            async with base.session(scene.acme) as session:
                await agir_pour(session, qui.id)
                await dire_les_limites(session, {LIRE: "siennes"})
                session.add(Agent(id=id, nom=nom, chef=chef))
        async with base.session(scene.acme) as session:
            await agir_pour(session, awa.id)
            await dire_les_limites(session, {LIRE: "siennes"})
            etages = [
                await lire_l_arbre(session, Agent.nom, Agent.chef, sous, 50, 1)
                for sous in (None, haut, bas)
            ]
        return [[(un.nom, un.dependants) for un in etage.elements] for etage in etages]

    # Ni son nom, ni même son existence : « Haut » n'a personne sous lui.
    assert scene.faire(essayer) == [[("Bas", 0), ("Haut", 0)], [], []]
