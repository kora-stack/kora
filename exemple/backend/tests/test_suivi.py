"""Auteur et date de chaque changement, écrits par un vrai PostgreSQL."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from app.base.client import SessionDuClient
from app.base.connexion import agir_pour
from app.base.modeles import DuClient, Modele, Suivie
from app.base.tables import (
    MIGRATION,
    creer_table_du_client,
    ne_plus_suivre,
    suivre_les_changements,
)
from app.comptes.acces import connecte
from app.comptes.suivi import lire_le_suivi
from app.contrats.commun import Suivi
from tests.charge import compter
from tests.donnees import Adresses, creer_client, creer_compte, en_transaction, executer, ouverte
from tests.scene import Scene, connecter


class Fiche(Suivie, DuClient, Modele):
    """Table d'exemple, créée par « fiches ».

    Attributes:
        nom: Son nom.
    """

    __tablename__ = "fiches_de_test"

    nom: Mapped[str]


def jouer(adresses: Adresses, *gestes: Callable[[], None]) -> None:
    """Fait ce qu'une migration ferait.

    Args:
        adresses: Adresses de la base de test.
        *gestes: Ce que la migration fait.
    """

    def faire(connexion: Connection) -> None:
        """Joue la migration.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        with Operations.context(MigrationContext.configure(connexion)):
            for geste in gestes:
                geste()

    en_transaction(adresses, faire)


def creer_la_table() -> None:
    """Crée la table de « Fiche », sans suivre ses changements."""
    creer_table_du_client("fiches_de_test", sa.Column("nom", sa.Text, nullable=False))


@pytest.fixture
def fiches(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec une table dont les changements sont suivis.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_la_table, lambda: suivre_les_changements("fiches_de_test"))
    return base_a_jour


async def lire(session: AsyncSession, nom: str) -> Suivi:
    """Lit le suivi d'une fiche, tel qu'il est dans la base.

    Args:
        session: Session de la base.
        nom: Nom de la fiche.

    Returns:
        Son suivi.
    """
    fiche = (await session.scalars(sa.select(Fiche).where(Fiche.nom == nom))).one()
    await session.refresh(fiche)
    return (await lire_le_suivi(session, [fiche]))[0]


def recente(date: datetime | None) -> bool:
    """Dit si une date vient d'être écrite.

    Args:
        date: La date.

    Returns:
        Vrai à moins d'une minute de maintenant.
    """
    return date is not None and abs(datetime.now(UTC) - date) < timedelta(minutes=1)


@pytest.mark.anyio
async def test_la_base_ecrit_qui_ajoute_et_qui_modifie(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        koffi = await creer_compte(base, acme, "koffi@exemple.ci")

        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            fiche = Fiche(nom="a")
            session.add(fiche)
            await session.flush()
            # Le code la rend sans la relire.
            rendue = (await lire_le_suivi(session, [fiche]))[0]
        assert (rendue.ajoute_par, rendue.modifie_par, rendue.modifie_le) == ("awa", None, None)
        assert recente(rendue.ajoute_le)

        async with base.session(acme) as session:
            await agir_pour(session, koffi.id)
            modifiee = await session.scalar(
                sa.update(Fiche).where(Fiche.nom == "a").values(nom="b").returning(Fiche)
            )
            assert modifiee is not None
            suivi = (await lire_le_suivi(session, [modifiee]))[0]
        assert (suivi.ajoute_le, suivi.ajoute_par) == (rendue.ajoute_le, "awa")
        assert (suivi.modifie_par, recente(suivi.modifie_le)) == ("koffi", True)

        async with base.session(acme) as session:
            assert await lire(session, "b") == suivi


@pytest.mark.anyio
async def test_sans_personne_c_est_l_application(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            session.add(Fiche(nom="a"))
        # La même connexion sert ensuite une tâche de nuit : elle a oublié Awa.
        async with base.session(acme) as session:
            session.add(Fiche(nom="b"))
        async with base.session(acme) as session:
            suivi = await lire(session, "b")
    assert (suivi.ajoute_par, recente(suivi.ajoute_le)) == (None, True)


@pytest.mark.anyio
async def test_la_personne_reste_apres_une_validation_au_milieu(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            await session.commit()
            session.add(Fiche(nom="a"))
            await session.commit()
            async with session.begin_nested():
                session.add(Fiche(nom="b"))
        async with base.session(acme) as session:
            assert (await lire(session, "a")).ajoute_par == "awa"
            assert (await lire(session, "b")).ajoute_par == "awa"


@pytest.mark.anyio
async def test_une_requete_ne_peut_pas_mentir(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        koffi = await creer_compte(base, acme, "koffi@exemple.ci")
        ancien = datetime(2020, 1, 1, tzinfo=UTC)
        faux = {"ajoute_par": koffi.id, "ajoute_le": ancien, "modifie_par": koffi.id}
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            await session.execute(
                sa.insert(Fiche).values(id=uuid7(), nom="a", modifie_le=ancien, **faux)
            )
            suivi = await lire(session, "a")
            assert (suivi.ajoute_par, recente(suivi.ajoute_le)) == ("awa", True)
            assert (suivi.modifie_par, suivi.modifie_le) == (None, None)

            await session.execute(sa.update(Fiche).values(modifie_le=ancien, **faux))
            assert (await lire(session, "a")).ajoute_par == "awa"
            assert recente((await lire(session, "a")).ajoute_le)
            assert (await lire(session, "a")).modifie_par == "awa"
            assert recente((await lire(session, "a")).modifie_le)


@pytest.mark.anyio
async def test_une_fiche_deja_lue_montre_le_dernier_changement(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            session.add(Fiche(nom="a"))
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            fiche = (await session.scalars(sa.select(Fiche))).one()
            # Les deux façons de modifier avec SQLAlchemy.
            fiche.nom = "b"
            await session.flush()
            assert (await lire_le_suivi(session, [fiche]))[0].modifie_par == "awa"
            assert await session.scalar(sa.update(Fiche).values(nom="c").returning(Fiche)) is fiche
            assert (await lire_le_suivi(session, [fiche]))[0].modifie_par == "awa"


@pytest.mark.anyio
async def test_l_auteur_est_un_compte_du_meme_client(fiches: Adresses) -> None:
    acme, globex = creer_client(fiches, "acme"), creer_client(fiches, "globex")
    async with ouverte(fiches.application) as base:
        voisin = await creer_compte(base, globex, "awa@exemple.ci")

        async def ajouter(compte: UUID) -> None:
            """Ajoute une fiche chez « acme » au nom d'un compte.

            Args:
                compte: Le compte.
            """
            async with base.session(acme) as session:
                await agir_pour(session, compte)
                session.add(Fiche(nom="a"))

        for inconnu in (voisin.id, uuid7()):
            with pytest.raises(IntegrityError):
                await ajouter(inconnu)


@pytest.mark.anyio
async def test_les_noms_d_une_page_viennent_d_une_seule_requete(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        comptes = [await creer_compte(base, acme, f"p{rang}@exemple.ci") for rang in range(10)]
        for rang, compte in enumerate(comptes):
            async with base.session(acme) as session:
                await agir_pour(session, compte.id)
                session.add(Fiche(nom=str(rang)))
        async with base.session(acme) as session:
            lues = list(await session.scalars(sa.select(Fiche).order_by(Fiche.nom)))
            with compter() as travail:
                suivis = await lire_le_suivi(session, lues)
            assert [suivi.ajoute_par for suivi in suivis] == [f"p{rang}" for rang in range(10)]
            assert travail.requetes == 1
            with compter() as travail:
                assert await lire_le_suivi(session, []) == []
            assert travail.requetes == 0


def test_une_fiche_d_avant_n_invente_rien_et_la_migration_se_defait(
    base_a_jour: Adresses,
) -> None:
    client = creer_client(base_a_jour, "acme")
    chez_acme = f"select set_config('kora.tenant', '{client}', true)"
    ajout = "insert into fiches_de_test (id, nom) values (gen_random_uuid(), 'a')"
    lecture = "select ajoute_le, ajoute_par, modifie_le, modifie_par from fiches_de_test"
    jouer(base_a_jour, creer_la_table)
    executer(base_a_jour, chez_acme, ajout)

    def lire_la_ligne(connexion: Connection) -> list[object]:
        """Lit les quatre colonnes de la seule fiche.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Leurs valeurs.
        """
        connexion.execute(sa.text(chez_acme))
        return list(connexion.execute(sa.text(lecture)).one())

    jouer(base_a_jour, lambda: suivre_les_changements("fiches_de_test"))
    assert en_transaction(base_a_jour, lire_la_ligne) == [None] * 4

    # Une migration qui corrige des données ne passe pas pour le geste d'une personne.
    executer(
        base_a_jour,
        f"select set_config('{MIGRATION}', 'oui', true)",
        "alter table fiches_de_test no force row level security",
        "update fiches_de_test set nom = upper(nom)",
        "alter table fiches_de_test force row level security",
    )
    assert en_transaction(base_a_jour, lire_la_ligne) == [None] * 4

    jouer(base_a_jour, lambda: ne_plus_suivre("fiches_de_test"))
    executer(base_a_jour, chez_acme, "update fiches_de_test set nom = 'b'")
    jouer(base_a_jour, lambda: suivre_les_changements("fiches_de_test"))
    assert en_transaction(base_a_jour, lire_la_ligne) == [None] * 4


def test_un_geste_fait_a_la_main_dans_la_base_n_accuse_personne(fiches: Adresses) -> None:
    client = creer_client(fiches, "acme")
    executer(
        fiches,
        f"select set_config('kora.tenant', '{client}', true)",
        "insert into fiches_de_test (id, nom) values (gen_random_uuid(), 'a')",
    )
    # Le propriétaire des tables, sans client choisi, comme un administrateur dans psql.
    executer(
        fiches,
        "alter table fiches_de_test no force row level security",
        "update fiches_de_test set nom = 'b', modifie_le = '2020-01-01'",
    )
    notee = en_transaction(
        fiches,
        lambda c: c.execute(sa.text("select modifie_le, modifie_par from fiches_de_test")).one(),
    )
    assert (recente(notee.modifie_le), notee.modifie_par) == (True, None)


@pytest.mark.anyio
async def test_une_fiche_lue_puis_changee_sans_etre_relue_dit_vrai(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            session.add(Fiche(nom="a"))
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            fiche = (await session.scalars(sa.select(Fiche))).one()
            await session.execute(sa.update(Fiche).values(nom="b"))
            assert (await lire_le_suivi(session, [fiche]))[0].modifie_par == "awa"


@pytest.mark.anyio
async def test_un_changement_n_est_jamais_date_d_avant_l_ajout(fiches: Adresses) -> None:
    acme = creer_client(fiches, "acme")
    async with ouverte(fiches.application) as base, base.session(acme) as ancienne:
        # Sa transaction commence avant que la fiche existe.
        assert (await ancienne.scalars(sa.select(Fiche))).all() == []
        async with base.session(acme) as session:
            session.add(Fiche(nom="a"))
        await ancienne.execute(sa.update(Fiche).values(nom="b"))
        suivi = await lire(ancienne, "b")
    assert suivi.ajoute_le is not None
    assert suivi.modifie_le is not None
    assert suivi.modifie_le > suivi.ajoute_le


def test_une_route_reservee_agit_pour_la_personne_connectee(scene: Scene) -> None:
    jouer(scene.adresses, creer_la_table, lambda: suivre_les_changements("fiches_de_test"))

    async def ajouter(session: SessionDuClient) -> Suivi:
        """Ajoute une fiche, sans dire qui le demande.

        Args:
            session: Session de la base.

        Returns:
            Son suivi.
        """
        fiche = Fiche(nom="a")
        session.add(fiche)
        await session.flush()
        return (await lire_le_suivi(session, [fiche]))[0]

    def brancher(api: FastAPI) -> None:
        """Ajoute la route à l'API.

        Args:
            api: L'API.
        """
        api.add_api_route("/api/fiches", ajouter, methods=["POST"], dependencies=[connecte()])

    scene.inscrire(nom="Awa")
    with scene.ouvrir(ajouter=brancher) as visite:
        connecter(visite)
        assert visite.post("/api/fiches").json()["ajoute_par"] == "Awa"
