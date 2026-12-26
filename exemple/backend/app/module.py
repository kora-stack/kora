"""Ce qu'un module apporte à l'application."""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from fastapi import APIRouter

from app.base.evenements import Abonnement
from app.droits.catalogue import Droit


@dataclass(frozen=True, slots=True)
class Module:
    """Un module, tel que « creer_api » (app/principal.py) le branche.

    Chaque dossier de app/modules/ en donne un, sous le nom MODULE, dans son
    __init__.py. « kora gen » les réunit dans app/modules/registre.py.

    Attributes:
        titre: Nom montré dans la page des rôles, au-dessus de ses droits.
        droits: Droits que ses routes demandent.
        routeur: Ses routes. Chacune dit qui peut s'en servir (app/comptes/acces.py),
            sinon l'application ne démarre pas.
        abonnements: Ce qu'il écoute chez les autres modules (app/base/evenements.py).

    Example:
        Le fichier app/modules/factures/__init__.py::

            from app.module import Module
            from app.modules.factures.droits import DROITS
            from app.modules.factures.routes import routeur

            MODULE = Module("Factures", DROITS, routeur)
    """

    titre: str
    droits: tuple[Droit, ...]
    routeur: APIRouter
    abonnements: tuple[Abonnement, ...] = ()


def reunir(modules: Iterable[Module]) -> tuple[Abonnement, ...]:
    """Réunit les abonnements de l'application, à donner à « Base.abonnements ».

    Args:
        modules: Ses modules, ceux de app/modules/registre.py.

    Returns:
        Les abonnements, dans l'ordre des modules. Chacun sait de quel module il est.
    """
    return tuple(
        replace(abonnement, module=module.titre)
        for module in modules
        for abonnement in module.abonnements
    )
