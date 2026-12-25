"""Envois déjà faits, pour qu'un envoi répété ne crée pas de doublon."""

import sqlalchemy as sa
from alembic import op

from app.base.tables import creer_table_du_client

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    """Crée la table des envois."""
    creer_table_du_client(
        "envois",
        sa.Column("compte_id", sa.Uuid, nullable=False),
        sa.Column("cle", sa.Uuid, nullable=False),
        sa.Column("demande", sa.Text, nullable=False),
        # Vide le temps que le travail se fasse, dans la même transaction : personne d'autre
        # ne la voit ainsi.
        sa.Column("reponse", sa.Text),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        # C'est elle qui fait attendre le second de deux envois arrivés ensemble.
        sa.UniqueConstraint("tenant_id", "compte_id", "cle"),
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
    )
    op.create_index("envois_par_date", "envois", ["tenant_id", "cree_le"])


def downgrade() -> None:
    """Retire la table. Un envoi répété juste après se ferait deux fois."""
    op.drop_table("envois")
