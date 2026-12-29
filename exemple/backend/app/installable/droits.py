"""Droit de choisir l'icône de l'application installée."""

from app.droits.catalogue import Droit

REGLER = "installable.regler"

DROITS = (Droit(REGLER, "Choisir l'icône de l'application installée"),)
"""L'icône est celle de tout le client. Seul l'administrateur a ce droit au départ."""
