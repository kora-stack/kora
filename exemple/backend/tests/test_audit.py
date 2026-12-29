"""Journal d'audit, écrit par un vrai PostgreSQL."""

import asyncio
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.base import corbeille, migrer
from app.base.audit import (
    LONGUEUR,
    Trace,
    colonnes_a_revoir,
    ne_plus_tenir_le_journal,
    noter,
    sans_journal,
    tables_sans_trace,
    tenir_le_journal,
)
from app.base.connexion import Base, agir_pour
from app.base.corbeille import jeter, remettre
from app.base.modeles import Jetable, Modele
from app.base.tables import (
    MIGRATION,
    REGLAGE,
    ajouter_une_corbeille,
    creer_table_du_client,
    suivre_les_changements,
)
from app.comptes.gestion import donner_les_roles
from app.droits.modeles import DroitDuRole
from tests.donnees import (
    TEMPORAIRES,
    Adresses,
    creer_client,
    creer_compte,
    creer_role,
    en_transaction,
    executer,
    jouer,
    ouverte,
    recente,
)

TABLE = "contrats_de_test"

type Ligne = dict[str, Any]


class Contrat(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom.
        montant: Son montant, facultatif.
        note: Un texte libre.
        code: Un champ caché.
        photo: Un contenu binaire.
        vues: Un compteur technique.
    """

    __tablename__ = TABLE

    nom: Mapped[str]
    montant: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    note: Mapped[str | None]
    code: Mapped[str | None]
    photo: Mapped[bytes | None]
    vues: Mapped[int] = mapped_column(default=0)


def creer_la_table() -> None:
    """Crée la table de « Contrat », avec sa corbeille et son journal."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("montant", sa.Numeric(14, 2)),
        sa.Column("note", sa.Text),
        sa.Column("code", sa.Text),
        sa.Column("photo", sa.LargeBinary),
        sa.Column("vues", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    tenir_le_journal(TABLE, nom="nom", caches=("code",), ignores=("vues",))


def fait(ligne: Ligne) -> tuple[object, ...]:
    """Résume une ligne du journal.

    Args:
        ligne: La ligne, colonne par colonne.

    Returns:
        Son geste, son élément, son nom et son fait.
    """
    return ligne["geste"], ligne["element"], ligne["nom"], ligne["fait"]


@pytest.fixture
def contrats(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec une table qui tient son journal.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_la_table)
    return base_a_jour


async def lire(session: AsyncSession, source: str = TABLE) -> list[Ligne]:
    """Lit le journal d'une table, du plus ancien au plus récent.

    Args:
        session: Session de la base.
        source: Nom de la table.

    Returns:
        Ses lignes, colonne par colonne.
    """
    lignes = await session.execute(
        sa.text("select * from audit where source = :source order by le"), {"source": source}
    )
    return [dict(ligne) for ligne in lignes.mappings()]


async def lire_chez(base: Base, client: UUID, source: str = TABLE) -> list[Ligne]:
    """Lit le journal d'une table dans une session neuve.

    Args:
        base: La base ouverte.
        client: Le client.
        source: Nom de la table.

    Returns:
        Ses lignes, colonne par colonne.
    """
    async with base.session(client) as session:
        return await lire(session, source)


def sceaux(adresses: Adresses) -> list[tuple[UUID, int, bool]]:
    """Refait chaque empreinte, et la compare à celle qui est gardée.

    Args:
        adresses: Adresses de la base.

    Returns:
        Pour chaque sceau, dans l'ordre : le client, le numéro, et vrai si l'empreinte est juste.
        Une ligne du journal qui n'a pas de sceau vient d'abord, avec le numéro 0.
    """

    def faire(connexion: Connection) -> list[tuple[UUID, int, bool]]:
        """Lit les sceaux sans la règle des clients.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les sceaux.
        """
        connexion.execute(sa.text("alter table audit no force row level security"))
        connexion.execute(sa.text("alter table audit_sceaux no force row level security"))
        lus = connexion.execute(
            sa.text("""
                select tenant_id, coalesce(s.numero, 0) as numero,
                    a.id is not null and s.id is not null and s.empreinte = kora_empreinte(
                        a, s.numero, coalesce(lag(s.empreinte) over (
                            partition by tenant_id order by s.numero nulls first), '')) as juste
                from audit_sceaux s full join audit a using (tenant_id, id)
                order by 1, 2
            """)
        ).all()
        connexion.execute(sa.text("alter table audit force row level security"))
        connexion.execute(sa.text("alter table audit_sceaux force row level security"))
        return [(ligne.tenant_id, ligne.numero, ligne.juste) for ligne in lus]

    return en_transaction(adresses, faire)


@pytest.mark.anyio
async def test_chaque_geste_laisse_sa_trace(
    contrats: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        id = uuid7()
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            session.add(Contrat(id=id, nom="C-1", montant=Decimal(50000)))
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            await session.execute(sa.update(Contrat).values(montant=Decimal(75000), note="Vu"))
            assert await jeter(session, Contrat, id, 1)
            assert await remettre(session, Contrat, id)
            assert await jeter(session, Contrat, id, 3)
        monkeypatch.setattr(corbeille, "DUREE", timedelta(0))
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            session.add(Contrat(id=(autre := uuid7()), nom="C-2"))
            await session.flush()
            assert await jeter(session, Contrat, autre, 1)
        lignes = await lire_chez(base, acme)

    assert [(ligne["geste"], ligne["nom"]) for ligne in lignes[:6]] == [
        ("ajoute", "C-1"),
        ("modifie", "C-1"),
        ("supprime", "C-1"),
        ("remis", "C-1"),
        ("supprime", "C-1"),
        ("ajoute", "C-2"),
    ]
    assert ("efface", "C-1") in [(ligne["geste"], ligne["nom"]) for ligne in lignes]
    ajout, change = lignes[:2]
    assert (ajout["avant"], ajout["apres"]) == (None, {"nom": "C-1", "montant": 50000.00})
    assert (change["avant"], change["apres"]) == (
        {"montant": 50000.00},
        {"montant": 75000.00, "note": "Vu"},
    )
    assert all(recente(ligne["le"]) and ligne["fait"] is None for ligne in lignes)
    assert {ligne["element"] for ligne in lignes} == {id, autre}
    # L'effacement après 30 jours n'est pas le geste de la personne qui passait ce jour-là.
    assert {ligne["auteur"] for ligne in lignes if ligne["geste"] == "efface"} == {None}
    assert {ligne["auteur"] for ligne in lignes if ligne["geste"] != "efface"} == {awa.id}


@pytest.mark.anyio
async def test_ce_qui_ne_change_rien_ne_laisse_rien(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1"))
        async with base.session(acme) as session:
            await session.execute(sa.update(Contrat).values(nom="C-1", version=2))
            await session.execute(sa.update(Contrat).values(vues=12))
        assert [ligne["geste"] for ligne in await lire_chez(base, acme)] == ["ajoute"]


@pytest.mark.anyio
async def test_un_champ_cache_ne_donne_pas_sa_valeur(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1", code="tres-secret"))
        async with base.session(acme) as session:
            await session.execute(sa.update(Contrat).values(code="autre-secret", photo=b"image"))
        ajout, change = await lire_chez(base, acme)
    assert (ajout["apres"], ajout["caches"]) == ({"nom": "C-1"}, ["code"])
    assert (change["avant"], change["apres"], change["caches"]) == (None, None, ["code", "photo"])


@pytest.mark.anyio
async def test_personne_ne_choisit_ce_qui_est_cache(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            # Un texte qui ressemble à un contenu binaire se lit ; un contenu binaire reste caché,
            # même quand la connexion l'écrit autrement.
            session.add(Contrat(nom=r"\x41", note=r"\x"))
            await session.flush()
            await session.execute(sa.text("set local bytea_output = 'escape'"))
            await session.execute(sa.update(Contrat).values(photo=b"image"))
            await session.execute(sa.update(Contrat).values(photo=None))
        ajout, *changes = await lire_chez(base, acme)
    assert (ajout["apres"], ajout["caches"]) == ({"nom": r"\x41", "note": r"\x"}, None)
    assert [(c["avant"], c["apres"], c["caches"]) for c in changes] == [(None, None, ["photo"])] * 2


@pytest.mark.anyio
async def test_un_long_texte_est_coupe(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1", note="é" * LONGUEUR))
        async with base.session(acme) as session:
            await session.execute(sa.update(Contrat).values(note="é" * (LONGUEUR + 1)))
        ligne = (await lire_chez(base, acme))[1]
    # La différence est vue sur le texte entier, puis chaque côté est coupé.
    assert ligne["avant"] == {"note": "é" * LONGUEUR}
    assert ligne["apres"] == {"note": "é" * LONGUEUR + "…"}


@pytest.mark.anyio
async def test_un_changement_qui_echoue_n_a_pas_de_trace(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:

        async def echouer() -> None:
            """Ajoute un contrat, puis échoue avant la validation.

            Raises:
                ZeroDivisionError: Toujours.
            """
            async with base.session(acme) as session:
                session.add(Contrat(nom="C-1"))
                await session.flush()
                raise ZeroDivisionError

        with pytest.raises(ZeroDivisionError):
            await echouer()
        assert await lire_chez(base, acme) == []


@pytest.mark.anyio
async def test_chaque_client_ne_voit_que_son_journal(contrats: Adresses) -> None:
    acme, globex = creer_client(contrats, "acme"), creer_client(contrats, "globex")
    async with ouverte(contrats.application) as base:
        for client, nom in ((acme, "C-1"), (globex, "G-1"), (acme, "C-2")):
            async with base.session(client) as session:
                session.add(Contrat(nom=nom))
        assert [ligne["nom"] for ligne in await lire_chez(base, acme)] == ["C-1", "C-2"]
        assert [ligne["nom"] for ligne in await lire_chez(base, globex)] == ["G-1"]
    # Chacun a sa propre suite de numéros.
    assert sorted(sceaux(contrats)) == sorted([(acme, 1, True), (acme, 2, True), (globex, 1, True)])


@pytest.mark.anyio
async def test_l_application_ne_peut_ni_changer_ni_effacer(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1"))

        async def tenter(ordre: str) -> None:
            """Joue un ordre avec le compte de l'application.

            Args:
                ordre: L'ordre SQL.
            """
            async with base.session(acme) as session:
                await session.execute(sa.text(ordre))

        for ordre in (
            "update audit set nom = 'X'",
            "delete from audit",
            "update audit_sceaux set numero = 9",
            "delete from audit_sceaux",
            "insert into audit_sceaux (id, numero, empreinte) values (gen_random_uuid(), 9, '')",
        ):
            with pytest.raises(DBAPIError, match="ne se modifie pas"):
                await tenter(ordre)
        for ordre in ("truncate audit", f"alter table {TABLE} disable trigger kora_journaliser"):
            with pytest.raises(DBAPIError):
                await tenter(ordre)
        assert len(await lire_chez(base, acme)) == 1


@pytest.mark.anyio
async def test_l_application_ne_peut_pas_mentir(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        koffi = await creer_compte(base, acme, "koffi@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            await session.execute(
                sa.text(
                    "insert into audit (id, le, auteur, source, geste, fait) values "
                    "(gen_random_uuid(), '2020-01-01', :koffi, 'x', 'fait', 'Réglée')"
                ),
                {"koffi": koffi.id},
            )
            # Se faire passer pour une migration n'évite pas la trace.
            await session.execute(sa.text(f"select set_config('{MIGRATION}', 'oui', true)"))
            session.add(Contrat(nom="C-1"))
        fait = (await lire_chez(base, acme, "x"))[0]
        assert (fait["auteur"], recente(fait["le"])) == (awa.id, True)
        assert [ligne["nom"] for ligne in await lire_chez(base, acme)] == ["C-1"]
        # Un module dit un fait ; un changement, seul un vrai changement l'écrit.
        for geste in ("ajoute", "modifie", "supprime", "remis", "efface"):
            with pytest.raises(DBAPIError, match="s'écrit tout seul"):
                async with base.session(acme) as session:
                    await session.execute(
                        sa.text(
                            "insert into audit (id, source, geste) values"
                            " (gen_random_uuid(), 'x', :geste)"
                        ),
                        {"geste": geste},
                    )


@pytest.mark.anyio
async def test_se_dire_en_migration_ne_cache_rien(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    en_migration = sa.text(f"select set_config('{MIGRATION}', 'oui', true)")
    async with ouverte(contrats.application) as base:
        role = await creer_role(base, acme, "Comptable", "roles.gerer")
        await ajouter_un_contrat(base, acme, "C-1")
        async with base.session(acme) as session:
            await session.execute(en_migration)
            # Ses droits partent avec lui, par une cascade que PostgreSQL fait au nom du
            # propriétaire de la table.
            await session.execute(sa.text("delete from roles where id = :id"), {"id": role})
        droits = await lire_chez(base, acme, "droits_des_roles")
        assert [ligne["geste"] for ligne in droits] == ["ajoute", "supprime"]

        neuf = uuid7()
        async with base.session(acme) as session:
            await session.execute(en_migration)
            await session.execute(
                sa.text(f"update {TABLE} set ajoute_le = '2020-01-01', id = :neuf"),  # noqa: S608
                {"neuf": neuf},
            )
            contrat = (await session.scalars(sa.select(Contrat))).one()
            assert contrat.ajoute_le is not None
            assert recente(contrat.ajoute_le)
        ajout, change = await lire_chez(base, acme)
        assert change["avant"] == {"id": str(ajout["element"])}
        assert change["apres"] == {"id": str(neuf)}


@pytest.mark.anyio
async def test_une_table_temporaire_ne_trompe_pas_la_base(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    executer(contrats, TEMPORAIRES.format("grant", "to"))
    # Sans « Base », qui refuse un tel compte.
    moteur = migrer.ouvrir(contrats.application)
    ajout = f"insert into {TABLE} (id, nom, vues) values (gen_random_uuid(), 'C-1', 0)"  # noqa: S608
    # Elle dit que tout appartient au compte de l'application.
    leurre = (
        "create temporary table pg_class as select oid,"
        " current_user::regrole::oid as relowner from pg_catalog.pg_class"
    )
    try:
        for ordre in ("delete from audit", "update audit set nom = 'faux'"):
            async with moteur.connect() as connexion:
                await connexion.execute(sa.text(f"select set_config('{REGLAGE}', '{acme}', true)"))
                await connexion.execute(sa.text(ajout))
                await connexion.execute(sa.text(leurre))
                with pytest.raises(DBAPIError, match="ne se modifie pas"):
                    await connexion.execute(sa.text(ordre))
    finally:
        executer(contrats, TEMPORAIRES.format("revoke", "from"))


@pytest.mark.anyio
async def test_une_retouche_dans_la_base_se_voit(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        for rang in range(4):
            async with base.session(acme) as session:
                session.add(Contrat(nom=f"C-{rang}", montant=Decimal(rang)))
    assert sceaux(contrats) == [(acme, numero, True) for numero in (1, 2, 3, 4)]

    sans_regle = "alter table audit no force row level security"
    executer(contrats, sans_regle, "update audit set nom = 'faux' where nom = 'C-1'")
    assert [juste for *_, juste in sceaux(contrats)] == [True, False, True, True]
    executer(contrats, sans_regle, "update audit set nom = 'C-1' where nom = 'faux'")
    assert [juste for *_, juste in sceaux(contrats)] == [True] * 4
    executer(contrats, sans_regle, "delete from audit where nom = 'C-2'")
    assert [juste for *_, juste in sceaux(contrats)] == [True, True, False, True]
    # Son sceau retiré aussi, il reste un trou, et la suivante n'est plus juste.
    executer(
        contrats,
        "alter table audit_sceaux no force row level security",
        "delete from audit_sceaux where numero = 3",
    )
    assert sceaux(contrats) == [(acme, 1, True), (acme, 2, True), (acme, 4, False)]


@pytest.mark.anyio
async def test_une_ligne_ajoutee_dans_la_base_se_voit(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        await ajouter_un_contrat(base, acme, "C-1")
    executer(
        contrats,
        "alter table audit disable trigger user",
        f"select set_config('{REGLAGE}', '{acme}', true)",
        "insert into audit (id, le, source, geste)"
        " values (gen_random_uuid(), now(), 'x', 'efface')",
        "alter table audit enable trigger user",
    )
    assert sceaux(contrats) == [(acme, 0, False), (acme, 1, True)]


@pytest.mark.anyio
async def test_une_transaction_est_scellee_dans_l_ordre(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            await session.execute(
                sa.text(
                    f"insert into {TABLE} (id, nom, vues)"  # noqa: S608
                    " select gen_random_uuid(), n, 0 from generate_series(1, 300) n"
                )
            )
            # Scellées en deux fois : un point de reprise, puis la validation.
            await session.execute(sa.text("set constraints all immediate"))
            await session.execute(sa.text("set constraints all deferred"))
            async with session.begin_nested():
                session.add(Contrat(nom="301"))
            await session.execute(sa.update(Contrat).values(note="lue"))
        async with base.session(acme) as session:
            ordre = await session.scalar(
                sa.text(
                    "select bool_and(numero = rang) from (select s.numero, row_number() over"
                    " (order by a.le, a.id) as rang from audit a join audit_sceaux s"
                    " using (tenant_id, id)) t"
                )
            )
    assert ordre is True
    assert sceaux(contrats) == [(acme, numero, True) for numero in range(1, 603)]


@pytest.mark.anyio
async def test_deux_personnes_en_meme_temps_ne_se_bloquent_pas(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    ids = [uuid7(), uuid7()]
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add_all(Contrat(id=id, nom=str(rang)) for rang, id in enumerate(ids))
        chacune = asyncio.Barrier(2)

        async def changer(mien: UUID, nom: str) -> None:
            """Change un contrat pendant que l'autre personne change le sien.

            Args:
                mien: Le contrat.
                nom: Son nouveau nom.
            """
            async with base.session(acme) as session:
                await session.execute(sa.update(Contrat).where(Contrat.id == mien).values(nom=nom))
                # Les deux ont une trace en attente quand la première valide.
                await chacune.wait()

        async with asyncio.timeout(10):
            await asyncio.gather(changer(ids[0], "a"), changer(ids[1], "b"))
            await asyncio.gather(*(ajouter_un_contrat(base, acme, str(rang)) for rang in range(20)))
    assert sceaux(contrats) == [(acme, numero, True) for numero in range(1, 25)]


async def ajouter_un_contrat(base: Base, client: UUID, nom: str) -> None:
    """Ajoute un contrat dans sa propre transaction.

    Args:
        base: La base ouverte.
        client: Le client.
        nom: Son nom.
    """
    async with base.session(client) as session:
        session.add(Contrat(nom=nom))


@pytest.mark.anyio
async def test_une_migration_ne_passe_pas_pour_une_personne(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1"))
        executer(
            contrats,
            f"alter table {TABLE} no force row level security",
            f"select set_config('{MIGRATION}', 'oui', true)",
            f"update {TABLE} set nom = 'C-01'",  # noqa: S608
            f"alter table {TABLE} force row level security",
        )
        assert [ligne["geste"] for ligne in await lire_chez(base, acme)] == ["ajoute"]


@pytest.mark.anyio
async def test_une_correction_a_la_main_laisse_une_trace(contrats: Adresses) -> None:
    acme, globex = creer_client(contrats, "acme"), creer_client(contrats, "globex")
    async with ouverte(contrats.application) as base:
        for client in (acme, globex):
            async with base.session(client) as session:
                session.add(Contrat(nom="C-1"))
        # Comme un superutilisateur : il voit les deux clients, et n'en a choisi aucun.
        tables = (TABLE, "audit")
        executer(
            contrats,
            *(f"alter table {table} no force row level security" for table in tables),
            f"update {TABLE} set nom = 'C-01'",  # noqa: S608
            "set constraints all immediate",
            *(f"alter table {table} force row level security" for table in tables),
        )
        for client in (acme, globex):
            assert (await lire_chez(base, client))[1]["apres"] == {"nom": "C-01"}
    assert all(juste for *_, juste in sceaux(contrats))
    assert len(sceaux(contrats)) == 4


@pytest.mark.anyio
async def test_un_champ_ajoute_plus_tard_est_suivi(contrats: Adresses) -> None:
    acme = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(acme) as session:
            session.add(Contrat(nom="C-1"))
        jouer(contrats, lambda: op.add_column(TABLE, sa.Column("lieu", sa.Text)))
        async with base.session(acme) as session:
            await session.execute(sa.text(f"update {TABLE} set lieu = 'Bouaké'"))  # noqa: S608
        assert (await lire_chez(base, acme))[1]["apres"] == {"lieu": "Bouaké"}


@pytest.mark.anyio
async def test_les_comptes_et_les_droits_sont_suivis_sans_secret(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        role = await creer_role(base, acme, "Comptable", "roles.gerer")
        async with base.session(acme) as session:
            await session.execute(
                sa.text(
                    "update comptes set mot_de_passe = 'empreinte-1', secret_du_code = 'graine-1',"
                    " secret_propose = 'graine-2', dernier_pas = 7, actif = false"
                )
            )
            await donner_les_roles(session, awa, [role])
        ajout, change = await lire_chez(base, acme, "comptes")
        assert (ajout["nom"], ajout["element"]) == ("awa", awa.id)
        assert change["caches"] == ["mot_de_passe", "secret_du_code"]
        assert change["apres"] == {"actif": False}
        # Dans l'histoire de la personne : un rôle retiré, un autre donné.
        donne, retire, premier = reversed(await lire_chez(base, acme, "roles_des_comptes"))
        assert {ligne["element"] for ligne in (donne, retire, premier)} == {awa.id}
        assert (premier["geste"], premier["nom"]) == ("ajoute", "membre")
        assert (retire["geste"], retire["nom"]) == ("supprime", "membre")
        assert (donne["geste"], donne["nom"]) == ("ajoute", role)
        assert donne["apres"] == {"compte_id": str(awa.id), "role_id": role}
        droit = (await lire_chez(base, acme, "droits_des_roles"))[0]
        # Dans l'histoire du rôle, et non dans la sienne.
        assert (droit["nom"], droit["element"]) == ("roles.gerer", UUID(role))
        async with base.session(acme) as session:
            tout = await session.scalar(sa.text("select string_agg(a::text, ' ') from audit a"))
        assert tout is not None
        assert "empreinte-1" not in tout
        assert "graine" not in tout


def test_toute_table_laisse_une_trace_ou_dit_pourquoi(base_a_jour: Adresses) -> None:
    oubliees = en_transaction(base_a_jour, tables_sans_trace)
    assert oubliees == [], (
        f"Leurs changements ne laissent aucune trace : {', '.join(oubliees)}. Dans une migration,"
        " appelez « tenir_le_journal », ou « sans_journal » avec la raison (app/base/audit.py)."
    )


def test_une_table_oubliee_se_voit(contrats: Adresses) -> None:
    def oubliee(table: str) -> bool:
        """Dit si une table est parmi celles qui ne laissent aucune trace.

        Args:
            table: Nom de la table.

        Returns:
            Vrai si elle y est.
        """
        return table in en_transaction(contrats, tables_sans_trace)

    jouer(contrats, lambda: creer_table_du_client("oubliee"))
    assert oubliee("oubliee")
    assert not oubliee(TABLE)
    jouer(contrats, lambda: sans_journal("oubliee", "l'heure qu'il est"))
    assert not oubliee("oubliee")
    executer(contrats, f"alter table {TABLE} disable trigger kora_journaliser")
    assert oubliee(TABLE)
    executer(contrats, f"alter table {TABLE} enable trigger kora_journaliser")
    jouer(contrats, lambda: ne_plus_tenir_le_journal(TABLE))
    assert oubliee(TABLE)


def creer_des_mesures() -> None:
    """Crée une table dont les colonnes ont des types moins courants."""
    creer_table_du_client(
        "mesures",
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("version", sa.Text),
        sa.Column("taux", sa.Double),
        sa.Column("photo", sa.LargeBinary),
        sa.Column("pieces", sa.ARRAY(sa.LargeBinary)),
        sa.Column("remarques", sa.ARRAY(sa.Text)),
    )
    tenir_le_journal("mesures", nom="nom")


@pytest.mark.anyio
async def test_chaque_type_est_garde_comme_il_faut(base_a_jour: Adresses) -> None:
    jouer(base_a_jour, creer_des_mesures)
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:

        async def faire(ordre: str) -> None:
            """Joue un ordre dans sa propre transaction.

            Args:
                ordre: L'ordre SQL.
            """
            async with base.session(acme) as session:
                # Une comparaison arrondie laisserait passer un petit changement.
                await session.execute(sa.text("set local extra_float_digits = -15"))
                await session.execute(sa.text(ordre))

        await faire(
            "insert into mesures (id, nom, version, taux, pieces, remarques) values"  # noqa: S608
            f" (gen_random_uuid(), 'M-1', 'a', 0.1, array['secret'::bytea],"
            f" array[repeat('é', {LONGUEUR * 2})])"
        )
        await faire("update mesures set version = 'b', taux = 0.12")
        # Trop grand pour être écrit en texte : le journal ne doit pas l'essayer.
        await faire("update mesures set photo = convert_to(repeat('x', 140000000), 'UTF8')")
        await faire("update mesures set nom = 'M-2'")
        ajout, version, photo, nom = await lire_chez(base, acme, "mesures")
    assert ajout["caches"] == ["pieces"]
    remarques = ajout["apres"]["remarques"]
    assert (len(remarques), remarques[-1]) == (LONGUEUR + 1, "…")
    assert (version["avant"], version["apres"]) == (
        {"version": "a", "taux": 0.1},
        {"version": "b", "taux": 0.12},
    )
    assert (photo["avant"], photo["apres"], photo["caches"]) == (None, None, ["photo"])
    assert (nom["apres"], nom["caches"]) == ({"nom": "M-2"}, None)


@pytest.mark.parametrize(
    ("reglages", "phrase"),
    [
        ({"nom": "code", "caches": ["code"]}, "« code » est cachée, et nommerait"),
        ({"nom": "photo"}, "« photo » est cachée, et nommerait"),
        ({"nom": "nom", "element": "code"}, "« code » ne désigne pas un élément"),
    ],
)
def test_un_reglage_qui_montrerait_un_secret_est_refuse(
    contrats: Adresses, reglages: dict[str, Any], phrase: str
) -> None:
    with pytest.raises(ValueError, match=phrase):
        jouer(contrats, lambda: tenir_le_journal(TABLE, **reglages))


@pytest.mark.parametrize(("nom", "cache"), [("titre", "code"), ("nom", "kode")])
def test_une_colonne_mal_ecrite_est_refusee(contrats: Adresses, nom: str, cache: str) -> None:
    # Sans ce refus, la valeur à cacher serait écrite dans le journal, et rien ne le dirait.
    with pytest.raises(ValueError, match=r"n'a pas de colonne « (titre|kode) »"):
        jouer(contrats, lambda: tenir_le_journal(TABLE, nom=nom, caches=(cache,)))


def test_une_colonne_renommee_se_voit(contrats: Adresses) -> None:
    jouer(contrats, lambda: op.alter_column(TABLE, "code", new_column_name="cle"))
    assert f"{TABLE}.code" in en_transaction(contrats, colonnes_a_revoir)


def test_une_colonne_binaire_ajoutee_plus_tard_se_voit(contrats: Adresses) -> None:
    jouer(contrats, lambda: op.add_column(TABLE, sa.Column("scan", sa.LargeBinary)))
    assert f"{TABLE}.scan" in en_transaction(contrats, colonnes_a_revoir)


def test_le_journal_connait_les_colonnes_a_cacher(base_a_jour: Adresses) -> None:
    a_revoir = en_transaction(base_a_jour, colonnes_a_revoir)
    assert a_revoir == [], (
        f"Colonnes renommées, retirées, ou binaires et ajoutées depuis : {', '.join(a_revoir)}."
        " Leur valeur pourrait entrer dans le journal. Une colonne se renomme avec"
        " « renommer_une_colonne ». Sinon, dans une migration, appelez"
        " « ne_plus_tenir_le_journal », puis « tenir_le_journal » avec les noms d'aujourd'hui."
    )


@pytest.mark.anyio
async def test_un_module_note_un_fait(contrats: Adresses) -> None:
    client = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        awa = await creer_compte(base, client, "awa@exemple.ci")
        async with base.session(client) as session:
            await agir_pour(session, awa.id)
            contrat = Contrat(nom="C-1")
            session.add(contrat)
            # Pas encore enregistré : son ajout doit quand même venir avant le fait.
            await noter(session, "  Envoyé par courriel ", contrat)
        ajout, envoi = await lire_chez(base, client)
        assert fait(ajout) == ("ajoute", contrat.id, "C-1", None)
        assert fait(envoi) == ("fait", contrat.id, "C-1", "Envoyé par courriel")
        assert (envoi["auteur"], envoi["avant"], envoi["apres"]) == (awa.id, None, None)
        assert recente(envoi["le"])

        # Un fait trop long est coupé, et une demande qui échoue n'a rien fait.
        async with base.session(client) as session:
            contrat = await session.get_one(Contrat, (client, contrat.id))
            await noter(session, "é" * (LONGUEUR + 1), contrat)
        with pytest.raises(DBAPIError):
            await envoyer_puis_echouer(base, client, contrat.id)
        assert [ligne["fait"] for ligne in await lire_chez(base, client)][2:] == ["é" * LONGUEUR]
    assert all(juste for _, _, juste in sceaux(contrats))


async def envoyer_puis_echouer(base: Base, client: UUID, contrat: UUID) -> None:
    """Note un envoi dans une demande qui échoue ensuite.

    Args:
        base: La base ouverte.
        client: Le client.
        contrat: Le contrat envoyé.
    """
    async with base.session(client) as session:
        await noter(session, "Envoyé deux fois", await session.get_one(Contrat, (client, contrat)))
        await session.execute(sa.text("select 1 / 0"))


@pytest.mark.anyio
async def test_un_fait_entre_dans_l_histoire_de_son_element(contrats: Adresses) -> None:
    client = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        role = UUID(await creer_role(base, client, "Caisse", "factures.lire"))
        async with base.session(client) as session:
            droit = (await session.scalars(sa.select(DroitDuRole))).one()
            await noter(session, "Droit expliqué", droit)
        assert fait((await lire_chez(base, client, "droits_des_roles"))[-1]) == (
            "fait",
            role,
            "factures.lire",
            "Droit expliqué",
        )


@pytest.mark.anyio
async def test_un_fait_qui_n_irait_nulle_part_est_refuse(contrats: Adresses) -> None:
    client = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(client) as session:
            contrat = Contrat(nom="C-1")
            session.add(contrat)
            with pytest.raises(ValueError, match="vide"):
                await noter(session, " ", contrat)
        jouer(contrats, lambda: ne_plus_tenir_le_journal(TABLE))
        with pytest.raises(ValueError, match=f"« {TABLE} » ne tient pas de journal"):
            async with base.session(client) as session:
                await noter(session, "Envoyé", await session.get_one(Contrat, (client, contrat.id)))


@pytest.mark.anyio
async def test_un_montant_relu_reste_juste(contrats: Adresses) -> None:
    client = creer_client(contrats, "acme")
    async with ouverte(contrats.application) as base:
        async with base.session(client) as session:
            session.add(Contrat(nom="C-1", montant=Decimal("999999999999.99")))
        async with base.session(client) as session:
            trace = (await session.scalars(sa.select(Trace).where(Trace.source == TABLE))).one()
            assert trace.avant is None
            assert trace.apres is not None
            assert trace.apres["montant"] == Decimal("999999999999.99")
            assert isinstance(trace.apres["montant"], Decimal)
