"""Document imprimé d'un module : ce qu'il montre, et dans quel ordre.

Un module dit ses pièces dans son « impression.py ». Le reste est ici et dans « rendu.py » :
l'en-tête, les pages, les nombres écrits comme on les lit, et un champ réservé qui n'est montré
qu'à qui peut le voir.

Example:
    Le « impression.py » d'un module de reçus::

        IMPRESSION = Impression(
            "Reçu",
            contrat.Recu,
            "numero",
            (
                Champs((Colonne("Client", "client"), Colonne("Date", "jour"))),
                Tableau("Places", "places", (Colonne("Film", "film"), Colonne("Prix", "prix"))),
                Total("À payer", "montant"),
                Texte("Merci de votre visite."),
            ),
            format=Format.RECU,
        )
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.forme import Forme
from app.impression.entete import Entete, entete_du_projet
from app.tableur.classeur import Colonne, controler_la_colonne, forme_des_lignes


class Format(StrEnum):
    """Papier d'un document."""

    A4 = "a4"
    """La feuille de bureau."""

    RECU = "recu"
    """Le rouleau de 80 mm d'une imprimante de caisse, aussi long qu'il faut."""


@dataclass(frozen=True, slots=True)
class Champs:
    """Des champs de l'élément, chacun avec son titre.

    Attributes:
        colonnes: Les champs, dans l'ordre. Un champ vide n'est pas montré.
        titre: Titre au-dessus d'eux, ou un texte vide.
    """

    colonnes: tuple[Colonne, ...]
    titre: str = ""


@dataclass(frozen=True, slots=True)
class Tableau:
    """Les lignes de l'élément, comme les articles d'une facture.

    Attributes:
        titre: Titre au-dessus d'elles.
        champ: Le champ du contrat qui les porte.
        colonnes: Leurs colonnes. Sur un reçu, la première et la dernière se font face, et les
            autres passent dessous.
        totaux: Champs à additionner sous la dernière ligne.
    """

    titre: str
    champ: str
    colonnes: tuple[Colonne, ...]
    totaux: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Total:
    """Un champ de l'élément mis en avant, comme la somme à payer.

    Attributes:
        titre: Ce qu'il est.
        champ: Le champ.
    """

    titre: str
    champ: str


@dataclass(frozen=True, slots=True)
class Texte:
    """Une phrase toujours la même, comme « Merci de votre visite. ».

    Attributes:
        texte: La phrase.
    """

    texte: str


@dataclass(frozen=True, slots=True)
class Validations:
    """Où en est l'élément, puis qui l'a validé et quand, pour un module qui a un circuit.

    L'état s'imprime toujours : un nom sous une dépense refusée ferait croire qu'elle est acceptée.

    Attributes:
        table: Table du module, comme « depenses ».
        titre: Titre au-dessus d'elles.
        feminin: Vrai pour « une dépense » : « Refusée ».
    """

    table: str
    titre: str = "Validations"
    feminin: bool = False


@dataclass(frozen=True, slots=True)
class Signatures:
    """De la place pour signer à la main.

    Attributes:
        noms: Qui signe, comme « La direction ». Trois au plus tiennent sur une ligne.
    """

    noms: tuple[str, ...]


type Piece = Champs | Tableau | Total | Texte | Validations | Signatures
"""Ce qu'un document sait montrer."""


@dataclass(frozen=True, slots=True)
class Impression:
    """Ce qu'un module imprime pour un élément. À créer une fois, au démarrage.

    Attributes:
        titre: Ce qu'est le document, comme « Facture ».
        forme: Forme d'un élément, tirée du contrat.
        nom: Le champ qui nomme l'élément. Il suit le titre, et nomme le fichier. Ni lignes, ni
            liste de choix.
        pieces: Ce que montre le document, de haut en bas.
        format: Son papier, si la demande n'en choisit pas un autre.
        entete: Donne ce qui est en haut du document. Au départ : le nom, le logo et les
            coordonnées écrits dans app/projet.py.
    """

    titre: str
    forme: type[Forme]
    nom: str
    pieces: tuple[Piece, ...]
    format: Format = Format.A4
    entete: Callable[[AsyncSession], Awaitable[Entete]] = entete_du_projet

    def __post_init__(self) -> None:
        """Contrôle que chaque champ existe dans le contrat.

        Une faute se voit ainsi au démarrage, et non le jour où quelqu'un imprime.

        Raises:
            ValueError: Un champ ne convient pas. Le message dit lequel.
        """
        self._controler_le_nom()
        for piece in self.pieces:
            match piece:
                case Champs():
                    for colonne in piece.colonnes:
                        controler_la_colonne(self.forme, colonne)
                case Total():
                    controler_la_colonne(self.forme, Colonne(piece.titre, piece.champ))
                case Tableau():
                    self._controler_le_tableau(piece)
                case _:
                    pass

    def _controler_le_nom(self) -> None:
        """Contrôle le champ qui nomme l'élément.

        Raises:
            ValueError: Il n'existe pas, ou ne nomme rien : des lignes mettraient leurs champs
                réservés dans le titre.
        """
        if self.nom not in self.forme.model_fields:
            raise ValueError(f"« {self.nom} » n'est pas un champ de {self.forme.__name__}")
        try:
            controler_la_colonne(self.forme, Colonne("", self.nom))
        except ValueError:
            raise ValueError(
                f"« {self.nom} » ne peut pas nommer un élément : prenez un champ sans lignes ni"
                " liste de choix"
            ) from None

    def _controler_le_tableau(self, tableau: Tableau) -> None:
        """Contrôle les colonnes d'un tableau.

        Args:
            tableau: Le tableau.

        Raises:
            ValueError: Ce champ ne porte pas de lignes, ou un total n'a pas de colonne.
        """
        forme = forme_des_lignes(self.forme, tableau.champ)
        if forme is None:
            raise ValueError(
                f"« {tableau.champ} » ne porte pas de lignes dans {self.forme.__name__}"
            )
        for colonne in tableau.colonnes:
            controler_la_colonne(forme, colonne)
        for total in tableau.totaux:
            if total not in {colonne.champ for colonne in tableau.colonnes}:
                raise ValueError(f"le total de « {total} » n'a pas de colonne : ajoutez-la")
