"""Fichiers joints aux éléments des modules."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import tenir_le_journal
from app.base.tables import creer_table_du_client

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    """Crée la table. Les fichiers eux-mêmes sont dans le rangement."""
    creer_table_du_client(
        "fichiers_joints",
        sa.Column("champ", sa.Text, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("genre", sa.Text, nullable=False),
        sa.Column("taille", sa.BigInteger, nullable=False),
        sa.Column("empreinte", sa.Text, nullable=False),
        sa.Column("envoye_par", sa.Uuid, nullable=False),
        sa.Column("envoye_le", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "envoye_par"], ["comptes.tenant_id", "comptes.id"]),
    )
    # Le ménage cherche les plus vieux.
    op.create_index("fichiers_par_date", "fichiers_joints", ["tenant_id", "envoye_le"])
    # On lit encore le nom d'un fichier effacé, et qui l'avait envoyé.
    tenir_le_journal("fichiers_joints", nom="nom", ignores=("envoye_par", "envoye_le"))


def downgrade() -> None:
    """Retire la table. Les fichiers restent dans le rangement, où plus rien ne les désigne."""
    op.drop_table("fichiers_joints")
