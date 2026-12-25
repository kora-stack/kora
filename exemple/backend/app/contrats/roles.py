# Types issus de contrats/roles.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from typing import Annotated

from app.forme import Forme
from pydantic import ConfigDict, Field


class DroitDuCatalogue(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    """
    Nom du droit, comme « factures.lire ».
    """
    phrase: str
    """
    Ce qu'il permet, à montrer.
    """
    sensible: bool
    """
    L'avoir exige la double authentification.
    """
    permis: bool
    """
    On l'a soi-même, donc on peut le donner.
    """


class RoleDuClient(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    cle: str
    nom: str
    fourni: bool
    """
    Il vient avec l'application, et ne se modifie pas.
    """
    droits: list[str]
    comptes: int
    """
    Personnes qui l'ont, même désactivées.
    """
    modifiable: bool
    """
    Faux s'il est fourni, ou s'il a un droit que l'on n'a pas.
    """


class RoleSaisi(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: Annotated[str, Field(max_length=200)]
    droits: Annotated[list[str], Field(max_length=1000)]
    """
    Tous les droits du rôle. Ceux qui n'y sont pas lui sont retirés.
    """


class RoleCree(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    cle: str


class ModuleDeDroits(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    titre: str
    droits: list[DroitDuCatalogue]
