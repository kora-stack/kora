# Types issus de contrats/utilisateurs.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field


class EtatDuCompte(StrEnum):
    """
    Invité : la personne n'a pas encore de mot de passe. Bloqué : trop d'échecs, il lui faut un nouveau lien.
    """

    invite = 'invite'
    actif = 'actif'
    bloque = 'bloque'
    desactive = 'desactive'


class Utilisateur(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    email: str
    nom: str
    """
    Vide si la personne ne l'a pas encore donné.
    """
    role: str
    """
    Clé du rôle.
    """
    nom_du_role: str
    etat: EtatDuCompte
    double_active: bool
    """
    La double authentification est en place.
    """
    moi: bool
    """
    C'est la personne qui demande.
    """
    modifiable: bool
    """
    Faux si elle a des droits que l'on n'a pas.
    """


class RoleADonner(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    cle: str
    nom: str


class Invitation(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    email: Annotated[str, Field(max_length=254)]
    role: Annotated[str, Field(max_length=60)]
    """
    Clé du rôle à donner.
    """


class ChangementDeRole(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    role: Annotated[str, Field(max_length=60)]
    """
    Clé du rôle à donner.
    """


class Activation(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    actif: bool


class LienAEnvoyer(Forme):
    """
    Lien montré une seule fois. L'application ne l'envoie pas elle-même.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    email: str
    chemin: str
    """
    S'ajoute à l'adresse de l'application. Il contient le jeton.
    """
    expire_le: AwareDatetime


class Utilisateurs(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre de personnes trouvées, toutes pages comprises.
    """
    pages: int
    """
    Nombre de pages. 0 si personne n'est trouvé.
    """
    elements: list[Utilisateur]
