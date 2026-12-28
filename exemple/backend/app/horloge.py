"""Heure de l'application.

Tout le code la demande ici, jamais à « datetime.now » : un test peut ainsi
avancer le temps sans attendre.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

_lieu = ZoneInfo("Africa/Abidjan")


def maintenant() -> datetime:
    """Donne l'heure actuelle.

    À appeler par son module, « horloge.maintenant() » : c'est là que les tests la
    remplacent (montage « horloge » de tests/conftest.py).

    Returns:
        L'heure, avec son fuseau (UTC).
    """
    return datetime.now(UTC)


def aujourd_hui() -> date:
    """Donne le jour qu'il est là où l'application sert.

    « maintenant().date() » serait celui de Londres : à Paris, encore hier juste après minuit.

    Returns:
        Le jour, selon le réglage « application.fuseau ».
    """
    return maintenant().astimezone(_lieu).date()


def regler_le_lieu(fuseau: ZoneInfo) -> None:
    """Dit où l'application sert. Appelée une fois, à sa préparation.

    Args:
        fuseau: Fuseau horaire du lieu.
    """
    global _lieu
    _lieu = fuseau
