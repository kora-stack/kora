"""Équipes, et portée de chaque droit d'un rôle."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.base.audit import tenir_le_journal
from app.base.tables import creer_table_du_client

revision = "0008"
down_revision = "0007"

_OUBLIER_LES_DROITS_LIMITES = """
    update versions_des_roles
    set droits = array(select d from unnest(droits) d where not limites ? d order by d)
    where limites <> '{}'
"""


def upgrade() -> None:
    """Crée les équipes. Un droit déjà donné vaut pour tous les éléments, comme avant."""
    creer_table_du_client("equipes", sa.Column("nom", sa.Text, nullable=False))
    op.create_index("equipes_nom", "equipes", ["tenant_id", sa.text("lower(nom)")], unique=True)
    tenir_le_journal("equipes", nom="nom")
    creer_table_du_client(
        "membres_des_equipes",
        sa.Column("equipe_id", sa.Uuid, nullable=False),
        sa.Column("compte_id", sa.Uuid, nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "equipe_id"], ["equipes.tenant_id", "equipes.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
        sa.UniqueConstraint("tenant_id", "equipe_id", "compte_id"),
    )
    # Lu à chaque demande d'une personne limitée à son équipe.
    op.create_index(
        "membres_des_equipes_du_compte", "membres_des_equipes", ["tenant_id", "compte_id"]
    )
    tenir_le_journal("membres_des_equipes", nom="equipe_id", element="compte_id")
    op.add_column(
        "droits_des_roles",
        sa.Column("portee", sa.Text, nullable=False, server_default="toutes"),
    )
    op.create_check_constraint(
        "portee_connue",
        "droits_des_roles",
        sa.column("portee").in_(["siennes", "equipe", "toutes"]),
    )
    op.add_column(
        "versions_des_roles",
        sa.Column("limites", JSONB, nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade() -> None:
    """Retire les équipes. Un droit limité est perdu : le garder montrerait tout."""
    op.execute("delete from droits_des_roles where portee <> 'toutes'")
    # Sinon, revenir plus tard à une ancienne version le donnerait pour tous les éléments.
    op.execute(_OUBLIER_LES_DROITS_LIMITES)
    op.drop_column("droits_des_roles", "portee")
    op.drop_column("versions_des_roles", "limites")
    op.drop_table("membres_des_equipes")
    op.drop_table("equipes")
