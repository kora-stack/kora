"""Numéros donnés tout seuls : une suite par client, comme 2026-0042."""

from app.base.numeros import creer_les_compteurs, retirer_les_compteurs

revision = "0022"
down_revision = "0021"


def upgrade() -> None:
    """Crée la table des suites et les fonctions qui donnent les numéros."""
    creer_les_compteurs()


def downgrade() -> None:
    """Les retire. Les modules qui s'en servent sont déjà défaits : ils viennent après."""
    retirer_les_compteurs()
