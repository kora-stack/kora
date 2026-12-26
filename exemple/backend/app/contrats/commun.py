# Types issus de contrats/commun.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict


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


class Suivi(Forme):
    """
    Qui a ajouté un élément, qui l'a changé en dernier, qui l'a supprimé, et quand. La base l'écrit elle-même : aucune demande ne peut le donner.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    ajoute_le: AwareDatetime | None
    """
    Date de l'ajout. null pour un élément d'avant ce suivi.
    """
    ajoute_par: str | None
    """
    Nom de qui l'a ajouté. null si l'application a agi seule, ou si on ne le sait pas.
    """
    modifie_le: AwareDatetime | None
    """
    Date du dernier changement. null s'il n'y en a pas eu.
    """
    modifie_par: str | None
    """
    Nom de qui l'a fait. null si l'application a agi seule.
    """
    supprime_le: AwareDatetime | None
    """
    Date de la suppression. null hors de la corbeille.
    """
    supprime_par: str | None
    """
    Nom de qui l'a supprimé. null si l'application a agi seule.
    """
    efface_le: AwareDatetime | None
    """
    Date à partir de laquelle il ne pourra plus revenir. null hors de la corbeille.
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
