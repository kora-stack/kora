"""Une table reliée à elle-même : un employé a un responsable, qui est aussi un employé.

Personne n'est son propre responsable, même en passant par d'autres. Si Awa dépend de Koffi, Koffi
ne peut pas dépendre d'Awa : sans cette règle, personne ne serait tout en haut, et une page qui
remonte de l'un à l'autre ne s'arrêterait jamais.

C'est PostgreSQL qui refuse. Il regarde tous les éléments du client, même ceux que la personne n'a
pas le droit de voir. L'application contrôle avant lui, pour nommer les deux éléments de la saisie,
et jamais un autre. Un élément de la corbeille ne compte pas ; le remettre contrôle de nouveau.

Example:
    La migration relie la table, puis interdit les boucles::

        relier("salaries", "responsable", "salaries")
        interdire_les_boucles("salaries", "responsable")

    et « modifier », dans « depot.py », contrôle avant d'enregistrer::

        await refuser_une_boucle(session, LigneSalarie.responsable, id, saisie.responsable, nommer)
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.base.liens import NON_VISIBLE, Nommer
from app.base.portees import sans_limite
from app.base.tables import CHEMIN, LIMITES, SANS_LIMITE, citer, nommer_une_regle, texte_sql
from app.base.unicite import DejaPrisError
from app.saisie import SaisieRefuseeError

BOUCLE = "KO424"
"""Code de l'erreur que lève PostgreSQL. Elle nomme la table et la colonne, et aucun élément."""

SOI_MEME = "Un élément ne peut pas se désigner lui-même. Choisissez-en un autre."
"""Montré sous le champ quand la personne choisit l'élément qu'elle est en train de changer."""

EN_ROND = (
    "Cet élément dépendrait de lui-même, en passant par d'autres. Changez d'abord l'un d'eux, "
    "puis recommencez."
)
"""Ce que dit le refus de la base : deux personnes ont enregistré ensemble, ou un élément sort de la
corbeille. Il ne nomme personne : l'élément en cause n'est peut-être pas visible."""

# Un changement prend un verrou sur toute la hiérarchie du client : « Awa dépend de Koffi » et
# « Koffi dépend d'Awa », enregistrés à la même seconde, passent alors l'un après l'autre. Un ajout
# n'en prend pas : personne d'autre ne peut encore désigner ce qui n'est pas enregistré.
#
# Les limites de la personne s'élargissent le temps de regarder, et reviennent avant tout refus. Une
# erreur entre les deux les rend aussi : ce réglage suit la transaction, et ses points de reprise.
_VERIFIER = f"""
create or replace function public.kora_boucle() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    limites constant text := current_setting('{LIMITES}', true);
    designe constant uuid := to_jsonb(new) ->> tg_argv[1];
    boucle boolean;
begin
    if current_setting('transaction_isolation') <> 'read committed' then
        -- Un autre travail validé pendant celui-ci y resterait caché, et le tour passerait.
        raise exception 'la règle des boucles se contrôle en « read committed »'
            using errcode = 'feature_not_supported';
    end if;
    if tg_op = 'UPDATE' then
        if to_jsonb(old) ->> tg_argv[1] = designe::text and to_jsonb(old) ->> 'supprime_le' is null
        then
            return null;
        end if;
        perform pg_advisory_xact_lock(hashtext('kora_boucle ' || tg_name || ' ' || new.tenant_id));
    elsif designe <> new.id then
        -- Neuf : un autre ne le désigne déjà que s'ils sont écrits d'un seul ordre.
        perform set_config('{LIMITES}', '{SANS_LIMITE}', true);
        execute format('select not exists (select from public.%1$I e where e.tenant_id = $1
            and e.%2$I = $2)', tg_argv[0], tg_argv[1]) into boucle using new.tenant_id, new.id;
        perform set_config('{LIMITES}', coalesce(limites, ''), true);
        if boucle then
            return null;
        end if;
    end if;
    perform set_config('{LIMITES}', '{SANS_LIMITE}', true);
    -- « lateral » et « offset 0 » : chaque étage se lit par sa clé. Sans statistiques, juste après
    -- un import, PostgreSQL relirait sinon toute la table à chacun.
    execute format('with recursive monte(id) as (
            select $1
            union select plus.haut from monte m cross join lateral (
                select e.%2$I as haut from public.%1$I e where e.id = m.id
                    and e.tenant_id = $2 and e.supprime_le is null and e.%2$I is not null offset 0
            ) plus
        ) select exists (select from monte where id = $3)', tg_argv[0], tg_argv[1])
    into boucle using designe, new.tenant_id, new.id;
    perform set_config('{LIMITES}', coalesce(limites, ''), true);
    if boucle then
        raise exception 'élément qui dépendrait de lui-même' using errcode = '{BOUCLE}',
            table = tg_argv[0], column = tg_argv[1], constraint = tg_name;
    end if;
    return null;
end
$$
"""  # noqa: S608


def nom_de_la_boucle(table: str, champ: str) -> str:
    """Nomme la règle d'une table reliée à elle-même.

    Args:
        table: Nom de la table.
        champ: La colonne qui désigne une autre ligne de cette table.

    Returns:
        Le nom du déclencheur.
    """
    return nommer_une_regle([table, champ], "boucle")


def interdire_les_boucles(table: str, champ: str) -> None:
    """Interdit qu'un élément dépende de lui-même, comme un employé de celui qu'il dirige.

    À appeler dans une migration, après « relier » et « ajouter_une_corbeille ».

    Args:
        table: Nom de la table, reliée à elle-même.
        champ: La colonne du lien, qui peut rester vide.

    Raises:
        RuntimeError: Des éléments déjà enregistrés tournent en rond. Rien n'est changé :
            corrigez-les, puis recommencez.

    Example:
        Un responsable, ajouté à des salariés déjà enregistrés::

            def upgrade() -> None:
                op.add_column("salaries", sa.Column("responsable", sa.Uuid))
                relier("salaries", "responsable", "salaries")
                interdire_les_boucles("salaries", "responsable")


            def downgrade() -> None:
                permettre_les_boucles("salaries", "responsable")
                op.drop_column("salaries", "responsable")
    """
    nom, lien = citer(table), citer(champ)
    # On descend depuis ceux qui sont tout en haut : ce que l'on n'atteint pas tourne en rond. Une
    # migration voit tous les clients (app/migrations/env.py).
    perdus = op.get_bind().scalar(
        sa.text(
            "with recursive la as "  # noqa: S608
            f"(select tenant_id, id, {lien} as vers from {nom} where supprime_le is null), "
            "sain(tenant_id, id) as (select tenant_id, id from la where vers is null or not exists "
            "(select from la h where h.tenant_id = la.tenant_id and h.id = la.vers) "
            "union all select la.tenant_id, la.id from la join sain s "
            "on la.tenant_id = s.tenant_id and la.vers = s.id) "
            "select (select count(*) from la) - (select count(*) from sain)"
        )
    )
    if perdus:
        raise RuntimeError(
            f"« {table} » : des éléments dépendent d'eux-mêmes par « {champ} », en passant ou non "
            f"par d'autres. À regarder : {perdus}. Corrigez-les d'abord : voir « kora docs "
            "modules#une-table-reliee-a-elle-meme »."
        )
    _poser(table, champ)


def _poser(table: str, champ: str) -> None:
    """Crée le déclencheur.

    Args:
        table: Nom de la table.
        champ: La colonne du lien.
    """
    # Créée ici, comme « kora_suivre » : à jour quel que soit le numéro de la migration.
    op.execute(_VERIFIER)
    op.execute("revoke execute on function public.kora_boucle() from public")
    op.execute(
        f"create trigger {citer(nom_de_la_boucle(table, champ))} after insert or update of "
        f"{citer(champ)}, supprime_le on {citer(table)} for each row "
        f"when (new.{citer(champ)} is not null and new.supprime_le is null) "
        f"execute function public.kora_boucle({texte_sql(table)}, {texte_sql(champ)})"
    )


def permettre_les_boucles(table: str, champ: str) -> None:
    """Défait « interdire_les_boucles ». À appeler avant de retirer la colonne.

    Args:
        table: Nom de la table.
        champ: La colonne du lien.
    """
    op.execute(f"drop trigger {citer(nom_de_la_boucle(table, champ))} on {citer(table)}")


def renommer_dans_les_boucles(table: str, ancien: str, nouveau: str) -> None:
    """Suit une colonne renommée : la règle garde son nom en texte.

    « renommer_une_colonne » (app/base/renommage.py) l'appelle.

    Args:
        table: Nom de la table, où la colonne a déjà son nouveau nom.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
    """
    regle = nom_de_la_boucle(table, ancien)
    connue = op.get_bind().scalar(
        sa.text(
            "select true from pg_trigger where tgrelid = to_regclass(:table) and tgname = :regle"
        ),
        {"table": citer(table), "regle": regle},
    )
    if connue:
        permettre_les_boucles(table, ancien)
        _poser(table, nouveau)


async def refuser_une_boucle(
    session: AsyncSession,
    champ: InstrumentedAttribute[Any],
    id: UUID,
    designe: UUID | None,
    nommer: Nommer,
) -> None:
    """Refuse un lien qui ferait dépendre un élément de lui-même, et nomme les deux.

    La base refuse aussi, sans les nommer. À appeler avant d'enregistrer un changement ; un ajout
    n'en a pas besoin, car rien ne désigne encore l'élément.

    Args:
        session: Session de la base.
        champ: La colonne du lien, comme « LigneSalarie.responsable ».
        id: L'élément que la personne change.
        designe: Celui qu'elle choisit, ou None.
        nommer: « nommer » de « depot.py ».

    Raises:
        SaisieRefuseeError: Il se désigne lui-même, ou celui qu'il désigne dépend déjà de lui.
    """
    if designe is None:
        return
    if designe == id:
        raise SaisieRefuseeError({champ.key: SOI_MEME})
    table = champ.class_.__table__
    monte = sa.select(sa.literal(designe, sa.Uuid).label("id")).cte("monte", recursive=True)
    # Chaque étage se lit par sa clé : voir « _VERIFIER ».
    plus = (
        sa.select(table.c[champ.key].label("haut"))
        .where(table.c.id == monte.c.id, table.c[champ.key].is_not(None))
        .offset(0)
        .lateral("plus")
    )
    monte = monte.union(sa.select(plus.c.haut).select_from(monte.join(plus, sa.true())))
    # Un collègue que la personne ne voit pas compte aussi. Rien de ce qui est lu ici ne se montre.
    async with sans_limite(session):
        boucle = await session.scalar(sa.select(sa.exists().where(monte.c.id == id)))
    if boucle:
        noms = await nommer(session, [id, designe])
        lui, elle = (noms.get(cle, NON_VISIBLE) for cle in (designe, id))
        phrase = f"« {lui} » dépend déjà de « {elle} ». Choisissez-en un autre."
        # Le journal, lui, ne nomme personne.
        raise SaisieRefuseeError({champ.key: phrase}, {champ.key: EN_ROND})


def refus_de_la_boucle(erreur: SQLAlchemyError) -> DejaPrisError | None:
    """Reconnaît le refus d'une règle créée par « interdire_les_boucles ».

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, sous le champ du lien, ou None si l'erreur dit autre chose.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != BOUCLE:
        return None
    table, champ = (str(getattr(origine, nom, "")) for nom in ("table_name", "column_name"))
    return DejaPrisError(table, champ, EN_ROND, EN_ROND)
