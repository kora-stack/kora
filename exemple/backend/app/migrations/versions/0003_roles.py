"""Rôles créés par chaque client."""

import sqlalchemy as sa
from alembic import op

from app.base.tables import creer_table_du_client

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    """Crée les tables des rôles, et permet à un compte d'en avoir un."""
    creer_table_du_client("roles", sa.Column("nom", sa.Text, nullable=False))
    # « Comptable » et « comptable » se ressemblent trop pour être deux rôles.
    op.create_index("roles_nom", "roles", ["tenant_id", sa.text("lower(nom)")], unique=True)
    creer_table_du_client(
        "droits_des_roles",
        sa.Column("role_id", sa.Uuid, nullable=False),
        sa.Column("droit", sa.Text, nullable=False),
        sa.UniqueConstraint("tenant_id", "role_id", "droit"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"], ondelete="CASCADE"
        ),
    )
    creer_table_du_client(
        "versions_des_droits",
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("tenant_id"),
    )
    op.alter_column("comptes", "role", nullable=True)
    op.add_column("comptes", sa.Column("role_id", sa.Uuid))
    op.create_foreign_key(
        "comptes_role", "comptes", "roles", ["tenant_id", "role_id"], ["tenant_id", "id"]
    )
    op.create_check_constraint("un_seul_role", "comptes", "num_nonnulls(role, role_id) = 1")
    op.create_index("comptes_du_role", "comptes", ["tenant_id", "role_id"])


def downgrade() -> None:
    """Retire les rôles créés. Leurs comptes deviennent lecteurs, le rôle qui permet le moins."""
    op.drop_constraint("un_seul_role", "comptes")
    op.execute("update comptes set role = 'lecteur' where role is null")
    op.drop_index("comptes_du_role", "comptes")
    op.drop_constraint("comptes_role", "comptes")
    op.drop_column("comptes", "role_id")
    op.alter_column("comptes", "role", nullable=False)
    for table in ("versions_des_droits", "droits_des_roles", "roles"):
        op.drop_table(table)
