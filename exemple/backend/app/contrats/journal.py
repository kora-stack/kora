# Types issus de contrats/journal.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict


class GesteDuJournal(StrEnum):
    """
    Ce qui est arrivé. « fait » est ce qu'un module a noté lui-même.
    """

    ajoute = 'ajoute'
    modifie = 'modifie'
    supprime = 'supprime'
    remis = 'remis'
    efface = 'efface'
    fait = 'fait'


class LigneDuJournal(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    le: AwareDatetime
    auteur: str | None
    """
    Nom de la personne. Null si l'application a agi seule.
    """
    soi: bool
    """
    Vrai si l'élément est le compte de cette personne.
    """
    source: str
    """
    Table dont une ligne a changé.
    """
    element: UUID | None
    """
    Élément dont cette ligne fait partie.
    """
    nom: str | None
    """
    Nom de l'élément ce jour-là. Pour une personne jamais entrée : son adresse.
    """
    fiche: str | None
    """
    Pour une ligne de détail, nom de l'élément dont elle fait partie.
    """
    source_de_la_fiche: str | None
    """
    Table de cet élément.
    """
    geste: GesteDuJournal
    fait: str | None
    """
    Ce qu'un module a noté. Null pour un changement.
    """
    avant: dict[str, str]
    """
    Valeurs d'avant, par colonne. Une valeur vide n'y est pas. Un nombre est un texte, pour rester juste.
    """
    apres: dict[str, str]
    """
    Valeurs d'après, de la même façon. Pour un ajout, toutes celles qui sont remplies.
    """
    caches: list[str]
    """
    Colonnes qui ont changé, et dont la valeur n'est pas gardée.
    """
    noms: dict[str, str]
    """
    Nom de chaque élément désigné par une valeur, par identifiant.
    """


class PersonneDuJournal(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    """
    Son nom, ou son adresse si elle n'est jamais entrée.
    """
    email: str


class PageDuJournal(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    elements: list[LigneDuJournal]
    suite: UUID | None
    """
    À rendre dans « apres » pour lire plus loin. Null s'il n'y a plus rien.
    """


class PersonnesDuJournal(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre de personnes trouvées.
    """
    pages: int
    """
    Nombre de pages.
    """
    elements: list[PersonneDuJournal]
