"""Dessine un document en PDF, sur une feuille A4 ou un reçu de caisse.

Le calcul prend de quelques dizaines de millisecondes à plusieurs secondes pour des milliers de
lignes : une route passe par « SortiePdf » (app/impression/sortie.py), qui le fait dans un autre
fil.
"""

import html
import io
import re
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from decimal import Decimal
from functools import cache
from itertools import zip_longest
from pathlib import Path
from typing import Any, cast

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    HRFlowable,
    Image,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
)

from app import horloge
from app.erreurs import ProblemeError
from app.forme import Forme, champs_caches
from app.impression.document import (
    Champs,
    Format,
    Impression,
    Piece,
    Signatures,
    Tableau,
    Texte,
    Total,
    Validations,
)
from app.impression.entete import Entete, lire_le_logo
from app.tableur.classeur import (
    Colonne,
    colonnes_montrees,
    forme_des_lignes,
    lire_la_colonne,
)

_MAIGRE = "Kora"
_GRASSE = "Kora-Gras"
_POLICES = Path(__file__).with_name("polices")

_GRIS = colors.HexColor("#5f5f5f")
_TRAIT = colors.HexColor("#d4d4d4")

_ROULEAU = 80 * mm
_ROULEAU_MAXIMAL = 5_000 * mm
"""Longueur d'un reçu, au plus. Un lecteur de PDF refuse une page plus longue : une autre suit."""

_INVISIBLES = re.compile("[\x00-\x08\x0b-\x1f\x7f\ufffe\uffff]")
_ESPACE = "\u00a0"
"""Entre les milliers. L'espace fine serait plus juste, mais ReportLab y couperait la somme."""

_PAR_RANGEE = 3
"""Champs courts sur une rangée de la feuille."""

_LIGNES_MAXIMALES = 20_000
"""Lignes de texte d'un document, chaque case d'un tableau comptée. Au-delà, le dessin occuperait le
serveur trop longtemps."""

_PAR_MORCEAU = 10
"""Lignes d'un morceau de texte. ReportLab reprend un paragraphe en entier à chaque page : le temps
d'un texte de cent pages, donné d'un bloc, se compterait en minutes."""

_NOM_MAXIMAL = 200
"""Lettres du nom d'un élément, dans le titre."""

_INCONNUE = "\ufffd"
"""Signe « � », à la place d'une lettre que la police n'a pas : un trou dans un nom se verrait
moins."""

_UN_DESSIN = threading.Lock()
"""ReportLab partage ses polices entre les fils sans les protéger : deux dessins en même temps
donnent parfois une erreur, ou les lettres de l'autre."""


@dataclass(frozen=True, slots=True)
class Accord:
    """Une validation obtenue.

    Attributes:
        par: Qui a validé.
        le: Quand, à l'heure du lieu.
    """

    par: str
    le: datetime


@dataclass(frozen=True, slots=True)
class Suivi:
    """Où en est un élément dans son circuit.

    Attributes:
        etat: Son état, comme « À valider ».
        accords: Les validations obtenues, de la première à la dernière.
    """

    etat: str
    accords: tuple[Accord, ...] = ()


def dessiner(
    impression: Impression,
    element: Forme,
    entete: Entete,
    *,
    le: datetime,
    format: Format | None = None,
    suivi: Suivi | None = None,
) -> bytes:
    """Dessine un document. Un seul à la fois : un autre fil attend son tour.

    Args:
        impression: Ce que le module imprime.
        element: L'élément, dans la forme de cette impression.
        entete: Le haut du document.
        le: Heure de l'impression, à l'heure du lieu.
        format: Le papier. None : celui de l'impression.
        suivi: Où en est l'élément dans son circuit. None : le module n'en a pas.

    Returns:
        Le PDF. Un champ réservé que la personne ne peut pas voir n'y est pas.

    Raises:
        ProblemeError: Le document est trop long : réponse 422.
    """
    dessin = _Recu if (format or impression.format) is Format.RECU else _Feuille
    with _UN_DESSIN:
        return dessin(entete, impression.titre, nommer(impression, element), le).composer(
            impression, element, suivi
        )


def nommer(impression: Impression, element: Forme) -> str:
    """Donne le nom d'un élément, pour le titre du document et celui du fichier.

    Args:
        impression: Ce que le module imprime.
        element: L'élément.

    Returns:
        Son nom, raccourci s'il est très long. Vide si c'est un champ réservé que la personne ne
        peut pas voir.
    """
    if impression.nom in champs_caches(impression.forme):
        return ""
    # La colonne du même champ dit s'il a une unité : « Pesée 12,5 kg ».
    montree = next(
        (
            colonne
            for piece in impression.pieces
            if isinstance(piece, Champs)
            for colonne in piece.colonnes
            if colonne.champ == impression.nom
        ),
        None,
    )
    valeur = lire_la_colonne(element, Colonne("", impression.nom))
    nom = ecrire_la_valeur(valeur, colonne=montree)
    return nom if len(nom) <= _NOM_MAXIMAL else f"{nom[:_NOM_MAXIMAL].rstrip()}…"


def ecrire_la_valeur(
    valeur: object, *, centimes: bool = False, colonne: Colonne | None = None
) -> str:
    """Écrit une valeur comme on la lit.

    Args:
        valeur: La valeur.
        centimes: Vrai pour montrer « ,00 », quand une autre somme du document a des centimes.
        colonne: La colonne d'où elle vient, qui dit l'unité d'un nombre et si c'est une somme.
            None : une somme, sans unité.

    Returns:
        Le texte : « 12 500 », « 12,5 kg », « 31/12/2026 », « Oui ». Vide s'il n'y a rien.
    """
    if colonne and colonne.unite and _en_nombre(valeur):
        # L'unité ne passe pas seule à la ligne.
        nombre = ecrire_la_valeur(valeur, colonne=replace(colonne, unite=""))
        return f"{nombre}{_ESPACE}{colonne.unite.replace(' ', _ESPACE)}"
    match valeur:
        case None:
            return ""
        case bool():
            return "Oui" if valeur else "Non"
        case int():
            return f"{valeur:,}".replace(",", _ESPACE)
        case Decimal():
            apres = -cast("int", valeur.normalize().as_tuple().exponent)
            # Un poids de 1,125 garde ses trois chiffres : l'arrondir en silence serait faux.
            decimales = max(2, apres) if apres > 0 or centimes else 0
            if colonne and colonne.decimales is not None:
                decimales = max(0, apres)
            # « abs » : zéro peut porter un signe, et s'écrirait « -0 ».
            ecrit = f"{valeur if valeur else abs(valeur):,.{decimales}f}"
            return ecrit.replace(",", _ESPACE).replace(".", ",")
        case datetime():
            return f"{ecrire_la_valeur(valeur.date())} à {horloge.ecrire_l_heure(valeur)}"
        case time():
            return horloge.ecrire_l_heure(valeur)
        case date():
            # « %Y » n'écrit pas toujours quatre chiffres.
            return f"{valeur:%d/%m}/{valeur.year:04}"
        case _:
            return _INVISIBLES.sub("", str(valeur)).strip()


@cache
def _charger_les_polices() -> frozenset[int]:
    """Donne à ReportLab la police livrée avec Kora.

    Les siennes n'ont pas les lettres du baoulé, du dioula ou du bambara, comme ɛ, ɔ et ŋ.

    Returns:
        Le numéro de chaque lettre qu'elle sait écrire, en maigre comme en gras.
    """
    connues: list[set[int]] = []
    for nom, fichier in ((_MAIGRE, "NotoSans-Regular.ttf"), (_GRASSE, "NotoSans-Bold.ttf")):
        police = TTFont(nom, _POLICES / fichier)
        pdfmetrics.registerFont(police)
        connues.append(set(cast("Any", police).face.charToGlyph))
    maigre, grasse = connues
    return frozenset(maigre & grasse)


def _rendre_lisible(texte: str) -> str:
    """Prépare un texte pour la police.

    Args:
        texte: Le texte, tel qu'une personne a pu le saisir.

    Returns:
        Le même, avec « � » à la place de chaque lettre que la police n'a pas.
    """
    connues = _charger_les_polices()
    # ReportLab couperait une somme à l'espace fine. « é » en deux signes n'en fait plus qu'un.
    propre = unicodedata.normalize("NFC", _INVISIBLES.sub("", texte)).replace("\u202f", _ESPACE)
    if all(ord(lettre) in connues or lettre == "\n" for lettre in propre):
        return propre

    def remplacer(lettre: str) -> str:
        """Remplace une lettre inconnue.

        Args:
            lettre: La lettre.

        Returns:
            Elle-même, une espace, rien pour un signe qui ne se voit pas seul, ou « � ».
        """
        if ord(lettre) in connues or lettre == "\n":
            return lettre
        genre = unicodedata.category(lettre)
        if genre in {"Mn", "Me", "Cf"}:
            return ""
        return " " if genre[0] in "ZC" else _INCONNUE

    return "".join(map(remplacer, propre))


def _mesurer(texte: str, police: str, taille: float) -> float:
    """Mesure une ligne de texte.

    Args:
        texte: Le texte.
        police: Nom de la police.
        taille: Taille des lettres.

    Returns:
        Sa largeur, en points.
    """
    # « Any » : les types publiés pour ReportLab sont incomplets.
    return cast("Any", pdfmetrics).stringWidth(texte, police, taille)


def _en_nombre(valeur: object) -> bool:
    """Dit si une valeur se range à droite, comme une somme.

    Args:
        valeur: La valeur.

    Returns:
        Vrai pour un nombre.
    """
    return isinstance(valeur, int | Decimal) and not isinstance(valeur, bool)


def _a_des_centimes(impression: Impression, element: Forme) -> bool:
    """Dit si une somme du document a des centimes.

    Args:
        impression: Ce que le module imprime.
        element: L'élément.

    Returns:
        Vrai s'il faut alors les montrer pour toutes : des francs n'en ont pas.
    """

    def sommes(piece: Piece) -> Iterable[object]:
        """Donne ce qu'une pièce montre.

        Args:
            piece: La pièce.

        Yields:
            Chaque valeur.
        """
        match piece:
            case Champs():
                for colonne in colonnes_montrees(impression.forme, piece.colonnes):
                    if colonne.decimales is None:
                        yield lire_la_colonne(element, colonne)
            case Total() if piece.champ not in champs_caches(impression.forme):
                yield getattr(element, piece.champ)
            case Tableau():
                if lignes := _lire_les_lignes(impression, element, piece, centimes=False):
                    yield from lignes.sommes
            case _:
                pass

    return any(
        isinstance(valeur, Decimal) and valeur != valeur.to_integral_value()
        for piece in impression.pieces
        for valeur in sommes(piece)
    )


@dataclass(frozen=True, slots=True)
class _Lignes:
    """Un tableau, déjà lu.

    Attributes:
        titres: Titre de chaque colonne.
        droites: Vrai pour une colonne de nombres.
        rangees: Le texte de chaque case.
        totaux: Celui de la rangée des totaux, ou None.
        sommes: Les valeurs des colonnes qui peuvent porter de l'argent, telles que le contrat les
            donne.
    """

    titres: list[str]
    droites: list[bool]
    rangees: list[list[str]]
    totaux: list[str] | None
    sommes: list[object]


def _lire_les_lignes(
    impression: Impression, element: Forme, tableau: Tableau, *, centimes: bool
) -> _Lignes | None:
    """Lit les lignes d'un tableau.

    Args:
        impression: Ce que le module imprime.
        element: L'élément.
        tableau: Le tableau.
        centimes: Vrai pour montrer ceux de toutes les sommes.

    Returns:
        Ses textes, ou None s'il n'y a rien à montrer.
    """
    forme = forme_des_lignes(impression.forme, tableau.champ)
    lignes = cast("Sequence[Forme]", getattr(element, tableau.champ) or ())
    if forme is None or not lignes or tableau.champ in champs_caches(impression.forme):
        return None
    colonnes = colonnes_montrees(forme, tableau.colonnes)
    if not colonnes:
        return None
    valeurs = [[lire_la_colonne(ligne, colonne) for colonne in colonnes] for ligne in lignes]
    par_colonne = list(zip(*valeurs, strict=True))
    totaux = None
    if any(colonne.champ in tableau.totaux for colonne in colonnes):
        totaux = [
            ecrire_la_valeur(
                # Part de zéro sans virgule : une somme de quantités reste un nombre entier.
                sum(valeur for valeur in ligne if isinstance(valeur, int | Decimal)),
                centimes=centimes,
                colonne=colonne,
            )
            if colonne.champ in tableau.totaux
            else ""
            for colonne, ligne in zip(colonnes, par_colonne, strict=True)
        ]
    return _Lignes(
        [colonne.titre for colonne in colonnes],
        [any(_en_nombre(valeur) for valeur in ligne) for ligne in par_colonne],
        [
            [
                ecrire_la_valeur(valeur, centimes=centimes, colonne=colonne)
                for colonne, valeur in zip(colonnes, rangee, strict=True)
            ]
            for rangee in valeurs
        ],
        totaux,
        [
            valeur
            for colonne, ligne in zip(colonnes, par_colonne, strict=True)
            if colonne.decimales is None
            for valeur in ligne
        ],
    )


class _Dessin:
    """Ce que la feuille et le reçu ont en commun."""

    marge: float
    taille: float
    page: tuple[float, float]

    def __init__(self, entete: Entete, titre: str, nom: str, le: datetime) -> None:
        """Prépare un document vide.

        Args:
            entete: Son haut.
            titre: Ce qu'il est.
            nom: Le nom de l'élément.
            le: Heure de l'impression.
        """
        self.entete = entete
        self.intitule = f"{titre} {nom}".strip()
        self.le = f"Imprimé le {_dire_le_moment(le)}"
        self.largeur = self.page[0] - 2 * self.marge
        self.centimes = False
        self.lignes = 0

    def style(self, taille: float = 0, *, gras: bool = False, **autres: Any) -> ParagraphStyle:  # noqa: ANN401
        """Donne un style de texte.

        Args:
            taille: Taille des lettres. Zéro : celle du document.
            gras: Vrai pour des lettres grasses.
            **autres: Réglages de ReportLab, comme « alignment ».

        Returns:
            Le style.
        """
        taille = taille or self.taille
        return ParagraphStyle(
            "kora",
            fontName=_GRASSE if gras else _MAIGRE,
            fontSize=taille,
            leading=taille * 1.35,
            # Un mot sans espace, comme une adresse, sortirait de la page.
            splitLongWords=1,
            **autres,
        )

    def ecrire(self, texte: str, style: ParagraphStyle) -> Paragraph:
        """Prépare un texte.

        Args:
            texte: Le texte, tel qu'une personne a pu le saisir.
            style: Son style.

        Returns:
            Le paragraphe. ReportLab lit des balises : celles d'une saisie restent du texte.
        """
        return Paragraph(html.escape(_rendre_lisible(texte)).replace("\n", "<br/>"), style)

    def compter(self, textes: Iterable[str]) -> None:
        """Compte des lignes avant de les dessiner.

        Args:
            textes: Les textes.

        Raises:
            ProblemeError: Le document en a trop.
        """
        for texte in textes:
            self.lignes += 1 + texte.count("\n") + len(texte) // 80
        if self.lignes > _LIGNES_MAXIMALES:
            maximum = ecrire_la_valeur(_LIGNES_MAXIMALES)
            raise ProblemeError(
                422,
                f"Ce document est trop long à imprimer : il a plus de {maximum} lignes de texte.",
            )

    def morceler(self, texte: str, style: ParagraphStyle, largeur: float) -> list[Paragraph]:
        """Prépare un texte qui peut être long, en paragraphes de quelques lignes.

        Args:
            texte: Le texte.
            style: Son style.
            largeur: Celle où il s'écrit.

        Returns:
            Ses morceaux, à poser l'un sous l'autre : la coupure tombe au bout d'une ligne.
        """
        taille = cast("float", cast("Any", style).fontSize)
        gras = style.fontName == _GRASSE
        return [
            self.ecrire(morceau, style)
            for morceau in self.couper(_rendre_lisible(texte), largeur, taille, gras=gras)
        ]

    def couper(self, texte: str, largeur: float, taille: float, *, gras: bool) -> Iterator[str]:
        """Coupe un texte toutes les dix lignes.

        Args:
            texte: Le texte.
            largeur: Celle où il s'écrit.
            taille: Taille des lettres.
            gras: Vrai pour des lettres grasses.

        Yields:
            Chaque morceau.
        """
        espace = self.mesurer(" ", taille, gras=gras)
        morceau: list[str] = []
        lignes, large = 1, 0.0
        for rang, ligne in enumerate(texte.split("\n")):
            if rang:
                lignes, large = lignes + 1, 0.0
                if lignes > _PAR_MORCEAU:
                    yield "".join(morceau)
                    morceau, lignes = [], 1
                else:
                    morceau.append("\n")
            for mot in ligne.split(" "):
                for bout in self.debiter(mot, largeur, taille, gras=gras):
                    longueur = self.mesurer(bout, taille, gras=gras)
                    if large and large + longueur > largeur:
                        lignes, large = lignes + 1, 0.0
                        if lignes > _PAR_MORCEAU:
                            yield "".join(morceau)
                            morceau, lignes = [], 1
                    morceau += (bout, " ")
                    large += longueur + espace
        yield "".join(morceau)

    def debiter(self, mot: str, largeur: float, taille: float, *, gras: bool) -> Iterator[str]:
        """Coupe un mot plus large que sa colonne, comme une adresse de site.

        Args:
            mot: Le mot.
            largeur: Celle de la colonne.
            taille: Taille des lettres.
            gras: Vrai pour des lettres grasses.

        Yields:
            Le mot, ou ses bouts.
        """
        if self.mesurer(mot, taille, gras=gras) <= largeur:
            yield mot
            return
        debut, large = 0, 0.0
        for rang, lettre in enumerate(mot):
            longueur = self.mesurer(lettre, taille, gras=gras)
            if rang > debut and large + longueur > largeur:
                yield mot[debut:rang]
                debut, large = rang, 0.0
            large += longueur
        yield mot[debut:]

    def mesurer(self, texte: str, taille: float = 0, *, gras: bool = False) -> float:
        """Mesure un texte écrit sur une ligne.

        Args:
            texte: Le texte.
            taille: Taille des lettres. Zéro : celle du document.
            gras: Vrai pour des lettres grasses.

        Returns:
            Sa largeur, en points.
        """
        police = _GRASSE if gras else _MAIGRE
        lignes = _rendre_lisible(texte).split("\n")
        return max(_mesurer(ligne, police, taille or self.taille) for ligne in lignes)

    def ranger(self, rangees: list[list[Any]], largeurs: Sequence[float], *styles: Any) -> Table:  # noqa: ANN401
        """Range des textes en colonnes.

        Args:
            rangees: Les cases.
            largeurs: Largeur de chaque colonne.
            *styles: Réglages de ReportLab, comme « ("LINEABOVE", …) ».

        Returns:
            Le tableau. Une case plus haute qu'une page continue sur la suivante.
        """
        return Table(
            rangees,
            colWidths=list(largeurs),
            splitInRow=1,
            style=[
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                *styles,
            ],
        )

    def logo(self, large: float, haut: float) -> Image | None:
        """Prépare le logo.

        Args:
            large: Sa largeur, au plus.
            haut: Sa hauteur, au plus.

        Returns:
            L'image, sans la déformer, ou None s'il n'y en a pas.
        """
        if self.entete.logo is None:
            return None
        logo = lire_le_logo(self.entete.logo)
        echelle = min(large / logo.largeur, haut / logo.hauteur)
        return Image(io.BytesIO(logo.contenu), logo.largeur * echelle, logo.hauteur * echelle)

    def composer(self, impression: Impression, element: Forme, suivi: Suivi | None) -> bytes:
        """Écrit le document.

        Args:
            impression: Ce que le module imprime.
            element: L'élément.
            suivi: Où il en est dans son circuit, ou None.

        Returns:
            Le PDF.
        """
        self.centimes = _a_des_centimes(impression, element)
        corps = self.haut()
        for piece in impression.pieces:
            corps += self.dessiner(piece, impression, element, suivi)
        return self.fermer(corps)

    def dessiner(
        self, piece: Piece, impression: Impression, element: Forme, suivi: Suivi | None
    ) -> list[Flowable]:
        """Dessine une pièce.

        Args:
            piece: La pièce.
            impression: Ce que le module imprime.
            element: L'élément.
            suivi: Où il en est dans son circuit, ou None.

        Returns:
            Ce qu'elle ajoute au document. Rien, si elle n'a rien à montrer.
        """
        match piece:
            case Champs():
                paires = [
                    (colonne.titre, texte)
                    for colonne in colonnes_montrees(impression.forme, piece.colonnes)
                    if (texte := self.lire(element, colonne))
                ]
                return [*self.sous_titre(piece.titre), *self.champs(paires)] if paires else []
            case Tableau():
                lignes = _lire_les_lignes(impression, element, piece, centimes=self.centimes)
                if lignes is None:
                    return []
                self.compter(texte for rangee in lignes.rangees for texte in rangee)
                return self.tableau(piece.titre, lignes)
            case Total():
                montrees = colonnes_montrees(impression.forme, (Colonne(piece.titre, piece.champ),))
                textes = [self.lire(element, une) for une in montrees]
                return self.total(piece.titre, textes[0]) if textes and textes[0] else []
            case Texte():
                return self.texte(piece.texte)
            case Validations() if suivi:
                paires = [(accord.par, _dire_le_moment(accord.le)) for accord in suivi.accords]
                return [
                    *self.sous_titre(piece.titre),
                    *self.champs([("État", suivi.etat)]),
                    *self.champs(paires),
                ]
            case Validations():
                return []
            case Signatures():
                return self.signatures(piece.noms)

    def lire(self, element: Forme, colonne: Colonne) -> str:
        """Lit un champ de l'élément.

        Args:
            element: L'élément.
            colonne: Le champ.

        Returns:
            Ce qui s'écrit. Vide s'il n'y a rien.
        """
        return ecrire_la_valeur(
            lire_la_colonne(element, colonne), centimes=self.centimes, colonne=colonne
        )

    def fermer(self, corps: list[Flowable]) -> bytes:
        """Met le corps en pages.

        Args:
            corps: Tout ce que montre le document.

        Returns:
            Le PDF.
        """
        sortie = io.BytesIO()
        document = BaseDocTemplate(
            sortie,
            pagesize=self.page,
            title=self.intitule,
            author=self.entete.nom,
            creator=self.entete.nom,
            lang="fr",
        )
        bas = self.bas()
        cadre = Frame(
            self.marge,
            self.marge + bas,
            self.largeur,
            self.page[1] - 2 * self.marge - bas,
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        document.addPageTemplates([PageTemplate(frames=[cadre])])
        document.build(corps, canvasmaker=self.numeroter())
        return sortie.getvalue()

    def numeroter(self) -> Callable[..., Canvas]:
        """Donne de quoi dessiner les pages.

        Returns:
            La toile de ReportLab.
        """
        return Canvas

    def bas(self) -> float:
        """Donne la hauteur gardée en bas de chaque page.

        Returns:
            La hauteur, en points.
        """
        return 0

    def haut(self) -> list[Flowable]:
        """Dessine l'en-tête et le titre.

        Returns:
            Le haut du document.
        """
        raise NotImplementedError

    def sous_titre(self, titre: str) -> list[Flowable]:
        """Dessine le titre d'une pièce.

        Args:
            titre: Le titre, ou un texte vide.

        Returns:
            Le titre, ou rien.
        """
        raise NotImplementedError

    def champs(self, paires: Sequence[tuple[str, str]]) -> list[Flowable]:
        """Dessine des champs.

        Args:
            paires: Le titre et la valeur de chacun.

        Returns:
            Les champs.
        """
        raise NotImplementedError

    def tableau(self, titre: str, lignes: _Lignes) -> list[Flowable]:
        """Dessine des lignes.

        Args:
            titre: Titre au-dessus d'elles.
            lignes: Les lignes.

        Returns:
            Le tableau.
        """
        raise NotImplementedError

    def total(self, titre: str, texte: str) -> list[Flowable]:
        """Dessine une somme mise en avant.

        Args:
            titre: Ce qu'elle est.
            texte: La somme.

        Returns:
            La somme.
        """
        raise NotImplementedError

    def texte(self, texte: str) -> list[Flowable]:
        """Dessine une phrase.

        Args:
            texte: La phrase.

        Returns:
            La phrase.
        """
        raise NotImplementedError

    def signatures(self, noms: Sequence[str]) -> list[Flowable]:
        """Laisse la place de signer.

        Args:
            noms: Qui signe.

        Returns:
            La place.
        """
        raise NotImplementedError


_ECART = 0.85
"""Entre deux colonnes, pour des lettres de taille 1."""

_JEU = 0.1
"""Ce qu'une colonne a de plus que son texte : un arrondi couperait le dernier chiffre."""

_MOT = 8.0
"""Largeur au-delà de laquelle un mot peut être coupé."""


class _Feuille(_Dessin):
    """La feuille A4."""

    marge = 18 * mm
    taille = 9.5
    page = A4

    def haut(self) -> list[Flowable]:
        """Dessine l'en-tête et le titre.

        Returns:
            Le nom et le logo à gauche, les coordonnées à droite, puis le titre.
        """
        couleur = colors.HexColor(self.entete.couleur)
        logo = self.logo(45 * mm, 18 * mm)
        nom = self.ecrire(self.entete.nom, self.style(13, gras=True, textColor=couleur))
        droite = self.style(8.5, alignment=TA_RIGHT, textColor=_GRIS)
        gauche = [logo, Spacer(0, 4), nom] if logo else [nom]
        if logo:
            logo.hAlign = "LEFT"
        coordonnees = [self.ecrire(ligne, droite) for ligne in self.entete.coordonnees]
        moitie = self.largeur / 2
        return [
            self.ranger([[gauche, coordonnees]], (moitie, moitie)),
            HRFlowable("100%", 1.4, color=couleur, spaceBefore=4, spaceAfter=16),
            self.ecrire(self.intitule, self.style(19, gras=True, spaceAfter=10)),
        ]

    def bas(self) -> float:
        """Donne la place du pied de page.

        Returns:
            La hauteur, en points.
        """
        return 8 * mm

    def numeroter(self) -> Callable[..., Canvas]:
        """Donne une toile qui écrit « 1 / 3 » en bas de chaque page.

        Returns:
            La toile.
        """
        pied, marge, droite = (
            f"{self.intitule}  –  {self.le}",
            self.marge,
            self.page[0] - self.marge,
        )
        # Le nom d'un élément peut être long : il ne doit pas passer sur le numéro de la page.
        while _mesurer(pied, _MAIGRE, 7.5) > self.largeur - 20 * mm:
            pied = pied[: len(pied) // 2 - 2] + "…" + pied[len(pied) // 2 + 2 :]

        class Numerotee(Canvas):
            """Retient les pages, et les numérote quand leur nombre est connu."""

            def __init__(self, *arguments: Any, **options: Any) -> None:  # noqa: ANN401
                """Prépare la toile.

                Args:
                    *arguments: Ceux de ReportLab.
                    **options: Celles de ReportLab.
                """
                super().__init__(*arguments, **options)  # pyright: ignore[reportUnknownMemberType]
                self._gardees: list[dict[str, Any]] = []

            def showPage(self) -> None:  # noqa: N802 - le nom de ReportLab
                """Garde la page, au lieu de l'écrire."""
                self._gardees.append(dict(self.__dict__))
                cast("Any", self)._startPage()

            def save(self) -> None:
                """Écrit toutes les pages, chacune avec son numéro."""
                toile = cast("Any", self)
                for numero, page in enumerate(self._gardees, 1):
                    self.__dict__.update(page)
                    toile.setFont(_MAIGRE, 7.5)
                    toile.setFillColor(_GRIS)
                    toile.drawString(marge, marge, pied)
                    toile.drawRightString(droite, marge, f"{numero} / {len(self._gardees)}")
                    super().showPage()
                super().save()

        return Numerotee

    def sous_titre(self, titre: str) -> list[Flowable]:
        """Dessine le titre d'une pièce.

        Args:
            titre: Le titre, ou un texte vide.

        Returns:
            Le titre, jamais seul en bas d'une page.
        """
        if not titre:
            return []
        return [
            CondPageBreak(30 * mm),
            self.ecrire(titre, self.style(11.5, gras=True, spaceBefore=14, spaceAfter=5)),
        ]

    def champs(self, paires: Sequence[tuple[str, str]]) -> list[Flowable]:
        """Dessine des champs, trois par rangée s'ils sont courts.

        Args:
            paires: Le titre et la valeur de chacun.

        Returns:
            Les champs, dans l'ordre.
        """
        petit = self.style(7.5, textColor=_GRIS)
        colonne = self.largeur / _PAR_RANGEE
        rangees: list[Flowable] = []
        attente: list[list[Paragraph]] = []

        def vider() -> None:
            """Pose la rangée commencée."""
            if attente:
                vides = [""] * (_PAR_RANGEE - len(attente))
                rangees.append(self.ranger([[*attente, *vides]], [colonne] * _PAR_RANGEE))
                rangees.append(Spacer(0, 4))
                attente.clear()

        for titre, texte in paires:
            case = [self.ecrire(titre, petit), self.ecrire(texte, self.style())]
            if "\n" not in texte and self.mesurer(texte) <= colonne - 4 * mm:
                attente.append(case)
                if len(attente) == _PAR_RANGEE:
                    vider()
                continue
            vider()
            self.compter([texte])
            rangees += [case[0], *self.morceler(texte, self.style(), self.largeur), Spacer(0, 6)]
        vider()
        return rangees

    def tableau(self, titre: str, lignes: _Lignes) -> list[Flowable]:
        """Dessine des lignes, dont les titres reviennent en haut de chaque page.

        Args:
            titre: Titre au-dessus d'elles.
            lignes: Les lignes.

        Returns:
            Le tableau.
        """
        if lignes.totaux:
            premier = lignes.totaux[0]
            lignes.totaux[0] = f"Total{_ESPACE}:{_ESPACE}{premier}" if premier else "Total"
        taille, largeurs = self.repartir(lignes)
        ecart = taille * _ECART
        ordinaire = (self.style(taille), self.style(taille, alignment=TA_RIGHT))
        grasse = (
            self.style(taille, gras=True),
            self.style(taille, gras=True, alignment=TA_RIGHT),
        )

        def poser(rangee: Sequence[str], styles: Sequence[ParagraphStyle]) -> list[list[Any]]:
            """Écrit une rangée.

            Args:
                rangee: Ses textes.
                styles: Celui d'un texte, et celui d'un nombre.

            Returns:
                La rangée. Un texte de plus de dix lignes en fait plusieurs, sans trait entre
                elles.
            """
            cases = [
                self.morceler(texte, styles[droite], largeur - (ecart if rang else 0))
                for rang, (texte, droite, largeur) in enumerate(
                    zip(rangee, lignes.droites, largeurs, strict=True)
                )
            ]
            return [list(une) for une in zip_longest(*cases, fillvalue="")]

        couleur = colors.HexColor(self.entete.couleur)
        rangees = poser(lignes.titres, grasse)
        titres = len(rangees)
        styles: list[Any] = [
            ("LINEBELOW", (0, titres - 1), (-1, titres - 1), 1, couleur),
            ("LINEBELOW", (0, titres), (-1, -1), 0.4, _TRAIT),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
            ("LEFTPADDING", (1, 0), (-1, -1), ecart),
        ]
        for une in lignes.rangees:
            debut = len(rangees)
            rangees += poser(une, ordinaire)
            fin = len(rangees) - 1
            if fin > debut:
                styles += [
                    ("LINEBELOW", (0, debut), (-1, fin - 1), 0.6, colors.white),
                    ("BOTTOMPADDING", (0, debut), (-1, fin - 1), 0),
                    ("TOPPADDING", (0, debut + 1), (-1, fin), 0),
                ]
        if lignes.totaux:
            rangees += poser(lignes.totaux, grasse)
            styles += [
                ("LINEABOVE", (0, -1), (-1, -1), 1, couleur),
                ("LINEBELOW", (0, -1), (-1, -1), 0, colors.white),
                # Un total seul en haut d'une page ne dirait pas de quoi.
                ("NOSPLIT", (0, -2), (-1, -1)),
            ]
        table = self.ranger(rangees, largeurs, *styles)
        table.repeatRows = titres
        return [*self.sous_titre(titre), table, Spacer(0, 8)]

    def repartir(self, lignes: _Lignes) -> tuple[float, list[float]]:
        """Partage la largeur entre les colonnes.

        Args:
            lignes: Les lignes.

        Returns:
            La taille des lettres, puis la largeur de chaque colonne. Un nombre n'est jamais coupé :
            avec trop de colonnes, les lettres sont plus petites.
        """
        toutes = [*lignes.rangees, *([lignes.totaux] if lignes.totaux else [])]
        voulues: list[float] = []
        moindres: list[float] = []
        for titre, droite, *cases in zip(lignes.titres, lignes.droites, *toutes, strict=True):
            textes = cast("list[str]", cases)
            large = max(self.mesurer(texte, 1, gras=True) for texte in textes)
            # Un titre peut passer à la ligne, mais pas au milieu d'un mot.
            mots = [
                *titre.split(),
                *(() if droite else (mot for un in textes for mot in un.split(" "))),
            ]
            mot = min(max((self.mesurer(mot, 1, gras=True) for mot in mots), default=0), _MOT)
            voulues.append(max(large, self.mesurer(titre, 1, gras=True)) + _ECART + _JEU)
            moindres.append(max(large if droite else 0, mot) + _ECART + _JEU)
        taille = min(self.taille, self.largeur / sum(moindres))
        voulues = [large * taille for large in voulues]
        moindres = [large * taille for large in moindres]
        reste = self.largeur - sum(voulues)
        if reste >= 0:
            # Le premier texte prend la place libre : les nombres restent groupés à droite.
            premier = lignes.droites.index(False) if False in lignes.droites else 0
            voulues[premier] += reste
            return taille, voulues
        demandes = [voulue - moindre for voulue, moindre in zip(voulues, moindres, strict=True)]
        parts = self._partager(demandes, self.largeur - sum(moindres))
        return taille, [moindre + part for moindre, part in zip(moindres, parts, strict=True)]

    @staticmethod
    def _partager(demandes: Sequence[float], libre: float) -> list[float]:
        """Partage une place trop petite.

        Args:
            demandes: Ce que chaque colonne voudrait en plus.
            libre: La place, plus petite que leur somme.

        Returns:
            La part de chacune. Les petites demandes sont servies en entier, et les grandes se
            partagent le reste.
        """
        parts = [0.0] * len(demandes)
        rangs = sorted(range(len(demandes)), key=demandes.__getitem__)
        for servies, rang in enumerate(rangs):
            parts[rang] = min(demandes[rang], libre / (len(rangs) - servies))
            libre -= parts[rang]
        return parts

    def total(self, titre: str, texte: str) -> list[Flowable]:
        """Dessine une somme mise en avant, à droite.

        Args:
            titre: Ce qu'elle est.
            texte: La somme.

        Returns:
            La somme.
        """
        grand = self.style(14, gras=True, alignment=TA_RIGHT)
        petit = self.style(gras=True, alignment=TA_RIGHT)
        large = min(self.mesurer(texte, 14, gras=True) + 16, self.largeur * 0.7)
        return [
            Spacer(0, 6),
            self.ranger(
                [[self.ecrire(titre, petit), self.ecrire(texte, grand)]],
                (self.largeur - large, large),
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
            ),
        ]

    def texte(self, texte: str) -> list[Flowable]:
        """Dessine une phrase.

        Args:
            texte: La phrase.

        Returns:
            La phrase.
        """
        return [self.ecrire(texte, self.style(spaceBefore=12, textColor=_GRIS))]

    def signatures(self, noms: Sequence[str]) -> list[Flowable]:
        """Laisse la place de signer, trois par rangée au plus.

        Args:
            noms: Qui signe.

        Returns:
            La place, jamais coupée entre deux pages.
        """
        blocs: list[Flowable] = []
        for debut in range(0, len(noms), _PAR_RANGEE):
            groupe = noms[debut : debut + _PAR_RANGEE]
            table = self.ranger(
                [[self.ecrire(nom, self.style(gras=True)) for nom in groupe], [""] * len(groupe)],
                [self.largeur / len(groupe)] * len(groupe),
            )
            blocs.append(KeepTogether([Spacer(0, 18), table, Spacer(0, 20 * mm)]))
        return blocs


class _Recu(_Dessin):
    """Le reçu d'une imprimante de caisse : noir, une seule page, aussi longue qu'il faut."""

    marge = 4 * mm
    taille = 8.5
    page = (_ROULEAU, _ROULEAU_MAXIMAL)

    def fermer(self, corps: list[Flowable]) -> bytes:
        """Met le corps sur une page à sa mesure.

        Args:
            corps: Tout ce que montre le document.

        Returns:
            Le PDF.
        """
        corps += [Spacer(0, 8), self.ecrire(self.le, self.style(7, alignment=TA_CENTER))]
        hauteur, apres = 0.0, 0.0
        for morceau in corps:
            _, haut = cast("Any", morceau).wrap(self.largeur, _ROULEAU_MAXIMAL)
            # Entre deux morceaux, ReportLab garde le plus grand des deux espaces demandés.
            hauteur += haut + max(apres, morceau.getSpaceBefore())
            apres = morceau.getSpaceAfter()
        # Un peu plus que mesuré : un arrondi pousserait la dernière ligne sur une autre page.
        self.page = (_ROULEAU, min(hauteur + 2 * self.marge + 6, _ROULEAU_MAXIMAL))
        return super().fermer(corps)

    def haut(self) -> list[Flowable]:
        """Dessine l'en-tête et le titre, au milieu.

        Returns:
            Le logo, le nom, les coordonnées, puis le titre entre deux traits.
        """
        milieu: dict[str, Any] = {"alignment": TA_CENTER}
        logo = self.logo(40 * mm, 18 * mm)
        return [
            *([logo, Spacer(0, 4)] if logo else []),
            self.ecrire(self.entete.nom, self.style(12, gras=True, **milieu)),
            *(self.ecrire(ligne, self.style(7.5, **milieu)) for ligne in self.entete.coordonnees),
            self.trait(),
            self.ecrire(self.intitule, self.style(10.5, gras=True, **milieu)),
            Spacer(0, 5),
        ]

    @staticmethod
    def trait() -> Flowable:
        """Dessine un trait en pointillés.

        Returns:
            Le trait.
        """
        return HRFlowable("100%", 0.8, color=colors.black, spaceBefore=5, spaceAfter=5, dash=(2, 2))

    def sous_titre(self, titre: str) -> list[Flowable]:
        """Dessine le titre d'une pièce, sous un trait.

        Args:
            titre: Le titre, ou un texte vide.

        Returns:
            Le trait, et le titre s'il y en a un.
        """
        return [self.trait(), *([self.ecrire(titre, self.style(gras=True))] if titre else [])]

    def face_a_face(self, gauche: str, droite: str, *, gras: bool = False) -> Flowable:
        """Écrit deux textes sur une ligne, un à chaque bord.

        Args:
            gauche: Le premier.
            droite: Le second.
            gras: Vrai pour des lettres grasses.

        Returns:
            La ligne. Chaque texte continue dessous s'il est long.
        """
        # Une somme tient en entier ; le reste va au premier texte.
        large = min(self.mesurer(droite, gras=gras) + 6, self.largeur * 0.62)
        cases = (
            self.morceler(gauche, self.style(gras=gras), self.largeur - large),
            self.morceler(droite, self.style(gras=gras, alignment=TA_RIGHT), large),
        )
        return self.ranger(
            [list(une) for une in zip_longest(*cases, fillvalue="")],
            (self.largeur - large, large),
            ("BOTTOMPADDING", (0, 0), (-1, -2), 0),
            ("TOPPADDING", (0, 1), (-1, -1), 0),
        )

    def champs(self, paires: Sequence[tuple[str, str]]) -> list[Flowable]:
        """Dessine des champs, un par ligne.

        Args:
            paires: Le titre et la valeur de chacun.

        Returns:
            Les champs.
        """
        self.compter(texte for _, texte in paires)
        return [self.face_a_face(titre, texte) for titre, texte in paires]

    def tableau(self, titre: str, lignes: _Lignes) -> list[Flowable]:
        """Dessine des lignes : la première et la dernière colonne se font face.

        Args:
            titre: Titre au-dessus d'elles.
            lignes: Les lignes.

        Returns:
            Les lignes, les autres colonnes dessous, puis les totaux.
        """
        dessine = self.sous_titre(titre)
        for rangee in lignes.rangees:
            premier, *milieu = rangee
            dernier = milieu.pop() if milieu else ""
            dessine.append(self.face_a_face(premier, dernier))
            details = ", ".join(
                f"{nom} : {texte}"
                for nom, texte in zip(lignes.titres[1:], milieu, strict=False)
                if texte
            )
            if details:
                dessine += self.morceler(details, self.style(7.5, leftIndent=6), self.largeur - 6)
                dessine.append(Spacer(0, 2))
        if lignes.totaux:
            dessine.append(self.trait())
            for nom, texte in zip(lignes.titres, lignes.totaux, strict=True):
                if texte:
                    dessine.append(self.face_a_face(f"Total, {nom}", texte, gras=True))
        return dessine

    def total(self, titre: str, texte: str) -> list[Flowable]:
        """Dessine une somme mise en avant, entre deux bords.

        Args:
            titre: Ce qu'elle est.
            texte: La somme.

        Returns:
            La somme.
        """
        grand = self.style(12, gras=True, alignment=TA_RIGHT)
        # La somme tient en entier : c'est son titre qui passe à la ligne.
        large = min(self.mesurer(texte, 12, gras=True) + 2, self.largeur * 0.75)
        cases = [self.ecrire(titre, self.style(10, gras=True)), self.ecrire(texte, grand)]
        return [
            self.trait(),
            self.ranger(
                [cases], (self.largeur - large, large), ("VALIGN", (0, 0), (-1, -1), "BOTTOM")
            ),
        ]

    def texte(self, texte: str) -> list[Flowable]:
        """Dessine une phrase, au milieu.

        Args:
            texte: La phrase.

        Returns:
            La phrase.
        """
        return [self.ecrire(texte, self.style(alignment=TA_CENTER, spaceBefore=8))]

    def signatures(self, noms: Sequence[str]) -> list[Flowable]:
        """Laisse la place de signer, l'une sous l'autre.

        Args:
            noms: Qui signe.

        Returns:
            La place.
        """
        return [
            morceau
            for nom in noms
            for morceau in (
                Spacer(0, 8),
                self.ecrire(nom, self.style(gras=True)),
                Spacer(0, 12 * mm),
            )
        ]


def _dire_le_moment(le: datetime) -> str:
    """Écrit un moment.

    Args:
        le: Le moment, à l'heure du lieu.

    Returns:
        Comme « 31/12/2026 à 15 h 30 ».
    """
    return ecrire_la_valeur(le)
