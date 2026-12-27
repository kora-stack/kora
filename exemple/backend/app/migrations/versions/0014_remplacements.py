"""Remplaçants : qui décide à la place d'une personne absente, et jusqu'à quand."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import tenir_le_journal
from app.base.tables import creer_table_du_client, suivre_les_changements

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    """Crée la table, et la place de la personne remplacée dans une décision."""
    creer_table_du_client(
        "remplacements",
        sa.Column("absent_id", sa.Uuid, nullable=False),
        sa.Column("remplacant_id", sa.Uuid, nullable=False),
        sa.Column("du", sa.DateTime(timezone=True), nullable=False),
        sa.Column("jusqu_a", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "absent_id"], ["comptes.tenant_id", "comptes.id"]),
        sa.ForeignKeyConstraint(
            ["tenant_id", "remplacant_id"], ["comptes.tenant_id", "comptes.id"]
        ),
        sa.CheckConstraint("absent_id <> remplacant_id", name="remplacee_par_une_autre"),
        sa.CheckConstraint("du < jusqu_a", name="remplacement_dans_l_ordre"),
    )
    suivre_les_changements("remplacements")
    # Lus à chaque page, pour le nombre de « À valider » : la date de fin écarte les anciens.
    for personne in ("absent_id", "remplacant_id"):
        op.create_index(
            f"remplacements_{personne}", "remplacements", ["tenant_id", personne, "jusqu_a"]
        )
    tenir_le_journal("remplacements", nom="remplacant_id", element="absent_id")
    op.add_column("decisions_de_validation", sa.Column("a_la_place_de", sa.Uuid))
    op.create_foreign_key(
        "decision_a_la_place_de",
        "decisions_de_validation",
        "comptes",
        ["tenant_id", "a_la_place_de"],
        ["tenant_id", "id"],
    )


def downgrade() -> None:
    """Retire les remplaçants. Le journal d'audit garde qui a décidé, et pour qui."""
    op.drop_column("decisions_de_validation", "a_la_place_de")
    op.drop_table("remplacements")
