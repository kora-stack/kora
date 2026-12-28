"""Circuits de validation remis tels quels, avec leurs dates et leurs auteurs."""

from app.circuits.tables import refaire_les_gardes

revision = "0017"
down_revision = "0016"


def upgrade() -> None:
    """Refait les gardes des circuits : remettre un client ne réécrit plus qui a envoyé ou validé.

    Voir app/base/remise.py.
    """
    refaire_les_gardes()


def downgrade() -> None:
    """Ne change rien. Les gardes d'aujourd'hui servent aussi la version d'avant."""
