# Types issus de contrats/recherche_rapide.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from uuid import UUID

from app.forme import Forme
from pydantic import ConfigDict


class ElementTrouve(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    detail: str | None
    """
    De quoi distinguer deux éléments de même nom, comme une ville.
    """


class ResultatsDuModule(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    titre: str
    """
    Nom du module.
    """
    adresse: str
    """
    Page où un élément s'ouvre, comme « /clients/ ».
    """
    elements: list[ElementTrouve]
    """
    Trois éléments au plus. Ceux dont le nom contient les mots viennent d'abord.
    """
    suite: bool
    """
    Vrai s'il y en a d'autres, à chercher dans la page du module.
    """


class Resultats(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    modules: list[ResultatsDuModule]
    """
    Les modules où quelque chose a été trouvé, dans l'ordre du menu.
    """
    cherches: list[str]
    """
    Noms des modules où l'on a cherché, même sans rien y trouver.
    """
    absents: list[str]
    """
    Noms des modules qui n'ont pas pu répondre, à cause d'une erreur ou d'une lenteur.
    """
