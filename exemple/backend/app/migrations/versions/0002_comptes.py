"""Comptes, sessions et double authentification."""

import sqlalchemy as sa
from alembic import op

from app.base.tables import creer_table_du_client

revision = "0002"
down_revision = "0001"


def _heure(nom: str, *, facultative: bool = False) -> sa.Column[object]:
    """Décrit une colonne de date.

    Args:
        nom: Nom de la colonne.
        facultative: Vrai si la date peut manquer.

    Returns:
        La colonne, qui garde le fuseau.
    """
    return sa.Column(nom, sa.DateTime(timezone=True), nullable=facultative)


def _du_compte(nom: str, *elements: sa.schema.SchemaItem) -> None:
    """Crée une table dont chaque ligne appartient à un compte.

    Args:
        nom: Nom de la table.
        *elements: Ses autres colonnes et contraintes.
    """
    creer_table_du_client(
        nom,
        sa.Column("compte_id", sa.Uuid, nullable=False),
        *elements,
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
    )
    op.create_index(f"{nom}_du_compte", nom, ["tenant_id", "compte_id"])


def upgrade() -> None:
    """Crée les cinq tables."""
    creer_table_du_client(
        "comptes",
        sa.Column("email", sa.Text, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("mot_de_passe", sa.Text),
        sa.Column("secret_du_code", sa.LargeBinary),
        sa.Column("secret_propose", sa.LargeBinary),
        sa.Column("dernier_pas", sa.BigInteger, nullable=False),
        sa.Column("actif", sa.Boolean, nullable=False),
        _heure("cree_le"),
        sa.UniqueConstraint("tenant_id", "email"),
        # Sans elle, « Awa@… » et « awa@… » feraient deux comptes.
        sa.CheckConstraint("email = lower(email)", name="email_en_minuscules"),
    )
    _du_compte(
        "sessions",
        sa.Column("jeton", sa.LargeBinary, nullable=False),
        sa.Column("complete", sa.Boolean, nullable=False),
        _heure("cree_le"),
        _heure("vue_le"),
        _heure("preuve_le"),
        sa.Column("adresse", sa.Text, nullable=False),
        sa.Column("navigateur", sa.Text, nullable=False),
        sa.UniqueConstraint("tenant_id", "jeton"),
    )
    _du_compte(
        "liens",
        sa.Column("jeton", sa.LargeBinary, nullable=False),
        _heure("expire_le"),
        _heure("employe_le", facultative=True),
        sa.UniqueConstraint("tenant_id", "jeton"),
    )
    _du_compte(
        "codes_de_secours",
        sa.Column("empreinte", sa.LargeBinary, nullable=False),
        _heure("employe_le", facultative=True),
    )
    creer_table_du_client(
        "echecs_de_connexion",
        sa.Column("sorte", sa.Text, nullable=False),
        sa.Column("cible", sa.LargeBinary, nullable=False),
        sa.Column("nombre", sa.Integer, nullable=False),
        _heure("depuis"),
        _heure("dernier_le"),
        _heure("libre_le", facultative=True),
        sa.UniqueConstraint("tenant_id", "sorte", "cible"),
    )


def downgrade() -> None:
    """Retire les cinq tables, donc tous les comptes."""
    for table in ("echecs_de_connexion", "codes_de_secours", "liens", "sessions", "comptes"):
        op.drop_table(table)
