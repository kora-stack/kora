"""Explique une erreur Python en quelques lignes, au plus près de sa cause.

Une trace Python complète traverse surtout des bibliothèques. Ce module montre
le dernier endroit du projet par où l'erreur est passée, avec son code::

    ZeroDivisionError : division by zero
    backend/app/factures.py:12, dans calculer
        11 |     total = somme(lignes)
    >   12 |     return total / nombre
        13 |

Il sert à « kora dev », pour les erreurs d'une demande (app/erreurs.py) et pour
celles du chargement (app/demarrage.py). En production, le journal garde la
trace complète.
"""

import linecache
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import cast

# Ces dossiers sont dans le projet, mais leur code vient d'ailleurs.
DOSSIERS_ECARTES = {".venv", "node_modules"}


@dataclass(frozen=True, slots=True)
class Endroit:
    """Une ligne de code dans un fichier.

    Attributes:
        fichier: Chemin complet du fichier.
        ligne: Numéro de la ligne, à partir de 1.
        fonction: Nom de la fonction qui contient la ligne. Vide si la ligne est
            hors de toute fonction, ou si on ne le connaît pas.
    """

    fichier: str
    ligne: int
    fonction: str = ""


def expliquer(erreur: BaseException, racine: Path, repli: Endroit | None = None) -> list[str]:
    """Explique une erreur, la ligne la plus importante d'abord.

    Le résultat donne le genre de l'erreur et son message, l'endroit du projet en
    cause avec son code, puis la première cause si une autre erreur l'a déclenchée.

    Args:
        erreur: L'erreur attrapée. Un groupe d'erreurs est ouvert : c'est sa
            première erreur qui est expliquée.
        racine: Dossier du projet. Les chemins affichés en partent, et le code qui
            se trouve ailleurs est ignoré.
        repli: Endroit à montrer si l'erreur n'est passée par aucune ligne du
            projet, par exemple la route demandée. Sans lui, aucun code n'est
            montré dans ce cas.

    Returns:
        Les lignes à afficher, sans retour à la ligne final ni marge.

    Example:
        Expliquer une erreur dans un script du projet::

            try:
                importer(fichier)
            except Exception as erreur:
                for ligne in expliquer(erreur, RACINE):
                    print(ligne)
    """
    # D'abord ce qui s'est passé et où, puis ce qui l'a déclenché.
    erreur = _au_fond_du_groupe(erreur)
    lignes = [*_nommer(erreur), *_situer(erreur, racine, repli)]
    cause = _premiere_cause(erreur)
    if cause is not None:
        premiere, *suite = _nommer(cause)
        lignes += [f"Première cause : {premiere}", *suite, *_situer(cause, racine)]
    return lignes


def _au_fond_du_groupe(erreur: BaseException) -> BaseException:
    """Cherche la première vraie erreur d'un groupe.

    Python réunit dans un ExceptionGroup les erreurs de tâches simultanées. Le
    groupe lui-même n'apprend rien au lecteur.

    Args:
        erreur: Une erreur quelconque, groupe ou non.

    Returns:
        La première erreur du groupe, même si des groupes en contiennent
        d'autres. Une erreur qui n'est pas un groupe est rendue telle quelle.

    Example:
        Un groupe qui en contient un autre::

            interne = ExceptionGroup("tâches", [ValueError("au fond")])
            _au_fond_du_groupe(ExceptionGroup("tout", [interne]))
            # ValueError("au fond")
    """
    courante = erreur
    # Un groupe peut en contenir un autre.
    while isinstance(courante, BaseExceptionGroup):
        groupe = cast("BaseExceptionGroup[BaseException]", courante)
        courante = groupe.exceptions[0]
    return courante


def _premiere_cause(erreur: BaseException) -> BaseException | None:
    """Remonte jusqu'à l'erreur qui a déclenché toutes les autres.

    Args:
        erreur: La dernière erreur levée, celle qui a été attrapée.

    Returns:
        L'erreur d'origine, ou None si aucune autre ne précède celle-ci.

    Example:
        Une erreur levée à la place d'une autre::

            try:
                tarifs["vis"]                                # KeyError
            except KeyError as erreur:
                raise ValueError("tarif inconnu") from erreur

        Pour la ValueError attrapée ensuite, la fonction rend la KeyError.
    """
    # Deux erreurs peuvent se désigner l'une l'autre : on retient celles déjà
    # vues, pour ne pas tourner sans fin.
    vues = {id(erreur)}
    trouvee: BaseException | None = None
    courante = erreur
    while True:
        # __cause__ vient de « raise … from … » ; __context__, d'une erreur levée
        # pendant qu'on en traitait une autre. « from None » écarte la seconde.
        suivante = courante.__cause__
        if suivante is None and not courante.__suppress_context__:
            suivante = courante.__context__
        if suivante is None or id(suivante) in vues:
            return trouvee
        vues.add(id(suivante))
        trouvee = courante = _au_fond_du_groupe(suivante)


def _nommer(erreur: BaseException) -> list[str]:
    """Donne le genre d'une erreur et son message.

    Args:
        erreur: L'erreur à nommer.

    Returns:
        Une première ligne « Genre : message », puis les autres lignes du message,
        décalées. Sans message, le genre seul.

    Example:
        Avec un message, puis sans::

            _nommer(ValueError("montant refusé"))  # ["ValueError : montant refusé"]
            _nommer(ValueError())  # ["ValueError"]
    """
    # Le texte d'une faute de syntaxe répète le fichier et la ligne.
    message = (erreur.msg if isinstance(erreur, SyntaxError) else str(erreur)).strip()
    genre = type(erreur).__name__
    if not message:
        return [genre]
    # Les lignes suivantes sont décalées, pour rester sous la première.
    premiere, *suite = message.splitlines()
    return [f"{genre} : {premiere}", *(f"  {ligne}" for ligne in suite)]


def _situer(erreur: BaseException, racine: Path, repli: Endroit | None = None) -> list[str]:
    """Donne l'endroit du projet où une erreur s'est produite, avec son code.

    Args:
        erreur: L'erreur à situer.
        racine: Dossier du projet.
        repli: Endroit à montrer si l'erreur n'est passée par aucune ligne du
            projet.

    Returns:
        Une ligne « fichier:ligne, dans fonction », puis l'extrait de code. Une
        liste vide si aucun endroit n'est connu.

    Example:
        Une erreur levée dans une route::

            _situer(erreur, RACINE)
            # ["backend/app/systeme.py:18, dans lire_etat",
            #  "    17 | async def lire_etat() -> Etat:",
            #  ">   18 |     return 1 / 0"]
    """
    endroit = _endroit(erreur, racine) or repli
    if endroit is None:
        return []
    # Un chemin relatif est plus court, et l'éditeur l'ouvre d'un clic.
    chemin = Path(endroit.fichier)
    if chemin.is_relative_to(racine):
        chemin = chemin.relative_to(racine)
    dans = f", dans {endroit.fonction}" if endroit.fonction else ""
    return [f"{chemin.as_posix()}:{endroit.ligne}{dans}", *_extrait(endroit)]


def _endroit(erreur: BaseException, racine: Path) -> Endroit | None:
    """Cherche la dernière ligne du projet par où une erreur est passée.

    Args:
        erreur: L'erreur à situer. Pour une faute de syntaxe, c'est la ligne mal
            écrite qui est rendue.
        racine: Dossier du projet.

    Returns:
        L'endroit trouvé, ou None si l'erreur n'a traversé que des bibliothèques.

    Example:
        Un texte JSON mal écrit, lu par une fonction du projet. L'erreur naît
        dans la bibliothèque json, mais l'endroit rendu est l'appel::

            _endroit(erreur, RACINE)
            # Endroit("/…/backend/app/lecture.py", 5, "lire")
    """
    # Un fichier mal écrit n'a pas été exécuté : il n'est pas dans la trace,
    # mais l'erreur le nomme.
    if isinstance(erreur, SyntaxError):
        fichier, ligne = erreur.filename, erreur.lineno
        if fichier and ligne and _du_projet(fichier, racine):
            return Endroit(fichier, ligne)
    # La trace va du premier appel au dernier : on part de la fin, au plus
    # près de l'erreur, et on s'arrête à la première ligne du projet.
    for passage in reversed(traceback.extract_tb(erreur.__traceback__)):
        if passage.lineno and _du_projet(passage.filename, racine):
            fonction = "" if passage.name == "<module>" else passage.name
            return Endroit(passage.filename, passage.lineno, fonction)
    return None


def _du_projet(fichier: str, racine: Path) -> bool:
    """Dit si un fichier fait partie du code du projet.

    Args:
        fichier: Chemin complet du fichier.
        racine: Dossier du projet.

    Returns:
        Vrai si le fichier est dans le projet, hors des dépendances installées
        (backend/.venv et node_modules).

    Example:
        Le code du projet, puis celui d'une dépendance::

            _du_projet("/projet/backend/app/front.py", Path("/projet"))  # True
            _du_projet("/projet/backend/.venv/lib/x.py", Path("/projet"))  # False
    """
    chemin = Path(fichier)
    return chemin.is_relative_to(racine) and DOSSIERS_ECARTES.isdisjoint(chemin.parts)


def _extrait(endroit: Endroit) -> list[str]:
    """Lit la ligne en cause et ses deux voisines.

    Args:
        endroit: La ligne à montrer.

    Returns:
        Trois lignes au plus, numérotées ; celle en cause est marquée d'un « > ».
        Une liste vide si le fichier n'est plus lisible.

    Example:
        La ligne 12 d'un fichier::

            _extrait(Endroit("/projet/backend/app/factures.py", 12))
            # ["    11 |     total = somme(lignes)",
            #  ">   12 |     return total / nombre",
            #  "    13 | "]
    """
    # Le fichier a pu être corrigé depuis la dernière lecture.
    linecache.checkcache(endroit.fichier)
    lignes: list[str] = []
    for numero in range(max(1, endroit.ligne - 1), endroit.ligne + 2):
        code = linecache.getline(endroit.fichier, numero)
        # Vide au-delà de la fin du fichier.
        if code:
            marque = ">" if numero == endroit.ligne else " "
            lignes.append(f"{marque} {numero:>4} | {code.rstrip()}")
    return lignes
