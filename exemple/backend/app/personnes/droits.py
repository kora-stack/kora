"""Droit de chercher ce que l'application sait d'une personne."""

from app.droits.catalogue import Droit

CHERCHER = "donnees-personnelles.chercher"

DROITS = (
    Droit(
        CHERCHER,
        "Trouver et télécharger tout ce que l'application sait d'une personne",
        sensible=True,
    ),
)
"""La recherche passe par tous les modules, sans la portée des rôles : ce droit exige la double
authentification, et seul l'administrateur l'a au départ."""
