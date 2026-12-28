"""Droits de chercher ce que l'application sait d'une personne, et de l'effacer."""

from app.droits.catalogue import Droit

CHERCHER = "donnees-personnelles.chercher"
EFFACER = "donnees-personnelles.effacer"

DROITS = (
    Droit(
        CHERCHER,
        "Trouver et télécharger tout ce que l'application sait d'une personne",
        sensible=True,
    ),
    Droit(EFFACER, "Effacer pour toujours les données d'une personne", sensible=True),
)
"""La recherche passe par tous les modules, sans la portée des rôles : ces droits exigent la double
authentification, et seul l'administrateur les a au départ. Effacer ne se rattrape pas : c'est un
droit à part, qui ne sert à rien sans celui de chercher."""
