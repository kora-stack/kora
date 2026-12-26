"""Droits du module des comptes."""

from app.droits.catalogue import Droit

GERER_LES_COMPTES = "comptes.gerer"
GERER_LES_ROLES = "roles.gerer"
GERER_LES_EQUIPES = "equipes.gerer"

DROITS = (
    Droit(
        GERER_LES_COMPTES, "Voir les utilisateurs, en inviter et gérer leur accès", sensible=True
    ),
    Droit(GERER_LES_ROLES, "Créer des rôles et choisir leurs droits", sensible=True),
    Droit(
        GERER_LES_EQUIPES,
        "Composer les équipes, donc choisir qui voit les éléments de qui",
        sensible=True,
    ),
)
"""Chacun permet d'en donner plus à d'autres : ils exigent la double authentification."""
