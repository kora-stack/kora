"""Effacement d'une personne : ce que les verrous laissent passer, et la liste des fiches."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import refaire_la_fonction_du_journal
from app.base.tables import CHEMIN, CLIENT_COURANT
from app.circuits.tables import refaire_les_gardes, refaire_les_verrous

revision = "0016"
down_revision = "0015"

# Dans le schéma « kora », comme la liste des clients : l'application ne peut ni en retirer une
# ligne, ni la changer. Elle passe par ces deux fonctions, exécutées avec les droits du
# propriétaire.
#
# La seconde rend les lignes de tous les clients : l'application ne connaît pas leur liste, et doit
# pourtant refaire au démarrage les effacements de chacun. Elle n'y lit que des identifiants.
FONCTIONS = (
    f"""create function public.kora_noter_l_effacement(uuid, text, uuid, timestamptz) returns void
       language plpgsql security definer {CHEMIN}
       as $$ begin
           -- Le compte des sauvegardes, qui ne fait que lire, y ferait sinon effacer une fiche à la
           -- prochaine restauration.
           if not has_table_privilege(session_user, 'public.fichiers_joints', 'insert') then
               raise insufficient_privilege using message = 'ce compte ne peut que lire';
           end if;
           insert into kora.effacements (id, tenant_id, source, element_id, le)
               values ($1, {CLIENT_COURANT}, $2, $3, $4);
       end $$""",  # noqa: S608
    f"""create function public.kora_effacements() returns table (id uuid, client uuid, source text,
           element uuid, le timestamptz)
       language sql stable security definer {CHEMIN}
       as $$ select id, tenant_id, source, element_id, le from kora.effacements $$""",  # noqa: S608
)


def upgrade() -> None:
    """Crée la liste, et apprend aux verrous à reconnaître un effacement."""
    refaire_la_fonction_du_journal()
    refaire_les_gardes()
    refaire_les_verrous()
    op.create_table(
        "effacements",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        # Une table et un identifiant : ni nom, ni champ.
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("element_id", sa.Uuid, nullable=False),
        sa.Column("le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["kora.tenants.id"], ondelete="cascade"),
        schema="kora",
    )
    for fonction in FONCTIONS:
        op.execute(fonction)


def downgrade() -> None:
    """Retire la liste. Les autres fonctions restent : elles savent aussi faire sans.

    Le fichier « effacements.jsonl » reste aussi. Si cette migration est appliquée de nouveau,
    l'application croit la base restaurée, et refait tous les effacements : une fiche effacée puis
    remplie pour quelqu'un d'autre serait vidée.
    """
    op.execute("drop function public.kora_noter_l_effacement(uuid, text, uuid, timestamptz)")
    op.execute("drop function public.kora_effacements()")
    op.drop_table("effacements", schema="kora")
