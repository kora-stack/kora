"""Numéros donnés tout seuls : la fiche 2026-0042 d'un garage.

PostgreSQL les donne, dans la transaction qui ajoute l'élément. La page, l'API, l'import Excel et un
travail de nuit passent donc tous par la même suite, sans y penser. Deux personnes qui enregistrent
au même instant attendent leur tour : le second numéro suit le premier. Un ajout refusé ne consomme
rien.

Chaque client a sa suite, dans la table « compteurs ». Elle n'avance que vers l'avant : le numéro
d'un élément supprimé ne sert plus jamais.
"""

import re
from typing import Final

import sqlalchemy as sa
from alembic import op
from sqlalchemy.ext.asyncio import AsyncConnection

from app import horloge
from app.base.audit import sans_journal
from app.base.tables import (
    CHEMIN,
    EN_MIGRATION,
    JOUR,
    MIGRATION,
    citer,
    creer_table_du_client,
    index_unique,
    texte_sql,
)

COMPTEURS: Final = "compteurs"
"""Table qui garde le dernier numéro donné par chaque suite."""

ANNEE: Final = "AAAA"
"""Dans un modèle, la place de l'année."""

# Les zéros d'abord : ceux de « 2026 » ne sont pas à remplacer.
_ECRIRE = f"""
create or replace function public.kora_numero(modele text, annee text, rang bigint) returns text
language sql immutable {CHEMIN}
as $$
    select replace(
        regexp_replace(
            modele,
            '0+',
            lpad(
                rang::text,
                greatest(length(rang::text), length(substring(modele from '0+'))),
                '0'
            )
        ),
        '{ANNEE}',
        annee
    )
$$
"""  # noqa: S608

# « on conflict do update » garde la ligne du compteur jusqu'à la fin de la transaction : la
# suivante attend, puis lit la valeur enregistrée. C'est ce qui interdit deux numéros égaux.
#
# Une migration et la remise d'un client remettent des lignes qui ont déjà leur numéro : il reste.
# La suite n'avance pas ligne par ligne : « avancer_la_suite » et « avancer_les_compteurs » le font.
_NUMEROTER = f"""
create or replace function public.kora_numeroter() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    champ constant text := tg_argv[0];
    modele constant text := tg_argv[1];
    annee text;
    rang bigint;
begin
    if current_setting('{MIGRATION}', true) = 'oui' then
        if {EN_MIGRATION} and to_jsonb(new) ->> champ is not null then
            return new;
        end if;
    end if;
    if tg_op = 'UPDATE' then
        return jsonb_populate_record(new, jsonb_build_object(champ, to_jsonb(old) -> champ));
    end if;
    annee := to_char(
        coalesce(
            nullif(current_setting('{JOUR}', true), '')::date,
            (now() at time zone 'UTC')::date
        ),
        'FMYYYY'
    );
    insert into public.{COMPTEURS} as c (tenant_id, id, nom_table, champ, periode, dernier)
    values (
        new.tenant_id,
        gen_random_uuid(),
        tg_table_name,
        champ,
        case when strpos(modele, '{ANNEE}') > 0 then annee else '' end,
        1
    )
    on conflict on constraint compteurs_une_suite do update set dernier = c.dernier + 1
    returning c.dernier into rang;
    return jsonb_populate_record(
        new, jsonb_build_object(champ, public.kora_numero(modele, annee, rang))
    );
end
$$
"""  # noqa: S608


def creer_les_compteurs() -> None:
    """Crée la table des suites et les fonctions qui donnent les numéros.

    À n'appeler que dans la migration du socle.
    """
    creer_table_du_client(
        COMPTEURS,
        sa.Column("nom_table", sa.Text, nullable=False),
        sa.Column("champ", sa.Text, nullable=False),
        # L'année, ou rien pour une suite qui ne recommence jamais.
        sa.Column("periode", sa.Text, nullable=False),
        sa.Column("dernier", sa.BigInteger, nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "nom_table", "champ", "periode", name="compteurs_une_suite"
        ),
    )
    # Une migration du même lancement peut déjà numéroter : elle doit y écrire pour chaque client.
    # « app/migrations/env.py » impose la règle à toutes les tables quand il a fini.
    op.execute(f"alter table {COMPTEURS} no force row level security")
    sans_journal(COMPTEURS, "l'élément ajouté porte son numéro, et son ajout est noté")
    op.execute(_ECRIRE)
    op.execute(_NUMEROTER)


def retirer_les_compteurs() -> None:
    """Défait « creer_les_compteurs ». Plus aucune table ne doit donner de numéro."""
    op.execute("drop function public.kora_numeroter()")
    op.execute("drop function public.kora_numero(text, text, bigint)")
    op.drop_table(COMPTEURS)


def numeroter(table: str, colonne: str, modele: str) -> None:
    """Fait donner par PostgreSQL le numéro de chaque élément, comme « 2026-0042 ».

    À appeler dans une migration, après « suivre_les_changements ». La colonne existe déjà. Les
    éléments qui n'y ont rien reçoivent leur numéro, du plus ancien au plus récent. L'année est
    celle de leur ajout ; à défaut de date, celle d'aujourd'hui. Les autres gardent le leur, et la
    suite continue après le plus grand.

    Personne n'écrit ensuite cette colonne : la base remplace ce qu'une requête y met. Un élément
    supprimé garde son numéro, et le retrouve s'il est remis.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne, un texte.
        modele: Forme du numéro. Les zéros sont la place du nombre, « AAAA » celle de l'année :
            « AAAA-0000 » donne « 2026-0042 », et recommence à 1 chaque année. Sans « AAAA », la
            suite ne recommence jamais. Après 9999 vient 10000.

    Example:
        Sur les fiches d'un garage::

            def upgrade() -> None:
                op.add_column("fiches", sa.Column("numero", sa.Text))
                numeroter("fiches", "numero", "AAAA-0000")


            def downgrade() -> None:
                ne_plus_numeroter("fiches", "numero")
                op.drop_column("fiches", "numero")
    """
    avancer_la_suite(table, colonne, modele)
    nom, champ = citer(table), citer(colonne)
    # Une migration voit tous les clients (app/migrations/env.py) : chacun a sa suite.
    op.get_bind().execute(
        sa.text(f"""
            with datees as (
                select tenant_id, id, ajoute_le, to_char(
                    coalesce(ajoute_le, :maintenant) at time zone :fuseau, 'FMYYYY'
                ) as annee
                from {nom} where {champ} is null
            ), rangees as (
                select tenant_id, id, annee, periode, row_number() over (
                    partition by tenant_id, periode order by ajoute_le nulls first, id
                ) as rang
                from datees, lateral (
                    select case when strpos(:modele, '{ANNEE}') > 0 then annee else '' end
                ) p (periode)
            )
            update {nom} t set {champ} = public.kora_numero(
                :modele, r.annee, r.rang + coalesce(c.dernier, 0)
            )
            from rangees r left join public.{COMPTEURS} c
                on c.tenant_id = r.tenant_id and c.periode = r.periode
                and c.nom_table = :table and c.champ = :colonne
            where t.tenant_id = r.tenant_id and t.id = r.id
        """).bindparams(  # noqa: S608
            sa.bindparam("modele", type_=sa.Text),
            sa.bindparam("fuseau", type_=sa.Text),
            sa.bindparam("table", type_=sa.Text),
            sa.bindparam("colonne", type_=sa.Text),
            sa.bindparam("maintenant", type_=sa.DateTime(timezone=True)),
        ),
        {
            "modele": modele,
            "maintenant": horloge.maintenant(),
            "fuseau": horloge.lieu(),
            "table": table,
            "colonne": colonne,
        },
    )
    avancer_la_suite(table, colonne, modele)
    op.alter_column(table, colonne, nullable=False)
    # Entier, et non partiel comme celui de « rendre_unique » : la corbeille compte aussi.
    op.create_index(index_unique(table, colonne), table, ["tenant_id", colonne], unique=True)
    _poser(table, colonne, modele)


def avancer_la_suite(table: str, colonne: str, modele: str) -> None:
    """Porte la suite de chaque client au plus grand numéro déjà écrit. Elle ne recule jamais.

    À appeler dans une migration qui vient d'écrire elle-même des numéros, comme la reprise d'un
    ancien logiciel. Sans cela, la base redonnerait un numéro pris : chaque ajout serait refusé.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
        modele: Forme du numéro. Un numéro qui ne la suit pas, comme « G-7 », ne compte pas.

    Example:
        Reprendre les fiches de l'ancien logiciel::

            def upgrade() -> None:
                op.execute("insert into fiches (tenant_id, id, numero, …) select …")
                avancer_la_suite("fiches", "numero", "AAAA-0000")
    """
    motif, annee, rang = _relire(modele)
    op.get_bind().execute(
        sa.text(f"""
            insert into public.{COMPTEURS} as c
                (tenant_id, id, nom_table, champ, periode, dernier)
            select tenant_id, gen_random_uuid(), :table, :colonne,
                coalesce(lu[:annee], ''), max(lu[:rang]::bigint)
            from (
                select tenant_id, regexp_match({citer(colonne)}, :motif) as lu
                from {citer(table)}
            ) lus
            where lu is not null group by tenant_id, coalesce(lu[:annee], '')
            on conflict on constraint compteurs_une_suite
            do update set dernier = greatest(c.dernier, excluded.dernier)
        """).bindparams(  # noqa: S608
            sa.bindparam("table", type_=sa.Text),
            sa.bindparam("colonne", type_=sa.Text),
            sa.bindparam("motif", type_=sa.Text),
            sa.bindparam("annee", type_=sa.Integer),
            sa.bindparam("rang", type_=sa.Integer),
        ),
        {"table": table, "colonne": colonne, "motif": motif, "annee": annee, "rang": rang},
    )


def _relire(modele: str) -> tuple[str, int, int]:
    """Donne de quoi retrouver le nombre et l'année d'un numéro déjà écrit.

    Args:
        modele: Forme du numéro.

    Returns:
        L'expression régulière, puis la place de l'année et celle du nombre dans ce qu'elle trouve.
        La place de l'année est 3, où il n'y a rien, si le modèle n'en a pas.
    """
    avant, zeros, apres = re.split("(0+)", modele, maxsplit=1)
    # Dix-huit chiffres au plus : au-delà, PostgreSQL ne saurait pas compter.
    nombre = f"([0-9]{{{len(zeros)},{max(len(zeros), 18)}}})"
    motif = f"^{re.escape(avant)}{nombre}{re.escape(apres)}$".replace(ANNEE, "([0-9]{4})")
    if ANNEE in avant:
        return motif, 1, 2
    return motif, 2 if ANNEE in apres else 3, 1


async def avancer_les_compteurs(la: AsyncConnection, ici: AsyncConnection) -> None:
    """Porte chaque suite d'un client au moins où en est l'autre base.

    La remise d'un client s'en sert (app/base/remise.py) : ses lignes reviennent avec leurs numéros.
    Si la suite restait derrière, chaque ajout redonnerait un numéro pris, et serait refusé.

    Args:
        la: Base qui sert, réglée pour ce client.
        ici: L'autre base, réglée pour le même.
    """
    suites = await ici.execute(
        sa.text(f"select nom_table, champ, periode, dernier from public.{COMPTEURS}")  # noqa: S608
    )
    for suite in suites.mappings().all():
        await la.execute(
            sa.text(f"""
                insert into public.{COMPTEURS} as c (id, nom_table, champ, periode, dernier)
                values (gen_random_uuid(), :nom_table, :champ, :periode, :dernier)
                on conflict on constraint compteurs_une_suite
                do update set dernier = greatest(c.dernier, excluded.dernier)
            """),  # noqa: S608
            dict(suite),
        )


def _poser(table: str, colonne: str, modele: str) -> None:
    """Pose le déclencheur qui donne les numéros.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
        modele: Forme du numéro.
    """
    op.execute(
        f"create trigger {citer(f'kora_numeroter_{colonne}')}"
        f" before insert or update of {citer(colonne)} on {citer(table)} for each row"
        f" execute function public.kora_numeroter({texte_sql(colonne)}, {texte_sql(modele)})"
    )


def changer_le_modele(table: str, colonne: str, modele: str) -> None:
    """Donne une autre forme aux prochains numéros. Ceux déjà donnés restent, et la suite continue.

    À appeler dans une migration. Après « 2026-0042 », le modèle « F-AAAA-0000 » donne
    « F-2026-0043 ». Seul un modèle qui gagne ou perd son année fait repartir la suite à 1.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne, que « numeroter » a préparée.
        modele: Nouvelle forme du numéro.

    Example:
        La migration, et comment la défaire::

            def upgrade() -> None:
                changer_le_modele("fiches", "numero", "F-AAAA-0000")


            def downgrade() -> None:
                changer_le_modele("fiches", "numero", "AAAA-0000")
    """
    op.execute(f"drop trigger {citer(f'kora_numeroter_{colonne}')} on {citer(table)}")
    _poser(table, colonne, modele)


def renommer_le_numero(table: str, ancien: str, nouveau: str, modele: str) -> None:
    """Garde sa suite à une colonne qui vient de changer de nom.

    « app.base.renommage.renommer_une_colonne » l'appelle. L'index a déjà suivi.

    Args:
        table: Nom de la table.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
        modele: Forme du numéro.
    """
    op.execute(f"drop trigger {citer(f'kora_numeroter_{ancien}')} on {citer(table)}")
    _poser(table, nouveau, modele)
    op.get_bind().execute(
        sa.text(
            f"update public.{COMPTEURS} set champ = :nouveau"  # noqa: S608
            " where nom_table = :table and champ = :ancien"
        ),
        {"table": table, "ancien": ancien, "nouveau": nouveau},
    )


def ne_plus_numeroter(table: str, colonne: str) -> None:
    """Défait « numeroter » : la colonne reste, avec ses numéros, et la suite est oubliée.

    À appeler aussi avant de retirer la table : une autre du même nom reprendrait sinon la suite.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
    """
    op.execute(f"drop trigger {citer(f'kora_numeroter_{colonne}')} on {citer(table)}")
    op.drop_index(index_unique(table, colonne), table)
    op.alter_column(table, colonne, nullable=True)
    op.get_bind().execute(
        sa.text(f"delete from public.{COMPTEURS} where nom_table = :table and champ = :colonne"),  # noqa: S608
        {"table": table, "colonne": colonne},
    )
