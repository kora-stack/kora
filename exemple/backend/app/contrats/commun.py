# Types issus de contrats/commun.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Annotated
from uuid import UUID

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict, Field


class Papier(StrEnum):
    """
    « a4 » : la feuille de bureau. « recu » : le rouleau de 80 mm d'une imprimante de caisse.
    """

    a4 = 'a4'
    recu = 'recu'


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


class Portee(StrEnum):
    """
    « siennes » : les éléments que la personne a ajoutés. « equipe » : aussi ceux des personnes qui partagent une équipe avec elle.
    """

    siennes = 'siennes'
    equipe = 'equipe'


class Limite(Forme):
    """
    Un droit qui ne vaut pas pour tous les éléments.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    droit: str
    """
    Nom du droit, comme « factures.lire ».
    """
    portee: Portee
    """
    « siennes » : les éléments que la personne a ajoutés. « equipe » : aussi ceux des personnes qui partagent une équipe avec elle.
    """


class AQui(StrEnum):
    """
    Qui l'a ajouté, vu de la personne connectée : elle-même, une personne de ses équipes, ou une autre. Vide pour qui n'a aucun droit limité : la réponse est alors la même pour tous, comme avant les portées. « equipe » n'est dit qu'à qui a un droit limité à son équipe. Il n'est pas obligatoire ici pour que les tests d'un module écrits avant lui restent justes.
    """

    moi = 'moi'
    equipe = 'equipe'
    autre = 'autre'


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
    a_qui: AQui | None = None
    """
    Qui l'a ajouté, vu de la personne connectée : elle-même, une personne de ses équipes, ou une autre. Vide pour qui n'a aucun droit limité : la réponse est alors la même pour tous, comme avant les portées. « equipe » n'est dit qu'à qui a un droit limité à son équipe. Il n'est pas obligatoire ici pour que les tests d'un module écrits avant lui restent justes.
    """


class GenreAccepte(Forme):
    """
    Un genre de fichier.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    """
    Son nom pour une personne, comme « image JPEG ».
    """
    mime: str
    """
    Son nom pour un navigateur.
    """
    extensions: list[str]
    """
    Fins de nom qui lui vont, comme « .jpg ».
    """


class Branche(Forme):
    """
    Un élément dans l'arbre de son module, avec de quoi savoir s'il s'ouvre.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    """
    Son identifiant.
    """
    nom: str
    """
    Ce qui le nomme.
    """
    dependants: int
    """
    Combien d'éléments en dépendent directement, parmi ceux que la personne peut voir.
    """


class Arbre(Forme):
    """
    Un étage de l'arbre d'un module, page par page, dans l'ordre des noms ou des numéros.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    total: int
    """
    Nombre d'éléments de cet étage, toutes pages comprises.
    """
    pages: int
    """
    Nombre de pages. 0 si l'étage est vide.
    """
    elements: list[Branche]


class DemandeDExport(Forme):
    """
    Ce que la page veut dans un fichier Excel.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    recherche: Annotated[str, Field(max_length=200)]
    """
    Les mots cherchés dans la liste. Vide, tous les éléments que la personne peut voir.
    """


class RefusDImport(Forme):
    """
    Ce qui ne va pas dans un fichier Excel, et où.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    feuille: str
    """
    Nom de la feuille.
    """
    ligne: int | None
    """
    Numéro de la ligne, comme le tableur le montre. Vide si toute la feuille est en cause.
    """
    colonne: str | None
    """
    Titre de la colonne, s'il y en a une en cause.
    """
    raison: str
    """
    Ce qui ne va pas, et quoi y écrire.
    """


class ControleDImport(Forme):
    """
    Ce que donnerait l'import d'un fichier Excel. Rien n'est encore enregistré.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    prets: int
    """
    Éléments qui peuvent être ajoutés.
    """
    a_corriger: int
    """
    Éléments qui ont au moins un refus.
    """
    refus: list[RefusDImport]
    """
    Les premiers refus, dans l'ordre du fichier. S'il y en a un seul, rien ne peut être ajouté.
    """
    refus_en_tout: int
    """
    Nombre de refus, y compris ceux qui ne sont pas donnés.
    """
    remarques: list[str]
    """
    Ce qu'il vaut mieux savoir avant de dire oui, comme un nom qui existe déjà.
    """


class ImportFait(Forme):
    """
    Un import terminé.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    ajoutes: int
    """
    Nombre d'éléments ajoutés.
    """


class FichierJoint(Forme):
    """
    Un fichier joint à un élément, sans son contenu.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    id: UUID
    """
    Son identifiant, à donner au champ qui le reçoit.
    """
    nom: str
    """
    Son nom, dont la fin dit toujours son vrai genre.
    """
    genre: str
    """
    Son type, lu dans son contenu, comme « application/pdf ».
    """
    taille: int
    """
    Sa taille, en octets.
    """
    montrable: bool
    """
    Vrai si le navigateur sait le montrer ; sinon, il se télécharge.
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


class ReglesDeFichier(Forme):
    """
    Ce qu'un champ accepte, à demander avant d'envoyer un fichier.
    """

    model_config = ConfigDict(
        extra='forbid',
    )
    taille: int
    """
    Octets acceptés pour chaque fichier.
    """
    nombre: int
    """
    Fichiers acceptés dans ce champ.
    """
    genres: list[GenreAccepte]
    """
    Genres acceptés.
    """
