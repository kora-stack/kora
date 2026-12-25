# Types issus de contrats/systeme.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Literal

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict


class EtatDeLaBase(StrEnum):
    """
    Disponibilité de la base de données. La raison d'une panne est dans le journal, jamais ici : la route est publique.
    """

    prete = 'prete'
    indisponible = 'indisponible'


class Etat(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    etat: Literal['pret']
    base: EtatDeLaBase
    heure: AwareDatetime
    """
    Heure du serveur, en temps universel.
    """
