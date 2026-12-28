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
    roles: Annotated[list[str], Field(max_length=50, min_length=1)]
    """
    Clés de tous les rôles à donner, au moins un.
    """


class ChangementDeRoles(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    roles: Annotated[list[str], Field(max_length=50, min_length=1)]
    """
    Clés de tous les rôles à donner, au moins un. Un autre est retiré.
    """
    avant: Annotated[list[str] | None, Field(max_length=1000)] = None
    """
    Clés des rôles que la page montrait. S'ils ont changé depuis, rien n'est fait : un rôle donné entre-temps par quelqu'un d'autre serait retiré sans que personne ne le voie. Sans ce champ, rien n'est comparé.
    """


class Activation(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    actif: bool


class LienAEnvoyer(Forme):
    """
    Lien montré une seule fois.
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
    envoye: bool
    """
    Vrai s'il part aussi par e-mail à cette personne. Faux pour un téléphone perdu, ou si l'application n'a pas de boîte d'envoi ou de domaine : il est alors à envoyer autrement.
    """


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
    roles: list[RoleADonner]
    """
    Ses rôles, dans l'ordre où elle les a reçus. Leurs droits s'ajoutent.
    """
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
