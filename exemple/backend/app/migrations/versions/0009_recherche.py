"""Recherche sans accents."""

from app.base.audit import refaire_la_fonction_du_journal
from app.base.tables import creer_la_fonction_sans_accent, retirer_la_fonction_sans_accent

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    """Crée la fonction qui retire les accents. Le journal ignore le texte à chercher."""
    creer_la_fonction_sans_accent()
    refaire_la_fonction_du_journal()


def downgrade() -> None:
    """Retire la fonction. Celle du journal reste : ignorer une colonne absente ne change rien."""
    retirer_la_fonction_sans_accent()
