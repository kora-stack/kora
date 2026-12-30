"""Circuits de validation : la somme qui compte en plus d'un choix."""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"


def upgrade() -> None:
    """Ajoute la somme aux demandes. Elle reste vide pour celles qui existent déjà."""
    op.add_column("demandes_de_validation", sa.Column("montant", sa.Numeric))


def downgrade() -> None:
    """Retire la somme. Les demandes gardent leurs étapes, et leur choix."""
    op.drop_column("demandes_de_validation", "montant")
