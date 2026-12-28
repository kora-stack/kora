# Types issus de contrats/alertes.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from app.forme import Forme
from pydantic import ConfigDict


class AccesAuDirect(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    jeton: str | None
    """
    À montrer au wrapper en ouvrant la connexion. Vide si personne n'envoie d'alertes, comme sous « kora dev ».
    """
