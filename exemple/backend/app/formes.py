"""Texte qui suit une forme, comme une plaque : « AA-000-AA ».

Dans une forme, « A » est une lettre et « 0 » un chiffre. Le reste s'écrit tel quel : « CI-0000 »
commence toujours par « CI ». La page a la même règle, dans « frontend/src/lib/formes.ts » : changez
les deux ensemble. Un champ passe par « Controle » (app/saisie.py), qui dit à la personne quoi
écrire.
"""

import re
from itertools import groupby
from string import ascii_uppercase, digits
from typing import Final

_SEPARATEURS: Final = re.compile(
    r"[ \t\u00a0\u00ad\u2009\u200b-\u200f\u2010-\u2015\u202a-\u202f\u2060\u2212\ufeff./_#-]"
)
"""Ce qui sépare les groupes, et ce qu'un copier-coller laisse sans que rien le montre. Une personne
l'oublie, ou écrit un autre tiret : il ne compte pas."""

_PLACES: Final = {"A": ascii_uppercase, "0": digits}
"""Ce qu'admet chaque place d'une forme."""


def lire_une_forme(texte: str, forme: str) -> str | None:
    """Écrit un texte comme sa forme le demande.

    Seuls les lettres et les chiffres comptent, dans l'ordre : deux écritures d'une même plaque
    donnent la même valeur. Une lettre va de A à Z, sans accent.

    Args:
        texte: Ce qui a été saisi.
        forme: La forme, comme « AA-000-AA ».

    Returns:
        Le texte en majuscules, avec les séparateurs de la forme, ou None s'il ne la suit pas.

    Example:
        >>> lire_une_forme("ab 123 cd", "AA-000-AA")
        'AB-123-CD'
    """
    signes = _SEPARATEURS.sub("", texte)
    # D'abord l'alphabet : la majuscule de « ß » s'écrit « SS ».
    if not re.fullmatch("[A-Za-z0-9]+", signes):
        return None
    signes = signes.upper()
    places = _SEPARATEURS.sub("", forme)
    if len(signes) != len(places) or not all(
        signe in _PLACES.get(place, place) for signe, place in zip(signes, places, strict=True)
    ):
        return None
    suite = iter(signes)
    return "".join(place if _SEPARATEURS.match(place) else next(suite) for place in forme)


def exemple_de_forme(forme: str) -> str:
    """Donne une valeur de cette forme, pour montrer à une personne quoi écrire.

    Args:
        forme: La forme, comme « AA-000-AA ».

    Returns:
        La valeur, comme « AB-123-CD » : les lettres et les chiffres s'y suivent.
    """
    lettres = iter(ascii_uppercase * 2)
    chiffres = iter("1234567890" * 3)
    return "".join(
        next(lettres) if place == "A" else next(chiffres) if place == "0" else place
        for place in forme
    )


def decrire_une_forme(forme: str) -> str:
    """Compte les lettres et les chiffres de chaque groupe.

    Args:
        forme: La forme, comme « CI-0000 ».

    Returns:
        Par exemple « « CI », 4 chiffres ».
    """
    groupes: list[str] = []
    for genre, suite in groupby(forme, _genre_de_place):
        ecrit = "".join(suite)
        nom = {"A": "lettre", "0": "chiffre"}.get(genre)
        if nom:
            groupes.append(f"{len(ecrit)} {nom}{'s' if len(ecrit) > 1 else ''}")
        elif genre:
            groupes.append(f"« {ecrit} »")
    return ", ".join(groupes)


def _genre_de_place(place: str) -> str:
    """Dit de quel genre est une place d'une forme.

    Args:
        place: Un signe de la forme.

    Returns:
        « A », « 0 », « fixe » pour un signe écrit tel quel, ou un texte vide pour un séparateur.
    """
    if place in _PLACES:
        return place
    return "" if _SEPARATEURS.match(place) else "fixe"


def numeroter_une_forme(forme: str, rang: int) -> str:
    """Invente la valeur numéro « rang » d'une forme, pour des exemples et des tests.

    Args:
        forme: La forme, comme « AA-000-AA ».
        rang: Numéro de la valeur. Deux numéros qui se suivent donnent deux valeurs. Après la
            dernière, la suite reprend au début.

    Returns:
        La valeur : « AA-000-AB » pour 1, « AA-000-BA » pour 26.
    """
    signes: list[str] = []
    for place in reversed(forme):
        choix = _PLACES.get(place, place)
        rang, reste = divmod(rang, len(choix))
        signes.append(choix[reste])
    return "".join(reversed(signes))
