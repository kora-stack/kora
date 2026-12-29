"""Fichier Excel d'un module : quelles colonnes, dans quel ordre, sous quel titre.

Un module dit ses colonnes dans son « excel.py ». Le reste est ici : chaque valeur garde son
genre, un texte ne devient jamais une formule, et un champ réservé n'a pas de colonne pour qui ne
peut pas le voir.

Example:
    Le « excel.py » d'un module de prêts::

        EXCEL = Classeur(
            "Prêts",
            contrat.Pret,
            (Colonne("Livre", "livre"), Colonne("Retour prévu", "retour_prevu")),
            (Lignes("Relances", "relances", (Colonne("Motif", "motif"),)),),
        )
"""

import io
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any, cast, get_args, get_origin

from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]
from xlsxwriter.format import Format  # pyright: ignore[reportMissingTypeStubs]
from xlsxwriter.worksheet import Worksheet  # pyright: ignore[reportMissingTypeStubs]

from app import horloge
from app.forme import Forme, champs_caches, genres, liste_de_choix
from app.tableur.cases import ENTRE_DEUX_CHOIX

NUMERO = "N°"
"""Titre de la première colonne. Dans une feuille de lignes, le même numéro dit à qui elles sont."""

TEXTE_MAXIMAL = 32_767
"""Caractères d'une case, au plus. C'est la limite d'Excel."""

_CHIFFRES = 15
"""Chiffres d'un nombre, au plus. Excel changerait les suivants en zéros."""

_PREMIER_JOUR = date(1900, 3, 1)
"""Avant, Excel n'a pas de date, ou se trompe d'un jour : il croit que 1900 est bissextile."""

_COUPE = "… (coupé)"
_NOM_MAXIMAL = 31
_LARGEURS = (8, 60)
_A_DROITE = {"align": "right", "indent": 1}
"""Un nombre se lit à droite, sans toucher la colonne suivante."""

_MARGE = 3
_NOMS_PRIS = ("history", "historique")
"""Feuilles qu'Excel garde pour lui, en anglais et en français."""

_INTERDITS = str.maketrans({"[": "(", "]": ")", "/": "-", "\\": "-", ":": "-", "*": "", "?": ""})
_FORMULES = ("=", "+", "-", "@")


@dataclass(frozen=True, slots=True)
class Colonne:
    """Une colonne d'une feuille.

    Attributes:
        titre: Son titre, sur la première ligne.
        champ: Le champ du contrat qu'elle montre. Un lien donne le nom de ce qu'il désigne, et un
            champ de fichiers donne leurs noms.
        choix: Nom à l'écran de chaque valeur, pour une liste de choix.
        unite: Pour un nombre, ce qui se lit à côté, comme « kg ». Vide sans elle.
        decimales: Pour un nombre à virgule, ses chiffres après la virgule, au plus. None pour une
            somme d'argent, qui montre ses centimes ou aucun.
        donnee: Vrai si la base donne seule cette valeur, comme un numéro : l'import dit alors
            qu'il ne la reprend pas.
    """

    titre: str
    champ: str
    choix: Mapping[str, str] = field(default_factory=dict[str, str])
    unite: str = ""
    decimales: int | None = None
    donnee: bool = False

    @property
    def titre_complet(self) -> str:
        """Le titre avec l'unité, là où la valeur s'écrit seule : une case d'Excel se calcule.

        Returns:
            Par exemple « Poids (kg) ».
        """
        return f"{self.titre} ({self.unite})" if self.unite else self.titre


@dataclass(frozen=True, slots=True)
class Lignes:
    """Une feuille de plus, pour les lignes des éléments.

    Attributes:
        titre: Son nom.
        champ: Le champ du contrat qui porte ces lignes.
        colonnes: Ses colonnes. Le numéro et le nom de l'élément viennent avant, sans les nommer.
    """

    titre: str
    champ: str
    colonnes: tuple[Colonne, ...]


@dataclass(frozen=True, slots=True)
class Classeur:
    """Ce qu'un module donne dans un fichier Excel. À créer une fois, au démarrage.

    Attributes:
        titre: Nom du module, qui est aussi celui de la première feuille.
        forme: Forme d'un élément, tirée du contrat.
        colonnes: Colonnes de la première feuille, dans l'ordre.
        lignes: Une feuille par groupe de lignes.
    """

    titre: str
    forme: type[Forme]
    colonnes: tuple[Colonne, ...]
    lignes: tuple[Lignes, ...] = ()

    def __post_init__(self) -> None:
        """Contrôle que chaque colonne existe dans le contrat.

        Une faute se voit ainsi au démarrage, et non le jour où quelqu'un exporte.

        Raises:
            ValueError: Une colonne ou une feuille ne convient pas. Le message dit laquelle.
        """
        for colonne in self.colonnes:
            controler_la_colonne(self.forme, colonne)
        for groupe in self.lignes:
            forme = forme_des_lignes(self.forme, groupe.champ)
            if forme is None:
                raise ValueError(
                    f"« {groupe.champ} » ne porte pas de lignes dans {self.forme.__name__}"
                )
            for colonne in groupe.colonnes:
                controler_la_colonne(forme, colonne)

    def compter_les_lignes(self, element: Forme) -> int:
        """Compte les lignes d'un élément.

        Args:
            element: L'élément.

        Returns:
            Leur nombre, dans tous les groupes de ce classeur.
        """
        return sum(len(getattr(element, groupe.champ) or ()) for groupe in self.lignes)

    def ecrire(self, elements: Sequence[Forme]) -> bytes:
        """Écrit des éléments dans un fichier Excel.

        Le calcul est long pour des milliers d'éléments : une route passe par « SortieExcel »
        (app/tableur/export.py), qui le fait dans un autre fil.

        Args:
            elements: Les éléments, dans la forme de ce classeur.

        Returns:
            Le fichier. Un champ réservé que la personne ne peut pas voir n'y a pas de colonne.
        """
        montrees = colonnes_montrees(self.forme, self.colonnes)
        noms = nommer_les_feuilles([self.titre, *(groupe.titre for groupe in self.lignes)])
        sortie = io.BytesIO()
        # Rien sur le disque du serveur : ce fichier peut porter des données personnelles.
        # « Any » : XlsxWriter ne donne pas tous ses types.
        with cast("Any", Workbook(sortie, {"in_memory": True})) as classeur:
            classeur.set_properties({"title": self.titre})
            _Feuille(classeur, noms[0], montrees).remplir(
                [numero, *(lire_la_colonne(element, colonne) for colonne in montrees)]
                for numero, element in enumerate(elements, 1)
            )
            # Sa première colonne nomme un élément : elle se répète devant ses lignes.
            nommees = montrees[:1]
            caches = champs_caches(self.forme)
            for nom, groupe in zip(noms[1:], self.lignes, strict=True):
                if groupe.champ in caches:
                    # Tout le groupe est réservé à un droit que la personne n'a pas.
                    continue
                forme = forme_des_lignes(self.forme, groupe.champ) or self.forme
                colonnes = colonnes_montrees(forme, groupe.colonnes)
                _Feuille(classeur, nom, [*nommees, *colonnes]).remplir(
                    [
                        numero,
                        *(lire_la_colonne(element, colonne) for colonne in nommees),
                        *(lire_la_colonne(ligne, colonne) for colonne in colonnes),
                    ]
                    for numero, element in enumerate(elements, 1)
                    for ligne in cast("Sequence[Forme]", getattr(element, groupe.champ) or ())
                )
        return sortie.getvalue()


def nommer_les_feuilles(titres: Sequence[str]) -> list[str]:
    """Donne à chaque feuille un nom qu'Excel accepte.

    Args:
        titres: Les noms voulus.

    Returns:
        Les noms : 31 caractères au plus, sans signe refusé, et tous différents. Excel ne voit pas
        de différence entre « Lots » et « LOTS ».
    """
    noms: list[str] = []
    pris = {*_NOMS_PRIS}
    for rang, titre in enumerate(titres, 1):
        propre = " ".join(titre.translate(_INTERDITS).split()).strip("' ") or f"Feuille {rang}"
        nom, fois = _raccourcir(propre), 1
        while nom.casefold() in pris:
            fois += 1
            nom = _raccourcir(propre, f" ({fois})")
        pris.add(nom.casefold())
        noms.append(nom)
    return noms


class _Feuille:
    """Une feuille en train de s'écrire."""

    def __init__(self, classeur: Any, nom: str, colonnes: Sequence[Colonne]) -> None:  # noqa: ANN401
        """Ouvre une feuille, et écrit ses titres.

        Args:
            classeur: Le fichier, tel que XlsxWriter l'ouvre.
            nom: Nom de la feuille.
            colonnes: Ses colonnes. Celle du numéro vient avant, sans la nommer.
        """
        titres = [NUMERO, *(colonne.titre_complet for colonne in colonnes)]
        self._feuille: Worksheet = classeur.add_worksheet(nom)
        self._titres = titres
        entete = {"bold": True, "bottom": 1}
        self._entete: Format = classeur.add_format(entete)
        self._entete_de_nombres: Format = classeur.add_format({**entete, **_A_DROITE})
        # Une case dont le texte commence par « = » en deviendrait une, une fois corrigée.
        self._protege: Format = classeur.add_format({"quote_prefix": True})
        self._numero: Format = classeur.add_format({"align": "left"})
        self._jour: Format = classeur.add_format({"num_format": "dd/mm/yyyy", "align": "left"})
        self._jour_et_heure: Format = classeur.add_format(
            {"num_format": "dd/mm/yyyy hh:mm", "align": "left"}
        )
        self._heure: Format = classeur.add_format({"num_format": "hh:mm", "align": "left"})
        self._entier: Format = classeur.add_format({"num_format": "#,##0", **_A_DROITE})
        # Un format par colonne, celle du numéro comprise : « #,##0.00 » pour une somme.
        a_virgule: dict[int, Format] = {
            decimales: classeur.add_format({"num_format": f"#,##0.{'0' * decimales}", **_A_DROITE})
            for decimales in {colonne.decimales or 2 for colonne in colonnes}
        }
        self._decimales = [2, *(colonne.decimales or 2 for colonne in colonnes)]
        self._a_virgule = [
            self._numero,
            *(a_virgule[decimales] for decimales in self._decimales[1:]),
        ]
        self._largeurs = [len(titre) for titre in titres]

    def remplir(self, lignes: Iterable[Sequence[object]]) -> None:
        """Écrit les lignes sous les titres.

        Args:
            lignes: Les valeurs de chacune, dans l'ordre des titres.
        """
        rangees = list(lignes)
        nombres = {
            colonne
            for rangee in rangees
            for colonne, valeur in enumerate(rangee)
            if colonne > 0 and isinstance(valeur, int | Decimal) and not isinstance(valeur, bool)
        }
        for colonne, titre in enumerate(self._titres):
            entete = self._entete_de_nombres if colonne in nombres else self._entete
            self._feuille.write_string(0, colonne, titre, entete)
        # Des francs n'ont pas de centimes : « ,00 » ne se montre que si une somme en a.
        centimes = {
            colonne
            for rangee in rangees
            for colonne, valeur in enumerate(rangee)
            if isinstance(valeur, Decimal) and valeur != valeur.to_integral_value()
        }
        for rang, rangee in enumerate(rangees, 1):
            for colonne, valeur in enumerate(rangee):
                a_virgule = self._a_virgule[colonne] if colonne in centimes else None
                self._ecrire(rang, colonne, valeur, a_virgule)
        for colonne, largeur in enumerate(self._largeurs):
            moindre, plus_grande = _LARGEURS
            self._feuille.set_column(
                colonne, colonne, min(max(largeur + _MARGE, moindre), plus_grande)
            )
        self._feuille.freeze_panes(1, 0)
        if rangees:
            self._feuille.autofilter(0, 0, len(rangees), len(self._titres) - 1)
        # Une fois imprimée : toutes les colonnes sur la largeur d'un A4 couché, titres répétés.
        self._feuille.set_landscape()
        self._feuille.set_paper(9)
        self._feuille.fit_to_pages(1, 0)
        self._feuille.repeat_rows(0)

    def _ecrire(self, rang: int, colonne: int, valeur: object, a_virgule: Format | None) -> None:
        """Écrit une case.

        Args:
            rang: Sa ligne, à partir de 0.
            colonne: Sa colonne, à partir de 0.
            valeur: Ce qu'elle montre. None la laisse vide.
            a_virgule: Format des nombres de cette colonne, si l'un a des décimales.
        """
        match valeur:
            case None | "":
                return
            case bool():
                self._feuille.write_string(rang, colonne, "Oui" if valeur else "Non")
                longueur = 3
            case int() if len(str(abs(valeur))) <= _CHIFFRES:
                format_ = self._numero if colonne == 0 else self._entier
                self._feuille.write_number(rang, colonne, valeur, format_)
                longueur = len(f"{valeur:_}")
            case Decimal():
                # Excel ne garde que quinze chiffres, et un nombre du contrat en a quatorze au plus.
                self._feuille.write_number(rang, colonne, float(valeur), a_virgule or self._entier)
                # Trop étroite, une case montre « ### » : elle compte les décimales du format.
                decimales = self._decimales[colonne] if a_virgule else 2
                longueur = len(f"{valeur:_.{decimales}f}")
            case datetime() if valeur.date() >= _PREMIER_JOUR and valeur.time() != time():
                self._feuille.write_datetime(rang, colonne, valeur, self._jour_et_heure)
                longueur = 16
            case datetime():
                # Minuit : Excel n'y verrait qu'une date, et l'import dirait que l'heure manque.
                texte = _en_texte(valeur)
                self._feuille.write_string(rang, colonne, texte)
                longueur = len(texte)
            case time():
                self._feuille.write_datetime(rang, colonne, cast("Any", valeur), self._heure)
                longueur = 5
            case date() if valeur >= _PREMIER_JOUR:
                self._feuille.write_datetime(rang, colonne, cast("Any", valeur), self._jour)
                longueur = 10
            case _:
                texte = _en_texte(valeur)
                protege = self._protege if texte.startswith(_FORMULES) else None
                self._feuille.write_string(rang, colonne, texte, protege)
                longueur = max(len(ligne) for ligne in texte.split("\n"))
        self._largeurs[colonne] = max(self._largeurs[colonne], longueur)


def _en_texte(valeur: object) -> str:
    """Écrit une valeur comme un texte qu'une case accepte.

    Args:
        valeur: La valeur. Une date y vient si Excel ne la connaît pas.

    Returns:
        Le texte, qui finit par « (coupé) » s'il ne tenait pas.
    """
    if isinstance(valeur, datetime):
        return f"{_en_texte(valeur.date())} à {horloge.ecrire_l_heure(valeur)}"
    if isinstance(valeur, date):
        # « %Y » n'écrit pas toujours quatre chiffres.
        return f"{valeur:%d/%m}/{valeur.year:04}"
    texte = str(valeur)
    # Excel compte deux caractères pour un émoji, là où Python en compte un.
    ecrit = texte.encode("utf-16-le")
    if len(ecrit) <= TEXTE_MAXIMAL * 2:
        return texte
    return ecrit[: (TEXTE_MAXIMAL - len(_COUPE)) * 2].decode("utf-16-le", "ignore") + _COUPE


def _raccourcir(nom: str, suite: str = "") -> str:
    """Coupe le nom d'une feuille à la longueur qu'Excel accepte.

    Args:
        nom: Le nom voulu.
        suite: À garder en entier à la fin, comme « (2) ».

    Returns:
        Le nom, qui finit par « … » s'il a été coupé.
    """
    reste = _NOM_MAXIMAL - len(suite)
    # Une apostrophe à la fin serait refusée aussi.
    return (nom if len(nom) <= reste else nom[: reste - 1].rstrip("' ") + "…") + suite


def colonnes_montrees(forme: type[Forme], colonnes: Iterable[Colonne]) -> list[Colonne]:
    """Garde les colonnes que la personne peut voir.

    Args:
        forme: Forme de ce qui s'écrit.
        colonnes: Les colonnes.

    Returns:
        Les mêmes, sans celles d'un champ réservé qui lui est fermé.
    """
    caches = champs_caches(forme)
    return [colonne for colonne in colonnes if colonne.champ not in caches]


def controler_la_colonne(forme: type[Forme], colonne: Colonne) -> None:
    """Contrôle qu'une colonne peut s'écrire.

    Args:
        forme: Forme de ce qui s'écrit.
        colonne: La colonne.

    Raises:
        ValueError: Le champ n'existe pas, porte des lignes, ou une valeur de sa liste de choix
            n'a pas de nom. Ou plusieurs se cochent, et l'un des noms porte ce qui les sépare.
    """
    if colonne.champ not in forme.model_fields:
        raise ValueError(f"« {colonne.champ} » n'est pas un champ de {forme.__name__}")
    if forme_des_lignes(forme, colonne.champ):
        raise ValueError(
            f"« {colonne.champ} » porte des lignes : elles ont leur feuille, avec « Lignes »"
        )
    for genre in genres(forme.model_fields[colonne.champ].annotation):
        for valeur in liste_de_choix(genre) or ():
            if valeur.value not in colonne.choix:
                raise ValueError(
                    f"la valeur « {valeur.value} » de « {colonne.champ} » n'a pas de nom : "
                    "ajoutez-la à « choix »"
                )
            nom = colonne.choix[valeur.value]
            if get_origin(genre) is list and ENTRE_DEUX_CHOIX.search(nom):
                raise ValueError(
                    f"le choix « {nom} » de « {colonne.champ} » porte une virgule, un "
                    "point-virgule ou un retour à la ligne : dans une case, ce signe sépare "
                    "deux choix"
                )


def forme_des_lignes(forme: type[Forme], champ: str) -> type[Forme] | None:
    """Donne la forme des lignes que porte un champ.

    Args:
        forme: Forme de l'élément.
        champ: Nom du champ.

    Returns:
        La forme d'une ligne, ou None si ce champ n'en porte pas.
    """
    trouve = forme.model_fields.get(champ)
    if trouve is None:
        return None
    # Un groupe réservé à un droit s'écrit « list[Billet] | None ».
    for genre in (trouve.annotation, *get_args(trouve.annotation)):
        for porte in get_args(genre) if get_origin(genre) is list else ():
            if isinstance(porte, type) and issubclass(porte, Forme):
                return porte
    return None


def lire_la_colonne(source: Forme, colonne: Colonne) -> object:
    """Lit ce qu'une colonne montre d'un élément ou d'une ligne.

    Args:
        source: L'élément, ou la ligne.
        colonne: La colonne.

    Returns:
        La valeur, prête à écrire.
    """
    for porteur, montrer in _A_NOMMER.items():
        nommes = getattr(source, porteur, None)
        if isinstance(nommes, Forme) and colonne.champ in type(nommes).model_fields:
            return montrer(getattr(nommes, colonne.champ))
    valeur: object = getattr(source, colonne.champ)
    if isinstance(valeur, Enum):
        return colonne.choix[str(valeur.value)]
    if colonne.choix and valeur is not None:
        # Plusieurs choix cochés, dans une seule case : l'import les relit ainsi.
        return ", ".join(colonne.choix[str(code.value)] for code in cast("list[Enum]", valeur))
    return valeur


def _montrer_les_fichiers(fichiers: Iterable[Any] | None) -> str:
    """Donne les noms de fichiers joints.

    Args:
        fichiers: Les fichiers, dans la forme du contrat.

    Returns:
        Leurs noms, séparés par des virgules.
    """
    return ", ".join(str(fichier.nom) for fichier in fichiers or ())


_A_NOMMER: Mapping[str, Callable[[Any], object]] = {
    "noms": lambda nom: nom,
    "joints": _montrer_les_fichiers,
}
"""Champs du contrat qui donnent un nom à lire à la place d'un identifiant."""
