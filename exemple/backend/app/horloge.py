"""Heure de l'application.

Tout le code la demande ici, jamais à « datetime.now » : un test peut ainsi
avancer le temps sans attendre.
"""

from datetime import UTC, date, datetime, time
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


def moment(jour: date, heure: int, minute: int = 0) -> datetime:
    """Donne le moment où une horloge du lieu montre cette heure, ce jour-là.

    Pour lancer un travail « trois jours avant, à 8 h », d'après une date.

    Args:
        jour: Le jour.
        heure: L'heure, de 0 à 23.
        minute: La minute.

    Returns:
        Le moment, en UTC, selon le réglage « application.fuseau ».

    Example:
        horloge.moment(rendez_vous.jour - timedelta(days=3), 8)
    """
    return datetime.combine(jour, time(heure, minute), _lieu).astimezone(UTC)


def au_lieu(instant: datetime) -> datetime:
    """Donne un moment comme une horloge du lieu le montre.

    Args:
        instant: Le moment, avec son fuseau.

    Returns:
        Le même moment, à l'heure du réglage « application.fuseau ».
    """
    return instant.astimezone(_lieu)


def regler_le_lieu(fuseau: ZoneInfo) -> None:
    """Dit où l'application sert. Appelée une fois, à sa préparation.

    Args:
        fuseau: Fuseau horaire du lieu.
    """
    global _lieu
    _lieu = fuseau
