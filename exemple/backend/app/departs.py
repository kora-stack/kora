"""Rôles et circuits que l'application donne à chaque client au départ, une seule fois.

Écrit par « kora gen », d'après roles.yaml et circuits.yaml : changez ces fichiers-là, pas celui-ci.
Le client règle ensuite les siens comme il veut, pages « Rôles » et « Circuits ».
app/comptes/departs.py pose les rôles, et app/circuits/departs.py les circuits.
"""

from collections.abc import Mapping
from typing import Final

from app.base.portees import Portee
from app.circuits.regles import Regles

ROLES: Final[Mapping[str, Mapping[str, Portee]]] = {}
"""Les droits de chaque rôle, et les éléments pour lesquels ils valent."""

CIRCUITS: Final[Mapping[str, Regles]] = {}
"""Qui valide dans chaque module. Un rôle y est par son nom : chaque client lui donne sa clé."""
