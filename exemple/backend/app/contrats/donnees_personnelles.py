# Types issus de contrats/donnees_personnelles.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import ConfigDict, Field


class PersonneCherchee(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    recherche: Annotated[str, Field(max_length=200, min_length=2)]
    """
    Un nom, un téléphone ou un e-mail. Tous les mots doivent être dans la fiche.
    """


class ChampPersonnel(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    libelle: str
    valeur: str
    """
    La valeur, écrite comme on la lit.
    """


class FichierPersonnel(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    libelle: str
    """
    Nom du champ.
    """
    nom: str
    """
    Nom du fichier.
    """


class FichesEffacees(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    fiches: int
    """
    Nombre de fiches vidées.
    """
    fichiers_restants: int
    """
    Fichiers joints que le stockage n'a pas encore supprimés. Plus rien n'y mène, et l'application réessaie seule.
    """


class FicheChoisie(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    source: Annotated[str, Field(max_length=63)]
    id: UUID


class FichePersonnelle(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    source: str
    """
    Table où est la fiche.
    """
    id: UUID
    module: str
    """
    Nom du module.
    """
    nom: str | None
    """
    Ce qui nomme la fiche. Null si l'on n'a pas le droit de le voir.
    """
    supprimee: bool
    """
    Vrai si elle est dans la corbeille.
    """
    champs: list[ChampPersonnel]
    """
    Ses champs personnels remplis.
    """
    fichiers: list[FichierPersonnel]
    """
    Les fichiers joints à ses champs personnels.
    """


class FichesChoisies(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    fiches: Annotated[list[FicheChoisie], Field(max_length=200, min_length=1)]


class FichesTrouvees(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    fiches: list[FichePersonnelle]
    """
    50 au plus par module.
    """
    suites: list[str]
    """
    Noms des modules qui ont d'autres fiches. Un mot de plus les ferait paraître.
    """
    absents: list[str]
    """
    Noms des modules qui n'ont pas pu répondre. Rien ne dit que la personne n'y est pas.
    """
    reserves: list[str]
    """
    Champs personnels que l'on n'a pas le droit de voir. Rien n'y a été cherché.
    """
