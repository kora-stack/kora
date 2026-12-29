"""Ce que le développeur règle dans app/projet.py pour l'application installée."""

from dataclasses import dataclass

from app import projet
from app.contrats.comptes import Telephone

MENUS = 4
"""Menus en bas d'un téléphone, sans compter « Plus » : au-delà, le pouce en touche deux."""


@dataclass(frozen=True, slots=True)
class Choix:
    """Réglages de l'application installée.

    Attributes:
        installable: Faux si le développeur ne veut ni installation, ni menus en bas.
        menus: Adresses des menus du bas, dans l'ordre. Vide, la page prend les premiers du menu.
    """

    installable: bool = True
    menus: tuple[str, ...] = ()

    def pour_la_page(self) -> Telephone:
        """Donne ces réglages sous la forme que la page reçoit avec la session.

        Returns:
            Les réglages.
        """
        return Telephone(installable=self.installable, menus=list(self.menus))


def lire(reglages: object = projet) -> Choix:
    """Lit INSTALLABLE et MENUS_DU_TELEPHONE.

    Un projet créé avant l'application installable n'a pas ces lignes : elle y est allumée, avec les
    premiers menus.

    Args:
        reglages: Module qui les porte, app/projet.py hors d'un test.

    Returns:
        Les réglages.

    Raises:
        ValueError: L'un des deux est mal écrit. Le message dit comment l'écrire.
    """
    installable = getattr(reglages, "INSTALLABLE", True)
    if not isinstance(installable, bool):
        raise ValueError(
            f"INSTALLABLE, dans app/projet.py, vaut « {installable} ». Écrivez True ou False."
        )
    menus = getattr(reglages, "MENUS_DU_TELEPHONE", ())
    # « ("/clients/") », sans virgule, est un texte pour Python, et non une suite d'une adresse.
    menus = (menus,) if isinstance(menus, str) else tuple(str(menu) for menu in menus)
    for menu in menus:
        if not menu.startswith("/") or not menu.endswith("/") or "//" in menu:
            raise ValueError(
                f"MENUS_DU_TELEPHONE, dans app/projet.py, contient « {menu} ». Écrivez l'adresse de"
                " la page entre deux barres, comme « /rendez-vous/ »."
            )
    if len(menus) > MENUS or len(set(menus)) < len(menus):
        raise ValueError(
            f"MENUS_DU_TELEPHONE, dans app/projet.py, compte {len(menus)} adresses. Mettez-en"
            f" {MENUS} au plus, chacune une fois : « Plus » montre les autres."
        )
    return Choix(installable, menus)


CHOIX = lire()
"""Les réglages de ce projet."""
