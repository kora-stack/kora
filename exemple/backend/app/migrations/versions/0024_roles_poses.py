"""Rôles de départ : ce que l'application a déjà posé chez chaque client."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import sans_journal
from app.base.tables import creer_table_du_client

revision = "0024"
down_revision = "0023"


def upgrade() -> None:
    """Crée la table, vide : les rôles de départ se posent au prochain démarrage."""
    creer_table_du_client(
        "roles_poses",
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("role_id", sa.Uuid),
        sa.Column("pose_le", sa.DateTime(timezone=True), nullable=False),
        # Le rôle supprimé, la ligne reste : c'est elle qui l'empêche de revenir.
        sa.ForeignKeyConstraint(
            ["tenant_id", "role_id"],
            ["roles.tenant_id", "roles.id"],
            ondelete="SET NULL (role_id)",
        ),
    )
    # Comme pour les rôles : « Comptable » et « comptable » sont le même.
    op.create_index(
        "roles_poses_nom", "roles_poses", ["tenant_id", sa.text("lower(nom)")], unique=True
    )
    sans_journal("roles_poses", "le journal des rôles dit déjà lesquels sont créés")


def downgrade() -> None:
    """Oublie ce qui a été posé. Les rôles restent, et chacun garde les siens."""
    op.drop_table("roles_poses")
