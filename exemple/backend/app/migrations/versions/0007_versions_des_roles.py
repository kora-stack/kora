"""Versions des rôles créés par chaque client."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

from app.base.audit import sans_journal
from app.base.tables import creer_table_du_client, suivre_les_changements

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    """Garde ce que chaque rôle permettait à chaque changement. L'état d'aujourd'hui commence."""
    creer_table_du_client(
        "versions_des_roles",
        sa.Column("role_id", sa.Uuid, nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("droits", ARRAY(sa.Text), nullable=False),
        sa.UniqueConstraint("tenant_id", "role_id", "numero"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"], ondelete="CASCADE"
        ),
    )
    # Sous FORCE, le propriétaire ne pourrait rien écrire dans une table neuve.
    op.execute("alter table versions_des_roles no force row level security")
    op.execute("""
        insert into versions_des_roles (tenant_id, id, role_id, numero, nom, droits)
        select r.tenant_id, gen_random_uuid(), r.id, 1, r.nom, array(
            select d.droit from droits_des_roles d
            where d.tenant_id = r.tenant_id and d.role_id = r.id order by d.droit
        ) from roles r
    """)
    op.execute("alter table versions_des_roles force row level security")
    # Après : personne n'a fait ces premières versions aujourd'hui.
    suivre_les_changements("versions_des_roles")
    sans_journal("versions_des_roles", "le journal des rôles et de leurs droits dit déjà tout")


def downgrade() -> None:
    """Oublie les versions. Chaque rôle reste comme il est."""
    op.drop_table("versions_des_roles")
