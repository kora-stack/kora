"""Droit de lire le journal d'audit."""

from app.droits.catalogue import Droit

LIRE = "journal.lire"

DROITS = (Droit(LIRE, "Voir tout ce qui est fait, dans tous les modules", sensible=True),)
"""Le journal montre des montants à qui n'a peut-être pas le droit de voir les factures : ce droit
exige la double authentification, et seul l'administrateur l'a au départ."""
