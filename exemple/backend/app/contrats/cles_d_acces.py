# Types issus de contrats/cles_d_acces.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field


class DefiASigner(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    defi: str
    domaine: str
    """
    Nom du serveur. La clé ne sert qu'à lui.
    """
    cles: list[str]
    """
    Numéros des clés permises. Vide si l'appareil choisit parmi les siennes.
    """


class CleACreer(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    defi: str
    domaine: str
    application: str
    """
    Nom de l'application, que l'appareil montre.
    """
    personne: str
    """
    Numéro du compte, que l'appareil range avec la clé.
    """
    email: str
    nom: str
    algorithmes: list[int]
    """
    Sortes de signature acceptées, de la préférée à la dernière (numéros COSE).
    """
    deja: list[str]
    """
    Clés que la personne a déjà. Un appareil qui en tient une n'en crée pas d'autre.
    """


class CreationDeCle(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: Annotated[str, Field(max_length=60, min_length=1)]
    """
    Nom de la clé, pour la reconnaître dans la liste.
    """
    client: Annotated[str, Field(max_length=8000, min_length=1)]
    """
    Ce que le navigateur a signé, dont le défi et l'adresse de la page.
    """
    attestation: Annotated[str, Field(max_length=40000, min_length=1)]
    """
    La clé publique et son numéro, écrits par l'appareil.
    """


class SignatureDeCle(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    cle: Annotated[str, Field(max_length=1400, min_length=1)]
    """
    Numéro de la clé employée.
    """
    client: Annotated[str, Field(max_length=8000, min_length=1)]
    """
    Ce que le navigateur a signé, dont le défi et l'adresse de la page.
    """
    appareil: Annotated[str, Field(max_length=8000, min_length=1)]
    """
    Ce que l'appareil a signé, dont la vérification de la personne.
    """
    signature: Annotated[str, Field(max_length=4000, min_length=1)]
    personne: Annotated[str | None, Field(max_length=100)]
    """
    Numéro du compte rangé avec la clé, si l'appareil le donne.
    """


class CleDAcces(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    domaine: str
    """
    Nom du serveur où elle a été créée.
    """
    ici: bool
    """
    Elle marche à l'adresse où la page est ouverte.
    """
    cree_le: AwareDatetime
    employee_le: AwareDatetime | None
    """
    Date de sa dernière utilisation, ou null.
    """
