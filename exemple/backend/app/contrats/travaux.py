# Types issus de contrats/travaux.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict


class Vue(StrEnum):
    """
    « a_decider » réunit les retards et les échecs, « a_venir » ce qui attend ou se fait, « termines » ce qui est fini ou abandonné.
    """

    a_decider = 'a_decider'
    a_venir = 'a_venir'
    termines = 'termines'


class EtatDuTravail(StrEnum):
    attente = 'attente'
    en_cours = 'en_cours'
    retard = 'retard'
    echec = 'echec'
    fini = 'fini'
    abandonne = 'abandonne'


class TravailSuivi(Forme):
    """
    Un travail. Ses données peuvent nommer une personne, elles ne sont pas données.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    titre: str
    """
    Ce qu'il fait, dit par le module. Son nom dans la file s'il est inconnu.
    """
    etat: EtatDuTravail
    regulier: bool
    """
    Vrai s'il revient de lui-même.
    """
    a_faire_le: AwareDatetime
    """
    Date à partir de laquelle il se fait, ou se refait.
    """
    essais: int
    """
    Nombre d'essais commencés.
    """
    essais_permis: int | None
    """
    Nombre d'essais avant d'arrêter. null si l'application ne le connaît plus.
    """
    erreur: str | None
    """
    Pourquoi le dernier essai a échoué.
    """
    lance_le: AwareDatetime
    lance_par: str | None
    """
    Nom de qui l'a demandé. null si l'application a agi seule.
    """
    fini_le: AwareDatetime | None
    decide_par: str | None
    """
    Nom de qui l'a relancé ou abandonné en dernier.
    """
    a_lire: bool
    """
    Vrai si c'est un e-mail qui se lit ici. Seulement sous « kora dev ».
    """


class MessageLu(Forme):
    """
    Un e-mail, tel que la personne le recevrait.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    a: str
    sujet: str
    texte: str
    bouton: str | None
    """
    Ce que dit son bouton. null s'il n'en a pas.
    """
    page: str | None
    """
    Adresse que son bouton ouvre.
    """


class TravauxListe(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    pages: int
    elements: list[TravailSuivi]
