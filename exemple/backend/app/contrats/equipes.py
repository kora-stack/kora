# Types issus de contrats/equipes.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import ConfigDict, Field


class Equipe(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    membres: int
    """
    Combien de personnes en font partie, comptes désactivés compris.
    """


class EquipeSaisie(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: Annotated[str, Field(max_length=200)]


class Membre(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    """
    Vide si la personne ne l'a pas encore donné.
    """
    email: str
    actif: bool
    """
    Faux pour un compte désactivé. L'équipe voit encore ce qu'il a ajouté.
    """


class Equipes(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre d'équipes trouvées, toutes pages comprises.
    """
    pages: int
    """
    Nombre de pages. 0 si aucune n'est trouvée.
    """
    elements: list[Equipe]


class Membres(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre de personnes, toutes pages comprises.
    """
    pages: int
    """
    Nombre de pages. 0 si l'équipe est vide.
    """
    elements: list[Membre]
