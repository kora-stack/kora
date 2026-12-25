"""Heure de l'application.

Tout le code la demande ici, jamais à « datetime.now » : un test peut ainsi
avancer le temps sans attendre.
"""

from datetime import UTC, datetime


def maintenant() -> datetime:
    """Donne l'heure actuelle.

    À appeler par son module, « horloge.maintenant() » : c'est là que les tests la
    remplacent (montage « horloge » de tests/conftest.py).

    Returns:
        L'heure, avec son fuseau (UTC).
    """
    return datetime.now(UTC)
