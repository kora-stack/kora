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


def depuis_le_lieu(heure: datetime) -> datetime:
    """Donne le moment exact d'une date avec son heure, telle qu'une personne l'a saisie.

    Un champ « date-heure » garde ce qu'une horloge du lieu montre, sans fuseau : « 12/03/2026 à
    20 h 30 ». Pour la comparer à maintenant, ou lancer un travail une heure avant, il faut le
    moment.

    Args:
        heure: La date et l'heure, sans fuseau.

    Returns:
        Le moment, en UTC, selon le réglage « application.fuseau ». Une heure vécue deux fois, la
        nuit où les horloges reculent, vaut la première.

    Raises:
        OverflowError: Le moment sort du calendrier, en l'an 1 ou en 9999. Une valeur passée par
            « Controle.date_heure » n'y est jamais.

    Example:
        Savoir si une séance a commencé::

            commencee = horloge.depuis_le_lieu(seance.debut) <= horloge.maintenant()
    """
    return heure.replace(tzinfo=_lieu, fold=0).astimezone(UTC)


def existe_au_lieu(heure: datetime) -> bool:
    """Dit si une horloge du lieu montre cette heure, ce jour-là.

    À Paris, le 29 mars 2026, elle passe de 2 h à 3 h : 2 h 30 n'existe pas.

    Args:
        heure: La date et l'heure, sans fuseau.

    Returns:
        Faux si les horloges avancent et sautent cette heure.
    """
    avant, apres = (heure.replace(tzinfo=_lieu, fold=pli).utcoffset() for pli in (0, 1))
    # Dans le trou, le premier décalage est celui d'avant : il est plus petit que le suivant.
    return avant is None or apres is None or avant >= apres


def ecrire_l_heure(heure: time | datetime) -> str:
    """Écrit une heure comme les pages la montrent.

    Args:
        heure: L'heure, seule ou avec sa date.

    Returns:
        Par exemple « 14 h 30 ». Ses espaces sont insécables : elle ne se coupe pas en fin de ligne.
    """
    return f"{heure.hour}\u00a0h\u00a0{heure.minute:02}"


def au_lieu(instant: datetime) -> datetime:
    """Donne un moment comme une horloge du lieu le montre.

    Args:
        instant: Le moment, avec son fuseau.

    Returns:
        Le même moment, à l'heure du réglage « application.fuseau ».
    """
    return instant.astimezone(_lieu)


def lieu() -> str:
    """Nomme le fuseau horaire du lieu, tel que PostgreSQL le connaît aussi.

    Returns:
        « Africa/Abidjan », selon le réglage « application.fuseau ».
    """
    return _lieu.key


def regler_le_lieu(fuseau: ZoneInfo) -> None:
    """Dit où l'application sert. Appelée une fois, à sa préparation.

    Args:
        fuseau: Fuseau horaire du lieu.
    """
    global _lieu
    _lieu = fuseau
