"""Application installée : l'icône que chaque client a choisie."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import sans_journal
from app.base.tables import creer_table_du_client

revision = "0023"
down_revision = "0022"


def upgrade() -> None:
    """Crée la table des icônes, vide : chaque client garde celle du projet."""
    creer_table_du_client(
        "identites",
        sa.Column("icone", sa.LargeBinary, nullable=False),
        sa.Column("empreinte", sa.Text, nullable=False),
        sa.Column("change_le", sa.DateTime(timezone=True), nullable=False),
        # Une seule par client.
        sa.UniqueConstraint("tenant_id"),
    )
    sans_journal("identites", "le journal garderait chaque image ; le changement est noté à part")


def downgrade() -> None:
    """Retire la table. Chaque client reprend l'icône du projet."""
    op.drop_table("identites")
