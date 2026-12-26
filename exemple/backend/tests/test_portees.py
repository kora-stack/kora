"""Portées tenues par un vrai PostgreSQL : les siennes, celles de l'équipe, toutes."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from app.base.connexion import Base, agir_pour
from app.base.corbeille import jeter, lire_la_corbeille, remettre
from app.base.isolation import IsolationIncompleteError
from app.base.liens import nommer
from app.base.modeles import Jetable, Modele
from app.base.portees import HorsDePorteeError, Limites, Portee, dire_les_limites, sans_limite
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    ne_plus_limiter,
    suivre_les_changements,
)
from app.comptes.suivi import lire_le_suivi
from app.droits.modeles import Equipe, MembreDeLEquipe
from tests.donnees import Adresses, creer_client, creer_compte, jouer, ouverte

TABLE = "dossiers_de_test"
VOIR_LES_SIENS: Limites = {"dossiers.lire": "siennes"}
VOIR_LEQUIPE: Limites = {"dossiers.lire": "equipe"}

pytestmark = pytest.mark.anyio


class Dossier(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom.
    """

    __tablename__ = TABLE

    nom: Mapped[str]


def creer_la_table() -> None:
    """Crée la table de « Dossier », qui suit la portée de ses droits."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    limiter(
        TABLE, lire="dossiers.lire", modifier="dossiers.modifier", supprimer="dossiers.supprimer"
    )


@dataclass(frozen=True)
class Clinique:
    """Un client où trois personnes ont chacune un dossier, qui porte leur nom.

    Attributes:
        base: La base ouverte.
        adresse: Son adresse.
        client: Le client.
        awa: Dans l'équipe « Accueil ».
        koffi: Dans la même équipe.
        mariam: Sans équipe.
        dossiers: Le dossier de chacun, et « ancien », qui n'a pas d'auteur.
    """

    base: Base
    adresse: str
    client: UUID
    awa: UUID
    koffi: UUID
    mariam: UUID
    dossiers: dict[str, UUID]

    @asynccontextmanager
    async def pour(
        self, compte: UUID | None, limites: Limites | None = None
    ) -> AsyncGenerator[AsyncSession]:
        """Ouvre une session au nom d'une personne.

        Args:
            compte: Son compte, ou None pour l'application seule.
            limites: Ses limites. None : personne ne les a dites.

        Yields:
            La session, validée à la sortie du bloc.
        """
        async with self.base.session(self.client) as session:
            if compte is not None:
                await agir_pour(session, compte)
            if limites is not None:
                await dire_les_limites(session, limites)
            yield session


async def noms(session: AsyncSession) -> list[str]:
    """Lit tous les noms, avec une requête écrite à la main qui ne pense pas aux portées.

    Args:
        session: Session de la base.

    Returns:
        Les noms, par ordre alphabétique.
    """
    return list(await session.scalars(sa.text(f"select nom from {TABLE} order by nom")))  # noqa: S608


async def remplir(base: Base, adresses: Adresses, nom: str) -> Clinique:
    """Prépare un client, ses trois personnes et leurs dossiers.

    Args:
        base: La base ouverte.
        adresses: Ses adresses.
        nom: Nom court du client.

    Returns:
        Le client.
    """
    client = creer_client(adresses, nom)
    comptes = {
        qui: (await creer_compte(base, client, f"{qui}@{nom}.test")).id
        for qui in ("awa", "koffi", "mariam")
    }
    dossiers: dict[str, UUID] = {}
    for qui, compte in [*comptes.items(), ("ancien", None)]:
        async with base.session(client) as session:
            if compte is not None:
                await agir_pour(session, compte)
                await dire_les_limites(session, {})
            ligne = Dossier(nom=qui)
            session.add(ligne)
            await session.flush()
            dossiers[qui] = ligne.id
    async with base.session(client) as session:
        equipe = Equipe(nom="Accueil")
        session.add(equipe)
        await session.flush()
        session.add_all(
            MembreDeLEquipe(equipe_id=equipe.id, compte_id=comptes[qui]) for qui in ("awa", "koffi")
        )
    return Clinique(base, adresses.application, client, **comptes, dossiers=dossiers)


@pytest.fixture
async def clinique(base_a_jour: Adresses) -> AsyncGenerator[Clinique]:
    """Donne une clinique, dans une base qui en sert une autre.

    Args:
        base_a_jour: La base à jour.

    Yields:
        La clinique.
    """
    jouer(base_a_jour, creer_la_table)
    async with ouverte(base_a_jour.application) as base:
        await remplir(base, base_a_jour, "voisine")
        yield await remplir(base, base_a_jour, "acacia")


async def test_chacun_ne_voit_que_sa_portee(clinique: Clinique) -> None:
    """Une requête qui oublie les portées n'en montre pas trop."""
    tous = ["ancien", "awa", "koffi", "mariam"]
    async with clinique.pour(clinique.awa, VOIR_LES_SIENS) as session:
        assert await noms(session) == ["awa"]
    async with clinique.pour(clinique.awa, VOIR_LEQUIPE) as session:
        assert await noms(session) == ["awa", "koffi"]
    async with clinique.pour(clinique.mariam, VOIR_LEQUIPE) as session:
        assert await noms(session) == ["mariam"]
    async with clinique.pour(clinique.mariam, {"dossiers.lire": "toutes"}) as session:
        assert await noms(session) == tous
    async with clinique.pour(clinique.awa, {}) as session:
        assert await noms(session) == tous
    # L'application seule : il n'y a personne dont limiter la vue.
    async with clinique.pour(None) as session:
        assert await noms(session) == tous


async def test_un_oubli_ferme(clinique: Clinique) -> None:
    """Une personne dont personne n'a dit les limites, ou une portée inconnue, ne voit rien."""
    async with clinique.pour(clinique.awa) as session:
        assert await noms(session) == []
    async with clinique.pour(clinique.awa) as session:
        await session.execute(
            sa.text("select set_config('kora.limites', '{\"dossiers.lire\": \"tout\"}', true)")
        )
        assert await noms(session) == []


async def test_les_limites_survivent_a_une_validation(clinique: Clinique) -> None:
    """Un « commit » au milieu d'un travail ne les fait pas oublier, ni passer à un autre."""
    async with clinique.pour(clinique.awa, VOIR_LES_SIENS) as session:
        await session.commit()
        assert await noms(session) == ["awa"]
    async with clinique.pour(None) as session:
        assert len(await noms(session)) == 4


async def test_voir_sans_pouvoir_changer(clinique: Clinique) -> None:
    """Awa voit tout, et ne change que les siens : la base refuse avec une phrase."""
    limites: Limites = {"dossiers.modifier": "siennes", "dossiers.supprimer": "equipe"}
    renommer = sa.update(Dossier).values(nom="changé")
    async with clinique.pour(clinique.awa, limites) as session:
        await session.execute(renommer.where(Dossier.id == clinique.dossiers["awa"]))
    for autre in ("koffi", "ancien"):
        with pytest.raises(HorsDePorteeError, match="que les vôtres"):
            async with clinique.pour(clinique.awa, limites) as session:
                await session.execute(renommer.where(Dossier.id == clinique.dossiers[autre]))
    # Supprimer et remettre suivent l'autre droit.
    async with clinique.pour(clinique.awa, limites) as session:
        assert await jeter(session, Dossier, clinique.dossiers["koffi"], 1)
    async with clinique.pour(clinique.awa, limites) as session:
        assert await remettre(session, Dossier, clinique.dossiers["koffi"])
    with pytest.raises(HorsDePorteeError, match="ceux de votre équipe"):
        async with clinique.pour(clinique.awa, limites) as session:
            await jeter(session, Dossier, clinique.dossiers["mariam"], 1)
    # Une suppression écrite à la main, sans condition, ne lit rien : elle est refusée aussi.
    with pytest.raises(HorsDePorteeError):
        async with clinique.pour(clinique.awa, limites) as session:
            await session.execute(sa.text(f"delete from {TABLE}"))  # noqa: S608
    async with clinique.pour(None) as session:
        assert await noms(session) == ["ancien", "changé", "koffi", "mariam"]


async def test_un_element_cache_n_existe_pas(clinique: Clinique) -> None:
    """Modifier ou supprimer ce que l'on ne voit pas ne dit pas qu'il existe."""
    async with clinique.pour(clinique.awa, VOIR_LES_SIENS) as session:
        assert not await jeter(session, Dossier, clinique.dossiers["koffi"], 1)
        change = await session.execute(
            sa.update(Dossier).where(Dossier.id == clinique.dossiers["koffi"]).values(nom="x")
        )
        assert getattr(change, "rowcount", None) == 0


async def test_la_corbeille_suit_la_portee(clinique: Clinique) -> None:
    """Chacun retrouve ses dossiers supprimés, et son ménage efface aussi ceux des autres."""
    for qui in ("awa", "koffi"):
        async with clinique.pour(None) as session:
            assert await jeter(session, Dossier, clinique.dossiers[qui], 1)
    async with clinique.pour(clinique.awa, VOIR_LES_SIENS) as session:
        total, lignes = await lire_la_corbeille(session, Dossier, 10)
        assert (total, [ligne.nom for ligne in lignes]) == (1, ["awa"])


@pytest.mark.parametrize("lire", ["toutes", "siennes"])
async def test_la_corbeille_suit_aussi_le_droit_de_supprimer(
    clinique: Clinique, lire: Portee
) -> None:
    """Elle s'ouvre avec ce droit, même à qui n'a pas celui de voir : absent, il vaut « toutes »."""
    for qui in ("awa", "koffi", "mariam"):
        async with clinique.pour(None) as session:
            assert await jeter(session, Dossier, clinique.dossiers[qui], 1)
    attendus: dict[Portee, list[str]] = {"siennes": ["awa"], "equipe": ["awa", "koffi"]}
    for portee, vus in attendus.items():
        limites: Limites = {"dossiers.lire": lire, "dossiers.supprimer": portee}
        async with clinique.pour(clinique.awa, limites) as session:
            _, lignes = await lire_la_corbeille(session, Dossier, 10)
            assert sorted(ligne.nom for ligne in lignes) == (vus if lire == "toutes" else ["awa"])
            assert await remettre(session, Dossier, clinique.dossiers["mariam"]) is None


async def test_le_nom_d_un_element_supprime_reste_pour_qui_le_voyait(clinique: Clinique) -> None:
    """La facture d'un client supprimé le nomme encore, sauf à qui ne le voyait déjà pas."""
    async with clinique.pour(None) as session:
        assert await jeter(session, Dossier, clinique.dossiers["koffi"], 1)
    koffi = clinique.dossiers["koffi"]
    cas: list[tuple[Limites, dict[UUID, str]]] = [
        ({"dossiers.supprimer": "siennes"}, {koffi: "koffi (supprimé)"}),
        ({"dossiers.lire": "siennes"}, {}),
    ]
    for limites, attendu in cas:
        async with clinique.pour(clinique.awa, limites) as session:
            assert await nommer(session, Dossier, Dossier.nom, [koffi], "supprimé") == attendu
            assert await session.scalar(sa.text("select current_setting('kora.nommer', true)")) in (
                None,
                "",
            )


async def test_l_application_agit_sans_limite(clinique: Clinique) -> None:
    """Le bloc voit et change tout, puis les limites reviennent, même après une erreur.

    Raises:
        ZeroDivisionError: Voulue, pour quitter un bloc.
    """
    limites: Limites = {"dossiers.lire": "siennes", "dossiers.modifier": "siennes"}
    async with clinique.pour(clinique.awa, limites) as session:
        async with sans_limite(session):
            assert len(await noms(session)) == 4
            dossier = await session.get_one(Dossier, (clinique.client, clinique.dossiers["koffi"]))
            # Écrit seulement à la sortie du bloc, et encore sans limite.
            dossier.nom = "réglé"
        assert await noms(session) == ["awa"]
        with pytest.raises(ZeroDivisionError):
            async with sans_limite(session):
                raise ZeroDivisionError
        assert await noms(session) == ["awa"]
    async with clinique.pour(None) as session:
        assert "réglé" in await noms(session)


@pytest.mark.parametrize(
    ("limites", "attendu"),
    [
        # Rien de plus à dire : la réponse est la même pour tous ceux qui voient tout.
        ({}, {"awa": None, "koffi": None, "mariam": None, "ancien": None}),
        (
            {"dossiers.modifier": "siennes"},
            {"awa": "moi", "koffi": "autre", "mariam": "autre", "ancien": "autre"},
        ),
        (
            {"dossiers.modifier": "equipe"},
            {"awa": "moi", "koffi": "equipe", "mariam": "autre", "ancien": "autre"},
        ),
    ],
)
async def test_le_suivi_dit_a_qui_est_chaque_element(
    clinique: Clinique, limites: Limites, attendu: dict[str, str | None]
) -> None:
    """La page n'offre « Modifier » que sur ce que la personne peut modifier."""
    async with clinique.pour(clinique.awa, limites) as session:
        lignes = (await session.scalars(sa.select(Dossier))).all()
        suivis = await lire_le_suivi(session, lignes)
    vus = {
        ligne.nom: suivi.a_qui and suivi.a_qui.value
        for ligne, suivi in zip(lignes, suivis, strict=True)
    }
    assert vus == attendu


async def test_changer_d_equipe_change_la_vue(clinique: Clinique) -> None:
    """Les éléments d'une personne la suivent dans sa nouvelle équipe."""
    async with clinique.pour(None) as session:
        await session.execute(
            sa.delete(MembreDeLEquipe).where(MembreDeLEquipe.compte_id == clinique.koffi)
        )
    async with clinique.pour(clinique.awa, VOIR_LEQUIPE) as session:
        assert await noms(session) == ["awa"]


async def test_un_droit_a_portee_sans_regle_empeche_de_demarrer(clinique: Clinique) -> None:
    """La page des rôles proposerait « les siennes », et la personne verrait tout."""
    base = Base(clinique.adresse)
    try:
        base.portees = ["dossiers.lire", "dossiers.modifier", "dossiers.supprimer"]
        await base.ouvrir()
        assert base.prete
    finally:
        await base.fermer()
    base = Base(clinique.adresse)
    try:
        base.portees = ["dossiers.lire", "dossiers.payer"]
        with pytest.raises(IsolationIncompleteError, match=r"- dossiers\.payer\n"):
            await base.ouvrir()
    finally:
        await base.fermer()


async def test_ne_plus_limiter(clinique: Clinique, base_a_jour: Adresses) -> None:
    """Défait, tout redevient visible."""
    jouer(base_a_jour, lambda: ne_plus_limiter(TABLE))
    async with clinique.pour(clinique.awa, VOIR_LES_SIENS) as session:
        assert len(await noms(session)) == 4
