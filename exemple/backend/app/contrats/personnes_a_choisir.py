# Types issus de contrats/personnes_a_choisir.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from uuid import UUID

from app.forme import Forme
from pydantic import ConfigDict


class PersonneAChoisir(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    precision: str | None
    """
    Son adresse, seulement si une autre personne porte le même nom. Sinon, null.
    """


class PersonnesAChoisir(Forme):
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
    elements: list[PersonneAChoisir]
