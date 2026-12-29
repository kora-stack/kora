"""Clés d'accès : la moitié publique de chaque clé, et à qui elle sert."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import sans_journal
from app.base.tables import creer_table_du_client

revision = "0021"
down_revision = "0020"


def upgrade() -> None:
    """Crée la table des clés."""
    creer_table_du_client(
        "cles_d_acces",
        sa.Column("compte_id", sa.Uuid, nullable=False),
        sa.Column("identifiant", sa.LargeBinary, nullable=False),
        sa.Column("publique", sa.LargeBinary, nullable=False),
        sa.Column("compteur", sa.BigInteger, nullable=False),
        sa.Column("dernier_defi", sa.BigInteger, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("domaine", sa.Text, nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("employee_le", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "identifiant"),
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
    )
    op.create_index("cles_d_acces_du_compte", "cles_d_acces", ["tenant_id", "compte_id"])
    sans_journal(
        "cles_d_acces", "changée à chaque connexion ; l'ajout et le retrait sont notés à part"
    )


def downgrade() -> None:
    """Retire la table. Chacun se connecte de nouveau avec son mot de passe."""
    op.drop_table("cles_d_acces")
