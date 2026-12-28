"""Travaux de fond : la file de chaque client, et de quoi savoir lequel en a un à faire."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.base.audit import sans_journal
from app.base.tables import CHEMIN, creer_table_du_client

revision = "0018"
down_revision = "0017"

# L'application ne voit la file que d'un client à la fois, et ne connaît pas leur liste. Ces
# fonctions, exécutées avec les droits du propriétaire, ne lui disent que des identifiants : chez
# qui aller, jamais quoi y faire.
#
# Un réveil s'ajoute à chaque travail écrit, dans la même transaction. Une ligne par client, tenue à
# jour, ferait attendre l'une derrière l'autre toutes les demandes qui en lancent un.
FONCTIONS = (
    f"""create function public.kora_reveiller_les_travaux() returns trigger
        language plpgsql security definer {CHEMIN}
        as $$ begin
            -- Un essai commencé a aussi le sien, une minute après (REPRISE, dans ouvriers.py) : si
            -- l'application s'arrête au milieu, quelqu'un revient voir.
            insert into kora.reveils (tenant_id, le) values
                (new.tenant_id, greatest(new.a_faire_le, new.commence_le + interval '1 minute'));
            return null;
        end $$""",  # noqa: S608
    f"""create function public.kora_accueillir_le_client() returns trigger
        language plpgsql security definer {CHEMIN}
        as $$ begin
            -- Un client neuf, ou de nouveau servi : ses travaux réguliers se préparent aussitôt.
            insert into kora.reveils (tenant_id, le) values (new.id, '-infinity');
            return null;
        end $$""",  # noqa: S608
    f"""create function public.kora_reveils(jusqu_a timestamptz)
        returns table (id bigint, client uuid)
        language sql stable security definer {CHEMIN}
        as $$ select r.id, t.id from kora.tenants t cross join lateral (
                  -- Par client : celui qui lance dix mille travaux ne cache pas ceux des autres.
                  select id from kora.reveils where tenant_id = t.id and le <= jusqu_a limit 1000
              ) r where t.actif $$""",  # noqa: S608
    f"""create function public.kora_reveils_vus(bigint[]) returns void
        language plpgsql security definer {CHEMIN}
        as $$ begin
            -- Le compte des sauvegardes, qui ne fait que lire, ferait sinon oublier un travail.
            if not has_table_privilege(session_user, 'public.travaux', 'update') then
                raise insufficient_privilege using message = 'ce compte ne peut que lire';
            end if;
            delete from kora.reveils where id = any ($1);
        end $$""",  # noqa: S608
    f"""create function public.kora_clients_actifs() returns setof uuid
        language sql stable security definer {CHEMIN}
        as $$ select id from kora.tenants where actif $$""",  # noqa: S608
)


def upgrade() -> None:
    """Crée la file, les réveils et les fonctions."""
    creer_table_du_client(
        "travaux",
        sa.Column("genre", sa.Text, nullable=False),
        sa.Column("donnees", JSONB, nullable=False),
        sa.Column("etat", sa.Text, nullable=False),
        sa.Column("regulier", sa.Boolean, nullable=False),
        sa.Column("a_faire_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("essais", sa.Integer, nullable=False),
        sa.Column("commence_le", sa.DateTime(timezone=True)),
        sa.Column("fini_le", sa.DateTime(timezone=True)),
        sa.Column("erreur", sa.Text),
        sa.Column("lance_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lance_par", sa.Uuid),
        sa.Column("decide_par", sa.Uuid),
        sa.ForeignKeyConstraint(["tenant_id", "lance_par"], ["comptes.tenant_id", "comptes.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "decide_par"], ["comptes.tenant_id", "comptes.id"]),
        sa.CheckConstraint(
            "etat in ('attente', 'retard', 'fini', 'echec', 'abandonne')", name="etat_du_travail"
        ),
    )
    # Un travail change d'état plusieurs fois par essai : le journal se remplirait de lignes sans
    # intérêt. Ce qu'il écrit dans les autres tables y entre, lui, comme le reste.
    sans_journal("travaux", "la page « Travaux » dit qui a lancé, relancé ou abandonné chacun")
    op.create_index(
        "travaux_a_faire",
        "travaux",
        ["tenant_id", "a_faire_le", "id"],
        postgresql_where=sa.text("etat = 'attente'"),
    )
    op.create_index(
        "travaux_termines",
        "travaux",
        ["tenant_id", "etat", "fini_le", "id"],
        postgresql_where=sa.text("etat <> 'attente'"),
    )
    # Deux copies de l'application préparent la prochaine fois en même temps : une seule reste.
    op.create_index(
        "travaux_reguliers",
        "travaux",
        ["tenant_id", "genre"],
        unique=True,
        postgresql_where=sa.text("regulier and etat = 'attente'"),
    )
    op.create_table(
        "reveils",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["kora.tenants.id"], ondelete="cascade"),
        schema="kora",
    )
    op.create_index("reveils_le", "reveils", ["tenant_id", "le"], schema="kora")
    for fonction in FONCTIONS:
        op.execute(fonction)
    op.execute(
        "create trigger kora_reveiller_les_travaux after insert"
        " or update of a_faire_le, etat, commence_le on public.travaux"
        " for each row when (new.etat = 'attente')"
        " execute function public.kora_reveiller_les_travaux()"
    )
    op.execute(
        "create trigger kora_accueillir_le_client after insert or update of actif on kora.tenants"
        " for each row when (new.actif) execute function public.kora_accueillir_le_client()"
    )


def downgrade() -> None:
    """Retire la file. Les travaux qui attendaient sont perdus."""
    op.drop_table("travaux")
    op.execute("drop trigger kora_accueillir_le_client on kora.tenants")
    for fonction in (
        "kora_accueillir_le_client()",
        "kora_reveiller_les_travaux()",
        "kora_reveils(timestamptz)",
        "kora_reveils_vus(bigint[])",
        "kora_clients_actifs()",
    ):
        op.execute(f"drop function public.{fonction}")
    op.drop_table("reveils", schema="kora")
