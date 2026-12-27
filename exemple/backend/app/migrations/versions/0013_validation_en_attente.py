"""Demandes de validation en attente, trouvées sans relire toutes celles d'avant.

Leur nombre s'affiche à côté de « À valider », sur chaque page. Sans cet index, une clinique qui a
validé 60 000 dépenses les ferait toutes relire chaque fois.
"""

import sqlalchemy as sa
from alembic import op

from app.base.tables import texte_sql
from app.base.verrous import A_VALIDER

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    """Crée l'index, dans l'ordre de la liste."""
    op.create_index(
        "validation_en_attente",
        "demandes_de_validation",
        ["tenant_id", "envoyee_le", "id"],
        postgresql_where=sa.text(f"etat = {texte_sql(A_VALIDER)}"),
    )


def downgrade() -> None:
    """Retire l'index."""
    op.drop_index("validation_en_attente", "demandes_de_validation")
