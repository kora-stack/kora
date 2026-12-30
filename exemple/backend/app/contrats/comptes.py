# Types issus de contrats/comptes.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field

from . import commun


class CeQuiManque(StrEnum):
    """
    Prochaine étape avant de se servir de l'application : se connecter, donner le code du téléphone, activer la double authentification qu'un rôle exige, ou rien.
    """

    connexion = 'connexion'
    code = 'code'
    protection = 'protection'
    rien = 'rien'


class Telephone(Forme):
    """
    Ce que le développeur a réglé pour l'application installée, dans app/projet.py. Absent, elle est éteinte.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    installable: bool
    """
    L'application peut s'installer, et ses menus sont en bas d'un téléphone.
    """
    menus: list[str]
    """
    Adresses des menus à mettre en bas, dans l'ordre. Vide, les premiers du menu.
    """


class MonCompte(Forme):
    """
    Le compte connecté.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    """
    Son compte. Il ne change jamais, au contraire de l'adresse : c'est sous lui que la page range ce qu'elle garde dans le navigateur.
    """
    email: str
    nom: str
    roles: list[str]
    """
    Noms de ses rôles, à montrer.
    """
    droits: list[str]
    """
    Droits que ses rôles donnent. La page s'en sert pour ne montrer que ce qui est permis ; l'API contrôle toujours.
    """
    limites: list[commun.Limite]
    """
    Ceux de ces droits qui ne valent pas pour tous les éléments.
    """
    double_active: bool
    """
    La double authentification est en place.
    """
    double_obligatoire: bool
    """
    Un de ses rôles l'exige, elle ne se retire pas.
    """
    codes_restants: int | None
    """
    Codes de secours qui n'ont pas servi, ou null si la base est arrêtée.
    """


class Identifiants(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    email: Annotated[str, Field(max_length=254)]
    mot_de_passe: str


class CodeSaisi(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    code: Annotated[str, Field(max_length=64)]
    """
    Six chiffres, ou un code de secours. Espaces et tirets sont ignorés.
    """


class Preuve(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    mot_de_passe: str


class NouveauMotDePasse(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    mot_de_passe: str
    """
    12 caractères au moins. Un refus dit pourquoi.
    """


class LienRecu(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    jeton: Annotated[str, Field(max_length=100)]


class LienLu(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    email: str
    nom: str
    """
    Vide si la personne ne l'a pas encore donné.
    """


class Oubli(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    par_courriel: bool
    """
    Vrai si l'application envoie le lien par e-mail.
    """


class AdresseOubliee(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    email: Annotated[str, Field(max_length=254, min_length=1)]


class EmploiDuLien(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    jeton: Annotated[str, Field(max_length=100)]
    nom: Annotated[str, Field(max_length=200, min_length=1)]
    mot_de_passe: str


class Navigateur(Forme):
    """
    Un navigateur où l'on est connecté.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    adresse: str
    navigateur: str
    cree_le: AwareDatetime
    vue_le: AwareDatetime
    courant: bool
    """
    C'est celui d'où vient la demande.
    """


class ReglageDuTelephone(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    image: str
    """
    Image à scanner, écrite dans l'adresse elle-même. Elle contient le secret.
    """
    secret: str
    """
    Le même secret, à recopier si l'image ne se scanne pas.
    """


class CodesDeSecours(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    codes: list[str]


class SessionCourante(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    manque: CeQuiManque
    compte: MonCompte | None
    """
    Le compte, ou null tant que la connexion n'est pas complète.
    """
    secours: bool
    """
    La base de données est arrêtée : la personne garde ses droits, mais rien ne peut être enregistré.
    """
    telephone: Telephone | None = None
