# Types issus de contrats/commun.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from app.forme import Forme
from pydantic import ConfigDict


class ErreurDeChamp(Forme):
    """
    Un champ refusé, et la raison du refus.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    champ: str
    """
    Emplacement du champ, par exemple « body.montant ».
    """
    message: str
    """
    Raison du refus.
    """


class Probleme(Forme):
    """
    Erreur rendue par l'API, au format RFC 9457.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    type: str
    """
    Adresse qui désigne ce genre d'erreur, ou « about:blank ».
    """
    title: str
    """
    Nom court de l'erreur, toujours le même pour un même genre.
    """
    status: int
    """
    Code HTTP de la réponse.
    """
    detail: str
    """
    Ce qui s'est passé cette fois, en clair.
    """
    reference: str | None = None
    """
    Référence à donner au support. Elle figure aussi dans le journal.
    """
    erreurs: list[ErreurDeChamp] | None = None
    """
    Champs refusés, un par élément.
    """
