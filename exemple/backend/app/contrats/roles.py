# Types issus de contrats/roles.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Annotated

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field

from . import commun


class Portee(StrEnum):
    """
    Portée la plus large que l'on peut donner : la sienne. « fixe » si ce droit ne se limite pas.
    """

    fixe = 'fixe'
    siennes = 'siennes'
    equipe = 'equipe'
    toutes = 'toutes'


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
    portee: Portee
    """
    Portée la plus large que l'on peut donner : la sienne. « fixe » si ce droit ne se limite pas.
    """


class RolePropose(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    droits: list[str]
    """
    Tous les droits proposés.
    """
    limites: list[commun.Limite]
    """
    Ceux de ces droits qui ne vaudraient pas pour tous les éléments.
    """
    nouveau: bool
    """
    Vrai si ce rôle n'a jamais eu ces droits-là. Faux si le client les a eus, puis changés.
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
    limites: Annotated[list[commun.Limite] | None, Field(max_length=1000)] = None
    """
    Portée des droits qui ne valent pas pour tous les éléments. Sans ce champ, les limites déjà posées restent.
    """


class RoleModifie(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: Annotated[str, Field(max_length=200)]
    droits: Annotated[list[str], Field(max_length=1000)]
    """
    Tous les droits du rôle. Ceux qui n'y sont pas lui sont retirés.
    """
    limites: Annotated[list[commun.Limite] | None, Field(max_length=1000)] = None
    """
    Portée des droits qui ne valent pas pour tous les éléments. Sans ce champ, les limites déjà posées restent.
    """
    version: Annotated[int | None, Field(ge=0, le=2147483647)] = None
    """
    Version que la page montrait. Si quelqu'un a changé le rôle depuis, rien n'est fait. Sans ce champ, rien n'est comparé.
    """


class Reste(StrEnum):
    """
    Éléments pour lesquels ces personnes auraient encore ce droit. « rien » : elles le perdraient.
    """

    rien = 'rien'
    siennes = 'siennes'
    equipe = 'equipe'


class DroitPerdu(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    phrase: str
    """
    Ce que le droit permet, à montrer.
    """
    reste: Reste
    """
    Éléments pour lesquels ces personnes auraient encore ce droit. « rien » : elles le perdraient.
    """
    noms: list[str]
    """
    Cinq au plus de ceux qui le perdraient, par ordre alphabétique.
    """
    nombre: int
    """
    Combien le perdraient. Un compte désactivé n'est pas compté.
    """
    moi: bool
    """
    La personne connectée en fait partie.
    """
    administrateurs_seuls: bool
    """
    Après, seuls les administrateurs l'auraient encore.
    """


class VersionDuRole(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    numero: int
    nom: str
    droits: list[str]
    """
    Noms de ses droits. L'un d'eux a pu disparaître de l'application depuis.
    """
    limites: list[commun.Limite]
    """
    Ceux de ces droits qui ne valaient pas pour tous les éléments.
    """
    le: AwareDatetime | None
    """
    Vide pour un rôle créé avant que ses versions soient gardées.
    """
    auteur: str | None
    """
    Nom de qui l'a enregistrée. Vide si l'application a agi seule.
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
    limites: list[commun.Limite]
    """
    Ceux de ces droits qui ne valent pas pour tous les éléments.
    """
    comptes: int
    """
    Personnes qui l'ont, même désactivées.
    """
    modifiable: bool
    """
    Faux s'il est fourni, ou s'il a un droit que l'on n'a pas.
    """
    version: int
    """
    Numéro de sa dernière version. 0 pour un rôle fourni.
    """
    propose: RolePropose | None
    """
    Ce que l'application lui donnerait aujourd'hui, si le client l'acceptait. null si c'est déjà pareil, si elle ne propose rien pour lui, ou si vous ne pouvez pas le modifier.
    """
