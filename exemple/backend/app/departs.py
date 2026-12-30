"""Rôles que l'application pose chez chaque client, une seule fois.

Écrit par « kora gen », d'après roles.yaml : changez ce fichier-là, pas celui-ci. Le client change
ensuite ses rôles comme il veut, page « Rôles » ; app/comptes/departs.py les pose.
"""

from collections.abc import Mapping
from typing import Final

from app.base.portees import Portee

ROLES: Final[Mapping[str, Mapping[str, Portee]]] = {}
"""Les droits de chaque rôle, et les éléments pour lesquels ils valent."""
