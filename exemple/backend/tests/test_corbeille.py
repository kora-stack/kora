"""Corbeille des lignes supprimées, tenue par un vrai PostgreSQL."""

import contextlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from app.base import corbeille
from app.base.connexion import Base, agir_pour
from app.base.corbeille import DUREE, jeter, lire_la_corbeille, ouvrir_la_corbeille, remettre
from app.base.modeles import Jetable, Modele
from app.base.tables import (
    MIGRATION,
    ajouter_une_corbeille,
    creer_table_du_client,
    retirer_la_corbeille,
    suivre_les_changements,
)
from app.comptes.suivi import lire_le_suivi
from tests.charge import recopier
from tests.donnees import (
    Adresses,
    creer_client,
    creer_compte,
    en_transaction,
    executer,
    jouer,
    ouverte,
    recente,
)

TABLE = "documents_de_test"


class Document(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom, unique chez un client parmi ceux qui ne sont pas supprimés.
    """

    __tablename__ = TABLE

    nom: Mapped[str]


def creer_la_table() -> None:
    """Crée la table de « Document », et une autre qui désigne ses lignes."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    op.create_index(
        "nom_unique",
        TABLE,
        ["tenant_id", "nom"],
        unique=True,
        postgresql_where=sa.text("supprime_le is null"),
    )
    creer_table_du_client(
        "pages_de_test",
        sa.Column("document_id", sa.Uuid, nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"], [f"{TABLE}.tenant_id", f"{TABLE}.id"]
        ),
    )


@pytest.fixture
def documents(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec une table qui a une corbeille.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_la_table)
    return base_a_jour


@asynccontextmanager
async def chez(
    base: Base, client: UUID, compte: UUID | None = None
) -> AsyncGenerator[AsyncSession]:
    """Ouvre une session au nom d'une personne.

    Args:
        base: La base ouverte.
        client: Son client.
        compte: Son compte, ou None pour l'application seule.

    Yields:
        La session, validée à la sortie du bloc.
    """
    async with base.session(client) as session:
        if compte is not None:
            await agir_pour(session, compte)
        yield session


async def ajouter(session: AsyncSession, *noms: str) -> list[UUID]:
    """Ajoute des documents.

    Args:
        session: Session de la base.
        *noms: Leurs noms.

    Returns:
        Leurs identifiants.
    """
    lignes = [Document(nom=nom) for nom in noms]
    session.add_all(lignes)
    await session.flush()
    return [ligne.id for ligne in lignes]


async def noms(session: AsyncSession) -> list[str]:
    """Lit les noms de tous les documents, avec une requête qui oublie la corbeille.

    Args:
        session: Session de la base.

    Returns:
        Les noms, par ordre alphabétique.
    """
    return list(await session.scalars(sa.text(f"select nom from {TABLE} order by nom")))  # noqa: S608


def vieillir(adresses: Adresses, *lignes: UUID, jours: int = 31) -> None:
    """Fait croire que des documents ont été supprimés depuis longtemps.

    Args:
        adresses: Adresses de la base.
        *lignes: Leurs identifiants.
        jours: Depuis combien de jours.
    """
    choisies = ", ".join(f"'{ligne}'" for ligne in lignes)
    executer(
        adresses,
        f"select set_config('{MIGRATION}', 'oui', true)",
        f"alter table {TABLE} no force row level security",
        f"update {TABLE} set supprime_le = supprime_le - interval '{jours} days' "  # noqa: S608
        f"where id in ({choisies})",
        f"alter table {TABLE} force row level security",
    )


def restants(adresses: Adresses) -> list[str]:
    """Lit les noms de toutes les lignes de la table, y compris celles que rien ne montre.

    Args:
        adresses: Adresses de la base.

    Returns:
        Les noms, par ordre alphabétique.
    """

    def lire(connexion: Connection) -> list[str]:
        """Lit la table sans ses règles, puis les remet.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les noms.
        """
        connexion.execute(sa.text(f"alter table {TABLE} no force row level security"))
        lus = list(connexion.scalars(sa.text(f"select nom from {TABLE} order by nom")))  # noqa: S608
        connexion.execute(sa.text(f"alter table {TABLE} force row level security"))
        return lus

    return en_transaction(adresses, lire)


@pytest.mark.anyio
async def test_une_ligne_supprimee_disparait_de_toute_requete_et_revient(
    documents: Adresses,
) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        koffi = await creer_compte(base, acme, "koffi@exemple.ci")
        async with chez(base, acme, awa.id) as session:
            a, _ = await ajouter(session, "a", "b")

        async with chez(base, acme, koffi.id) as session:
            assert await jeter(session, Document, a, 1)
            # Même dans la transaction qui l'a supprimée.
            assert await noms(session) == ["b"]
            assert await session.scalar(sa.select(sa.func.count()).select_from(Document)) == 1
            assert await session.scalar(sa.select(Document).where(Document.id == a)) is None

        async with chez(base, acme) as session:
            assert await noms(session) == ["b"]
            total, lignes = await lire_la_corbeille(session, Document, 50)
            assert (total, [ligne.nom for ligne in lignes]) == (1, ["a"])
            suivi = (await lire_le_suivi(session, lignes))[0]
            # Lire la corbeille ne la laisse pas ouverte.
            assert await noms(session) == ["b"]
        assert (suivi.ajoute_par, suivi.modifie_par, suivi.supprime_par) == ("awa", None, "koffi")
        assert suivi.supprime_le is not None
        assert recente(suivi.supprime_le)
        assert suivi.efface_le == suivi.supprime_le + DUREE

        async with chez(base, acme, awa.id) as session:
            revenue = await remettre(session, Document, a)
            assert revenue is not None
            assert (revenue.nom, revenue.version) == ("a", 3)
            suivi = (await lire_le_suivi(session, [revenue]))[0]
            assert (suivi.supprime_le, suivi.supprime_par, suivi.efface_le) == (None, None, None)
            # On voit ainsi qui l'a remise.
            assert suivi.modifie_par == "awa"
            assert await noms(session) == ["a", "b"]
            assert await lire_la_corbeille(session, Document, 50) == (0, [])


@pytest.mark.anyio
async def test_une_ligne_deja_lue_revient_telle_que_la_base_la_garde(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base, chez(base, acme) as session:
        (a,) = await ajouter(session, "a")
        lue = await session.scalar(sa.select(Document).where(Document.id == a))
        assert lue is not None
        assert await jeter(session, Document, a, 1)
        async with ouvrir_la_corbeille(session):
            await session.execute(sa.text(f"update {TABLE} set nom = 'b'"))  # noqa: S608
        revenue = await remettre(session, Document, a)
        assert revenue is not None
        assert (revenue.nom, revenue.version, revenue.supprime_le) == ("b", 3, None)


@pytest.mark.anyio
async def test_ce_qui_ne_se_supprime_pas_et_ne_revient_pas(documents: Adresses) -> None:
    acme, globex = creer_client(documents, "acme"), creer_client(documents, "globex")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            (a,) = await ajouter(session, "a")
            assert not await jeter(session, Document, a, 2)
            assert await remettre(session, Document, a) is None
        async with chez(base, globex) as session:
            assert not await jeter(session, Document, a, 1)
        async with chez(base, acme) as session:
            assert await jeter(session, Document, a, 1)
            assert not await jeter(session, Document, a, 2)
        async with chez(base, globex) as session:
            assert await lire_la_corbeille(session, Document, 50) == (0, [])
            assert await remettre(session, Document, a) is None


@pytest.mark.anyio
async def test_une_requete_ne_peut_pas_mentir_sur_la_suppression(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    ancien = datetime(2020, 1, 1, tzinfo=UTC)
    async with ouverte(documents.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        koffi = await creer_compte(base, acme, "koffi@exemple.ci")
        async with chez(base, acme, awa.id) as session:
            session.add(Document(nom="a", supprime_le=ancien, supprime_par=koffi.id))
            await session.flush()
            assert await noms(session) == ["a"]
            async with ouvrir_la_corbeille(session):
                await session.execute(
                    sa.update(Document).values(
                        supprime_le=ancien,
                        supprime_par=koffi.id,
                        modifie_le=ancien,
                        modifie_par=koffi.id,
                    )
                )
            _, lignes = await lire_la_corbeille(session, Document, 50)
            # Supprimer ne fait pas passer quelqu'un pour le dernier auteur.
            suivi = (await lire_le_suivi(session, lignes))[0]
            assert (suivi.modifie_le, suivi.modifie_par) == (None, None)
            session.expire_all()
            async with ouvrir_la_corbeille(session):
                # Une seconde fois : la date ne recule pas.
                await session.execute(sa.update(Document).values(supprime_le=ancien, nom="b"))
            _, lignes = await lire_la_corbeille(session, Document, 50)
            suivi = (await lire_le_suivi(session, lignes))[0]
    assert (suivi.supprime_par, recente(suivi.supprime_le)) == ("awa", True)


@pytest.mark.anyio
async def test_trente_jours_plus_tard_elle_ne_revient_plus_puis_s_efface(
    documents: Adresses,
) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, b, c, d = await ajouter(session, "a", "b", "c", "d")
            page = "insert into pages_de_test (id, document_id) values (gen_random_uuid(), :id)"
            await session.execute(sa.text(page), {"id": b})
            for ligne in (a, b, c):
                assert await jeter(session, Document, ligne, 1)
        vieillir(documents, a, b, c)
        async with chez(base, acme) as session:
            assert await lire_la_corbeille(session, Document, 50) == (0, [])
            assert await remettre(session, Document, a) is None
        assert restants(documents) == ["a", "b", "c", "d"]

        async with chez(base, acme) as session:
            assert await jeter(session, Document, d, 1)
        # « b » est encore désigné par une page. Il reste, caché, et n'empêche pas les autres.
        assert restants(documents) == ["b", "d"]
        async with chez(base, acme) as session:
            total, lignes = await lire_la_corbeille(session, Document, 50)
            assert (total, [ligne.nom for ligne in lignes]) == (1, ["d"])


@pytest.mark.anyio
async def test_la_corbeille_se_lit_page_par_page_les_dernieres_d_abord(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            lignes = await ajouter(session, "a", "b", "c")
        for ligne in (lignes[1], lignes[0], lignes[2]):
            async with chez(base, acme) as session:
                assert await jeter(session, Document, ligne, 1)
        async with chez(base, acme) as session:
            for page, attendus in ((1, ["c", "a"]), (2, ["b"])):
                total, lues = await lire_la_corbeille(session, Document, 2, page)
                assert (total, [ligne.nom for ligne in lues]) == (3, attendus)


@pytest.mark.anyio
async def test_une_valeur_unique_se_libere_et_peut_etre_reprise(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            (a,) = await ajouter(session, "a")
            assert await jeter(session, Document, a, 1)
            await ajouter(session, "a")
        with pytest.raises(IntegrityError):
            async with chez(base, acme) as session:
                await remettre(session, Document, a)


@pytest.mark.anyio
async def test_une_erreur_ne_laisse_pas_la_corbeille_ouverte(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            (a,) = await ajouter(session, "a")
            assert await jeter(session, Document, a, 1)

        async def echouer() -> None:
            """Ouvre la corbeille, puis échoue.

            Raises:
                ValueError: Toujours.
            """
            async with chez(base, acme) as session, ouvrir_la_corbeille(session):
                assert await noms(session) == ["a"]
                raise ValueError

        with pytest.raises(ValueError, match=r"^$"):
            await echouer()
        # La même connexion sert à la demande suivante.
        async with chez(base, acme) as session:
            assert await noms(session) == []


@pytest.mark.anyio
async def test_retirer_la_corbeille_efface_ce_qu_elle_contient(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base, chez(base, acme) as session:
        a, _ = await ajouter(session, "a", "b")
        assert await jeter(session, Document, a, 1)

    def retirer() -> None:
        """Défait la corbeille, comme « downgrade » dans une migration."""
        op.drop_index("nom_unique", TABLE)
        op.execute(f"alter table {TABLE} no force row level security")
        retirer_la_corbeille(TABLE)
        op.execute(f"alter table {TABLE} force row level security")

    jouer(documents, retirer)
    assert restants(documents) == ["b"]
    jouer(documents, lambda: ajouter_une_corbeille(TABLE))
    assert restants(documents) == ["b"]


@pytest.mark.anyio
async def test_l_essai_de_charge_remplit_la_corbeille_sans_toucher_a_la_liste(
    documents: Adresses,
) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, _ = await ajouter(session, "a", "b")
            assert await jeter(session, Document, a, 1)
        assert await recopier(base, acme, a, nombre=30, jetee=True) == TABLE
        async with chez(base, acme) as session:
            assert await noms(session) == ["b"]
            total, lignes = await lire_la_corbeille(session, Document, 50)
            assert (total, len({ligne.nom for ligne in lignes})) == (31, 31)


@pytest.mark.anyio
async def test_un_ordre_sans_condition_ne_touche_pas_a_la_corbeille(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, _ = await ajouter(session, "a", "b")
            assert await jeter(session, Document, a, 1)
        # Sans lire aucune colonne : PostgreSQL ne contrôle alors pas une règle de lecture.
        async with chez(base, acme) as session:
            await session.execute(sa.text(f"update {TABLE} set version = 99"))  # noqa: S608
            await session.execute(sa.text(f"delete from {TABLE}"))  # noqa: S608
        async with chez(base, acme) as session:
            _, lignes = await lire_la_corbeille(session, Document, 50)
            assert [(ligne.nom, ligne.version) for ligne in lignes] == [("a", 2)]


@pytest.mark.anyio
async def test_vingt_neuf_jours_plus_tard_elle_revient_encore(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, b = await ajouter(session, "a", "b")
            assert await jeter(session, Document, a, 1)
        vieillir(documents, a, jours=29)
        async with chez(base, acme) as session:
            # Le ménage passe, et la laisse.
            assert await jeter(session, Document, b, 1)
        async with chez(base, acme) as session:
            assert (await lire_la_corbeille(session, Document, 50))[0] == 2
            assert await remettre(session, Document, a) is not None


@pytest.mark.anyio
async def test_le_menage_n_efface_pas_ce_que_quelqu_un_remet(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, b = await ajouter(session, "a", "b")
            assert await jeter(session, Document, a, 1)
        vieillir(documents, a, jours=29)
        async with chez(base, acme) as remise:
            assert await remettre(remise, Document, a) is not None
            # L'échéance passe avant que ce geste soit validé, et le ménage arrive.
            monkeypatch.setattr(corbeille, "DUREE", timedelta(days=1))
            async with chez(base, acme) as session:
                assert await jeter(session, Document, b, 1)
        async with chez(base, acme) as session:
            assert await noms(session) == ["a"]


@pytest.mark.anyio
async def test_des_lignes_designees_ne_cachent_pas_les_suivantes_au_menage(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(corbeille, "MENAGE", 2)
    # Contrôlée à la validation seulement : son refus arriverait après la suppression.
    executer(
        documents,
        "alter table pages_de_test alter constraint pages_de_test_tenant_id_document_id_fkey"
        " deferrable initially deferred",
    )
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            lignes = await ajouter(session, "a", "b", "c", "d", "e")
            for ligne in lignes[:3]:
                page = "insert into pages_de_test (id, document_id) values (gen_random_uuid(), :id)"
                await session.execute(sa.text(page), {"id": ligne})
            for ligne in lignes[:4]:
                assert await jeter(session, Document, ligne, 1)
        vieillir(documents, *lignes[:4])
        async with chez(base, acme) as session:
            assert await jeter(session, Document, lignes[4], 1)
    assert restants(documents) == ["a", "b", "c", "e"]


@pytest.mark.anyio
async def test_une_erreur_rattrapee_referme_la_corbeille(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, _ = await ajouter(session, "a", "b")
            assert await jeter(session, Document, a, 1)
        async with chez(base, acme) as session:
            # Une erreur de la base, puis une autre : la suite du travail reste possible.
            for casse in ("select 1 / 0", "select 1"):
                with contextlib.suppress(DBAPIError, ValueError):
                    async with ouvrir_la_corbeille(session):
                        await session.execute(sa.text(casse))
                        raise ValueError
                assert await noms(session) == ["b"]


@pytest.mark.anyio
async def test_une_corbeille_ouverte_dans_une_autre_ne_la_referme_pas(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base, chez(base, acme) as session:
        (a,) = await ajouter(session, "a")
        assert await jeter(session, Document, a, 1)
        async with ouvrir_la_corbeille(session):
            assert (await lire_la_corbeille(session, Document, 50))[0] == 1
            assert await noms(session) == ["a"]
        assert await noms(session) == []
