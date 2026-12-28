"""Quand un travail régulier se fait : chaque jour, chaque semaine, chaque mois.

Les heures sont celles du lieu (« fuseau », dans les réglages de l'application), pas celles du
serveur : un rappel de 7 heures part à 7 heures pour qui le reçoit, même si l'heure d'été change.
"""

import calendar
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo


class Rythme(Protocol):
    """Dit quand un travail régulier revient."""

    def suivant(self, apres: datetime, fuseau: ZoneInfo) -> datetime:
        """Donne la prochaine fois.

        Args:
            apres: Date après laquelle chercher.
            fuseau: Fuseau du lieu.

        Returns:
            La première date qui convient, plus tard que « apres ».
        """
        ...


@dataclass(frozen=True, slots=True)
class Jour:
    """Chaque jour, à la même heure.

    Attributes:
        heure: Heure, de 0 à 23.
        minute: Minute.

    Example:
        ::

            Jour(heure=7, minute=30)
    """

    heure: int
    minute: int = 0

    def __post_init__(self) -> None:
        """Refuse une heure qui n'existe pas, au démarrage plutôt qu'à minuit."""
        time(self.heure, self.minute)

    def suivant(self, apres: datetime, fuseau: ZoneInfo) -> datetime:
        """Donne la prochaine fois.

        Args:
            apres: Date après laquelle chercher.
            fuseau: Fuseau du lieu.

        Returns:
            Aujourd'hui si l'heure n'est pas passée, sinon demain.
        """
        jour = apres.astimezone(fuseau).date()
        while (fois := _a(jour, self.heure, self.minute, fuseau)) <= apres:
            jour += timedelta(days=1)
        return fois


@dataclass(frozen=True, slots=True)
class Semaine:
    """Chaque semaine, le même jour.

    Attributes:
        jour: Jour, de 1 pour lundi à 7 pour dimanche.
        heure: Heure, de 0 à 23.
        minute: Minute.

    Example:
        Le lundi à 8 heures::

            Semaine(jour=1, heure=8)
    """

    jour: int
    heure: int
    minute: int = 0

    def __post_init__(self) -> None:
        """Refuse un jour ou une heure qui n'existe pas.

        Raises:
            ValueError: Le jour n'est pas entre 1 et 7, ou l'heure n'existe pas.
        """
        time(self.heure, self.minute)
        if not 1 <= self.jour <= 7:
            raise ValueError("le jour va de 1, lundi, à 7, dimanche")

    def suivant(self, apres: datetime, fuseau: ZoneInfo) -> datetime:
        """Donne la prochaine fois.

        Args:
            apres: Date après laquelle chercher.
            fuseau: Fuseau du lieu.

        Returns:
            Le prochain jour voulu dont l'heure n'est pas passée.
        """
        jour = apres.astimezone(fuseau).date()
        jour += timedelta(days=(self.jour - jour.isoweekday()) % 7)
        while (fois := _a(jour, self.heure, self.minute, fuseau)) <= apres:
            jour += timedelta(days=7)
        return fois


@dataclass(frozen=True, slots=True)
class Mois:
    """Chaque mois, le même jour.

    Attributes:
        jour: Jour, de 1 à 31. Un mois plus court prend son dernier jour.
        heure: Heure, de 0 à 23.
        minute: Minute.

    Example:
        Le dernier jour de chaque mois, à 18 heures::

            Mois(jour=31, heure=18)
    """

    jour: int
    heure: int
    minute: int = 0

    def __post_init__(self) -> None:
        """Refuse un jour ou une heure qui n'existe pas.

        Raises:
            ValueError: Le jour n'est pas entre 1 et 31, ou l'heure n'existe pas.
        """
        time(self.heure, self.minute)
        if not 1 <= self.jour <= 31:
            raise ValueError("le jour va de 1 à 31")

    def suivant(self, apres: datetime, fuseau: ZoneInfo) -> datetime:
        """Donne la prochaine fois.

        Args:
            apres: Date après laquelle chercher.
            fuseau: Fuseau du lieu.

        Returns:
            Ce mois-ci si le moment n'est pas passé, sinon le mois suivant.
        """
        premier = apres.astimezone(fuseau).date().replace(day=1)
        while True:
            dernier = calendar.monthrange(premier.year, premier.month)[1]
            jour = premier.replace(day=min(self.jour, dernier))
            if (fois := _a(jour, self.heure, self.minute, fuseau)) > apres:
                return fois
            premier = premier.replace(day=dernier) + timedelta(days=1)


def _a(jour: date, heure: int, minute: int, fuseau: ZoneInfo) -> datetime:
    """Donne le moment où une horloge du lieu montre cette heure.

    Args:
        jour: Le jour, au lieu.
        heure: L'heure.
        minute: La minute.
        fuseau: Le fuseau du lieu.

    Returns:
        Le moment, en UTC. Une heure sautée au passage à l'heure d'été donne celle d'après.
    """
    return datetime.combine(jour, time(heure, minute), fuseau).astimezone(UTC)
