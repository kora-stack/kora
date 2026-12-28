"""Droit de suivre les travaux de fond."""

from app.droits.catalogue import Droit

SUIVRE = "travaux.suivre"

DROITS = (Droit(SUIVRE, "Suivre les travaux de fond, les relancer et les abandonner"),)
"""La page dit quels travaux se font, jamais sur quoi. Seul l'administrateur l'a au départ."""
