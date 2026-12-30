# Types issus de contrats/validation.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field

from . import commun


class Choix(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    valeur: str
    nom: str


class Somme(Forme):
    """
    Une somme d'argent qui choisit les étapes, en plus d'un choix.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    champ: str
    """
    Son nom, comme « Montant ».
    """
    valeur: Decimal | None
    """
    null si elle n'est pas remplie.
    """


class SaSaisie(StrEnum):
    """
    Ce que peut faire une personne sur ce qu'elle a saisi elle-même : jamais décider, décider si personne d'autre ne le peut, ou décider jusqu'à « plafond ».
    """

    jamais = 'jamais'
    seule = 'seule'
    plafond = 'plafond'


class Etape(Forme):
    """
    Un accord à obtenir. Celui d'une seule personne suffit.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    """
    Ce que la page en dit, comme « Comptabilité ».
    """
    roles: Annotated[list[str], Field(max_length=100)]
    """
    Clés des rôles qui décident.
    """
    comptes: Annotated[list[UUID], Field(max_length=100)]
    """
    Personnes qui décident, en plus des rôles.
    """
    meme_equipe: bool
    """
    Vrai si un rôle ne décide que pour son équipe.
    """
    sa_saisie: SaSaisie
    """
    Ce que peut faire une personne sur ce qu'elle a saisi elle-même : jamais décider, décider si personne d'autre ne le peut, ou décider jusqu'à « plafond ».
    """
    plafond: Decimal | None
    document: Annotated[str | None, Field(max_length=100)]
    """
    Champ de fichiers qui doit en contenir un avant l'envoi. null si l'étape n'en exige pas.
    """


class Personne(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    nom: str
    """
    Vide si la personne ne l'a pas encore donné.
    """
    email: str


class Decideur(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: str
    """
    Clé du rôle, ou identifiant du compte.
    """
    nom: str


class PlaceDansUnRemplacement(StrEnum):
    """
    Ce que la personne connectée est dans ce remplacement.
    """

    absent = 'absent'
    remplacant = 'remplacant'
    aucun = 'aucun'


class RemplacementSaisi(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    absent: UUID | None
    """
    Personne absente. null pour soi-même.
    """
    remplacant: UUID
    du: AwareDatetime
    """
    Premier moment, dans un an au plus.
    """
    jusqu_a: AwareDatetime
    """
    Moment où cela s'arrête, exclu. Un an après « du », au plus.
    """


class EtapeEssayee(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    personnes: list[str]
    """
    Celles qui pourraient décider, cinq au plus.
    """
    nombre: int
    """
    Combien elles sont. 0, la demande resterait bloquée à cette étape.
    """


class DocumentManquant(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    """
    Nom du champ à remplir, comme « Devis ».
    """
    etape: str
    """
    Étape qui l'exige.
    """


class EtatDeLElement(StrEnum):
    en_preparation = 'en_preparation'
    a_valider = 'a_valider'
    validee = 'validee'
    refusee = 'refusee'


class EtapeBloquee(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    titre: str
    """
    Nom du module.
    """
    etape: str
    auteurs: list[str]
    """
    Personnes dont la saisie resterait bloquée, cinq au plus. Vide si personne ne peut valider, qui que soit l'auteur.
    """
    nombre: int
    """
    Combien elles sont.
    """
    partis: list[str]
    """
    Personnes que l'étape nomme, et qui ne peuvent pas se connecter.
    """


class DemandeEnAttente(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    titre: str
    """
    Nom du module.
    """
    adresse: str
    """
    Page du module, comme « /depenses/ ».
    """
    element: UUID
    nom: str
    """
    Nom de l'élément à l'envoi.
    """
    champ: str
    """
    Nom du champ qui a choisi les étapes, comme « Montant ».
    """
    valeur: str
    """
    Son montant, ou le nom de son choix.
    """
    choix: bool
    """
    Faux si « valeur » est une somme d'argent.
    """
    somme: Somme | None
    """
    La somme qui a compté en plus du choix, ou null.
    """
    etape: str
    """
    Nom de l'étape en cours.
    """
    envoyee_le: AwareDatetime
    envoyee_par: str | None
    """
    Nom de qui l'a envoyée. null si l'application a agi seule.
    """
    remplace: str | None
    """
    Nom de la personne absente à la place de qui elle déciderait, ou null.
    """


class Geste(StrEnum):
    valide = 'valide'
    renvoie = 'renvoie'
    refuse = 'refuse'
    reprend = 'reprend'
    rouvre = 'rouvre'


class Etat(StrEnum):
    a_valider = 'a_valider'
    validee = 'validee'
    refusee = 'refusee'
    renvoyee = 'renvoyee'
    reprise = 'reprise'
    rouverte = 'rouverte'


class Reponse(StrEnum):
    """
    Ce que répond une personne dont l'étape attend la décision.
    """

    valide = 'valide'
    renvoie = 'renvoie'
    refuse = 'refuse'


class Decision(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    etape: int
    geste: Geste
    motif: str | None
    le: AwareDatetime
    par: str | None
    a_la_place_de: str | None
    """
    Nom de la personne absente qu'elle remplaçait, ou null.
    """


class DecisionSaisie(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    geste: Reponse
    etape: Annotated[int, Field(ge=1, le=2147483647)]
    """
    Numéro de l'étape que la personne a sous les yeux.
    """
    motif: Annotated[str | None, Field(max_length=10000)]
    """
    Pourquoi. Obligatoire pour renvoyer et refuser.
    """


class Reouverture(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    etat: Etat
    """
    État de la demande que la personne a sous les yeux.
    """
    etape: Annotated[int, Field(ge=1, le=2147483647)]
    """
    Numéro de l'étape qu'elle a sous les yeux.
    """
    motif: Annotated[str, Field(max_length=10000)]


class Tranche(Forme):
    """
    Les étapes d'une partie des éléments.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    jusqu_a: Decimal | None
    """
    Montant jusqu'où elle vaut, compris. null pour la dernière, qui vaut pour tout ce qui dépasse, et pour une liste de choix seule. Avec un choix et une somme, les parties d'un même choix se suivent, et sa dernière est null.
    """
    valeur: str | None
    """
    Pour une liste de choix, celui à qui elle vaut. null pour un montant.
    """
    etapes: Annotated[list[Etape], Field(max_length=100)]


class Personnes(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    pages: int
    elements: list[Personne]


class Remplacement(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    absent: Decideur
    """
    Personne absente.
    """
    remplacant: Decideur
    """
    Personne qui décide à sa place.
    """
    moi: PlaceDansUnRemplacement
    du: AwareDatetime
    jusqu_a: AwareDatetime
    """
    Moment où cela s'arrête, exclu.
    """
    choisi_par: str | None
    """
    Nom de qui l'a demandé.
    """
    ne_voit_pas: list[str]
    """
    Modules où la personne absente décide, et que son remplaçant n'a pas le droit de voir. Il n'y décidera pas.
    """
    voit_son_equipe: list[str]
    """
    Modules où la personne absente décide, et où son remplaçant ne voit que ce que son équipe a ajouté. Il ne décidera que pour elle.
    """


class EssaiSaisi(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    tranches: Annotated[list[Tranche], Field(max_length=100)]
    """
    Le circuit à essayer, enregistré ou non.
    """
    valeur: Annotated[str, Field(max_length=200)]
    """
    Un montant, ou l'un des choix.
    """
    montant: Decimal | None = None
    """
    La somme, si le circuit suit un choix et une somme. null pour un élément qui n'en a pas : refusé si les étapes de ce choix en dépendent.
    """
    compte: UUID | None
    """
    Personne qui saisirait et enverrait l'élément. null pour soi-même.
    """


class VersionDuCircuit(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    numero: int
    tranches: list[Tranche]
    noms: list[Decideur]
    suivi: commun.Suivi


class DemandesListe(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre de demandes qui attendent la personne, 1000 au plus.
    """
    pages: int
    elements: list[DemandeEnAttente]


class Blocages(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    etapes: list[EtapeBloquee]
    demandes: list[DemandeEnAttente]
    """
    Les plus anciennes demandes bloquées, 20 au plus, parmi celles dont la personne voit l'élément.
    """
    nombre: int
    """
    Combien sont bloquées parmi les 1000 plus anciennes en cours, visibles ou non.
    """


class Demande(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    titre: str
    adresse: str
    element: UUID
    nom: str
    champ: str
    valeur: str
    choix: bool
    somme: Somme | None
    etat: Etat
    etape: int
    """
    Numéro de l'étape en cours, ou de la dernière. À rendre avec sa décision.
    """
    etapes: list[str]
    """
    Nom de chaque étape, dans l'ordre.
    """
    attend: list[str]
    """
    Personnes qui peuvent décider maintenant, cinq au plus. Un remplaçant y est écrit « Awa (pour Mariam) ». Vide hors de « a_valider ».
    """
    nombre: int
    """
    Combien elles sont. 0 pour une demande « a_valider » veut dire qu'elle est bloquée.
    """
    envoyee_le: AwareDatetime
    envoyee_par: str | None
    decisions: list[Decision]
    """
    Ce qui a été décidé, dans l'ordre.
    """
    gestes: list[Geste]
    """
    Ce que la personne peut faire maintenant.
    """
    refus: str | None
    """
    Pourquoi elle ne peut pas décider, si la demande est à valider.
    """
    remplace: str | None
    """
    Nom de la personne absente à la place de qui elle déciderait, ou null.
    """


class CircuitPropose(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    tranches: list[Tranche]
    """
    Vide si un rôle manque.
    """
    noms: list[Decideur]
    """
    Nom de chaque rôle cité dans ces étapes.
    """
    nouveau: bool
    """
    Vrai si ce circuit n'a jamais eu ces étapes-là. Faux si le client les a eues, puis changées, ou si un rôle manque.
    """
    absents: list[str]
    """
    Rôles que ces étapes demandent, et que le client a supprimés.
    """


class CircuitSaisi(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    version: Annotated[int, Field(ge=0, le=2147483646)]
    """
    Version que la page montrait. 0 pour un premier réglage.
    """
    tranches: Annotated[list[Tranche], Field(max_length=100)]


class Remplacements(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    peut_decider: bool
    """
    Vrai si un circuit, ou une demande en cours, désigne la personne. Se faire remplacer lui sert donc.
    """
    tous: bool
    """
    Vrai si elle peut faire remplacer n'importe qui.
    """
    elements: list[Remplacement]


class ElementDansSonCircuit(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    etat: EtatDeLElement
    version: int
    """
    Version de l'élément. L'envoi la donne, et part avec ce qui est montré ici.
    """
    champ: str
    """
    Nom du champ qui choisit les étapes, comme « Montant ».
    """
    valeur: str | None
    """
    Ce montant, ou le nom de ce choix. null s'il n'est pas rempli.
    """
    choix: bool
    """
    Vrai pour un choix, faux pour une somme d'argent.
    """
    somme: Somme | None
    """
    La somme qui compte en plus du choix. null si un seul champ choisit.
    """
    somme_a_remplir: bool
    """
    Vrai si cette somme est vide alors que les étapes en dépendent : l'envoi serait refusé.
    """
    manquants: list[DocumentManquant]
    """
    Documents à joindre avant l'envoi. Vide si l'élément n'est pas en préparation.
    """
    peut_envoyer: bool
    """
    Vrai si la personne peut l'envoyer maintenant.
    """
    demandes: list[Demande]
    """
    Ses 20 dernières demandes, la plus récente d'abord.
    """


class CircuitDuModule(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    module: str
    """
    À donner aux autres adresses de ce contrat.
    """
    titre: str
    """
    Nom du module, comme « Dépenses ».
    """
    champ: str
    """
    Nom du champ qui choisit les étapes, comme « Montant ».
    """
    choix: list[Choix] | None
    """
    Les valeurs de ce champ. null s'il s'agit d'une somme d'argent.
    """
    somme: str | None
    """
    Nom de la somme d'argent qui compte en plus du choix, comme « Montant ». Chaque choix a alors ses limites. null si un seul champ choisit les étapes.
    """
    documents: list[Choix]
    """
    Champs de fichiers qu'une étape peut exiger, comme « Devis ». Un champ réservé à un droit n'y est pas.
    """
    version: int
    """
    0 si personne ne l'a encore réglé. Rien ne peut alors être envoyé.
    """
    tranches: list[Tranche]
    noms: list[Decideur]
    """
    Nom de chaque rôle et de chaque personne cités dans les étapes.
    """
    propose: CircuitPropose | None
    """
    Les étapes que l'application donnerait aujourd'hui, si le client l'acceptait. null si c'est déjà pareil, ou si elle ne propose rien pour ce module.
    """


class Circuits(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    circuits: list[CircuitDuModule]
    roles: list[Decideur]
    """
    Les rôles à choisir dans une étape. Vide si la personne ne règle aucun circuit.
    """
