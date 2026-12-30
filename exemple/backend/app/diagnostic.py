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

« raconter » dit la même chose sans aucun message, pour les notes de la console de
diagnostic (app/carnet.py).
"""

import linecache
import sysconfig
import traceback
from dataclasses import dataclass, replace
from functools import lru_cache
from inspect import currentframe
from pathlib import Path
from typing import Any, cast

from greenlet import getcurrent

# Ces dossiers sont dans le projet, mais leur code vient d'ailleurs.
DOSSIERS_ECARTES = {".venv", "node_modules"}

PYTHON_LIVRE = "python"
"""Dossier d'un paquet installé où sont Python et ses bibliothèques, à côté du code du projet."""

LIVRES = ("backend/", f"{PYTHON_LIVRE}/")
"""Débuts des chemins que connaît le code compilé d'un paquet installé."""

LIGNES_GARDEES = 20
"""Lignes traversées que « raconter » garde, les plus proches de l'erreur."""

_LONGUEUR = 200
"""Longueur, en caractères, d'un nom gardé par « raconter »."""

_BIBLIOTHEQUES = "site-packages"
_PYTHON = Path(sysconfig.get_path("stdlib"))
_MODULES = Path("backend", "app", "modules")
_BASE = Path("backend", "app", "base")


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


def raconter(erreur: BaseException, racine: Path, repli: Endroit | None = None) -> dict[str, Any]:
    """Dit où une erreur s'est produite, sans aucun mot de son message.

    Un message cite souvent ce que quelqu'un a saisi : « Key (email)=(awa@…) already exists ». Il
    n'a rien à faire dans une note que l'on envoie au développeur.

    Args:
        erreur: L'erreur attrapée. Un groupe d'erreurs est ouvert.
        racine: Dossier du projet.
        repli: La route demandée. C'est elle qui est montrée si elle est dans un module et que
            l'erreur, elle, n'est passée que par le socle de Kora.

    Returns:
        Le genre de l'erreur, l'endroit à regarder, les lignes traversées, de la première à la
        dernière, et la première cause s'il y en a une. Les noms sont ceux d'OpenTelemetry.

    Example:
        Une clé absente d'un dictionnaire, dans un module::

            raconter(erreur, RACINE)
            # {"exception.type": "KeyError",
            #  "code.file.path": "backend/app/modules/ordonnances/impression.py",
            #  "code.line.number": 48, "code.function.name": "imprimer",
            #  "lignes": […]}
    """
    erreur = _au_fond_du_groupe(erreur)
    dit = _raconter_une(erreur, racine, repli)
    cause = _premiere_cause(erreur)
    if cause is not None:
        dit["cause"] = _raconter_une(cause, racine)
    return dit


def appelant(racine: Path) -> Endroit | None:
    """Cherche la ligne du projet qui a mené jusqu'ici, par exemple celle qui lance une recherche.

    Args:
        racine: Dossier du projet.

    Returns:
        La ligne d'un module la plus proche. Sans module, celle du socle, de préférence hors de
        « app/base », par où passent toutes les recherches. None si le projet n'y est pour rien.
    """
    # SQLAlchemy parle à la base depuis un « greenlet » : les appels d'avant sont chez son parent.
    ici, cadre = getcurrent(), currentframe()
    # Cette fonction-ci n'a rien demandé.
    cadre = cadre and cadre.f_back
    trouve, rang = None, 0
    while True:
        while cadre is not None:
            code = cadre.f_code
            ce_rang = _rang(code.co_filename, racine)
            if code.co_name == "__call__" and ce_rang < _LE_PLUS_HAUT:
                # Un « middleware » entoure chaque demande : il n'explique aucune recherche.
                ce_rang = 0
            if ce_rang > rang:
                trouve, rang = Endroit(code.co_filename, cadre.f_lineno, code.co_name), ce_rang
                if rang == _LE_PLUS_HAUT:
                    return trouve
            cadre = cadre.f_back
        if ici.parent is None:
            return trouve
        ici = ici.parent
        cadre = ici.gr_frame


_LE_PLUS_HAUT = 3


@lru_cache(maxsize=4096)
def _rang(fichier: str, racine: Path) -> int:
    """Dit si un fichier explique une recherche. Le même revient sans cesse : la réponse est gardée.

    Args:
        fichier: Chemin donné par Python.
        racine: Dossier du projet.

    Returns:
        3 pour un module, 2 pour le reste du projet, 1 pour « app/base », 0 pour ce qui vient
        d'ailleurs.
    """
    complet = _complet(fichier, racine)
    if not _du_projet(complet, racine):
        return 0
    if _du_module(complet, racine):
        return _LE_PLUS_HAUT
    return 1 if Path(complet).is_relative_to(racine / _BASE) else 2


def decrire(endroit: Endroit, racine: Path) -> dict[str, Any]:
    """Décrit une ligne de code dans une note, avec les noms d'OpenTelemetry.

    Args:
        endroit: La ligne, avec le chemin donné par Python.
        racine: Dossier du projet.

    Returns:
        Son fichier depuis le projet, son numéro et sa fonction.
    """
    return _decrire(replace(endroit, fichier=_complet(endroit.fichier, racine)), racine)


def _raconter_une(
    erreur: BaseException, racine: Path, repli: Endroit | None = None
) -> dict[str, Any]:
    """Raconte une erreur sans sa cause.

    Args:
        erreur: L'erreur.
        racine: Dossier du projet.
        repli: La route demandée, comme pour « raconter ».

    Returns:
        Ce que « raconter » rend, sans « cause ».
    """
    passages = [
        Endroit(_complet(p.filename, racine), p.lineno or 0, p.name)
        for p in traceback.extract_tb(erreur.__traceback__)
    ]
    if repli is not None:
        repli = replace(repli, fichier=_complet(repli.fichier, racine))
    dit: dict[str, Any] = {"exception.type": type(erreur).__name__[:_LONGUEUR]}
    # D'abord un module : le socle de Kora est sur le chemin de toutes les erreurs, et réunirait
    # des fautes qui n'ont rien à voir.
    dans_un_module = [p for p in passages if _du_module(p.fichier, racine)]
    if dans_un_module:
        endroit = dans_un_module[-1]
    elif repli is not None and _du_module(repli.fichier, racine):
        endroit = repli
    else:
        endroit = _endroit(erreur, racine) or repli
    if endroit is not None:
        dit |= _decrire(endroit, racine)
    dit["lignes"] = [_decrire(p, racine) for p in passages[-LIGNES_GARDEES:]]
    return dit


def _complet(fichier: str, racine: Path) -> str:
    """Rend le chemin complet d'un fichier traversé par une erreur.

    Args:
        fichier: Chemin donné par Python.
        racine: Dossier du projet.

    Returns:
        Le même, sauf dans un paquet installé : le code y est compilé d'avance, et ne connaît que
        son chemin depuis le projet, écrit comme sur le poste qui l'a construit. Une bibliothèque
        écrite en C donne aussi un chemin sans début, « asyncpg/protocol/protocol.pyx » : elle
        reste telle quelle, sans quoi elle passerait pour le code du projet.

    Example:
        Un module, chez le client::

            _complet("backend/app/modules/billets/metier.py", Path("/opt/kora/cinema/application"))
            # "/opt/kora/cinema/application/backend/app/modules/billets/metier.py"
    """
    # « <string> » et « <frozen …> » ne sont pas des fichiers.
    if fichier.startswith("<") or Path(fichier).is_absolute():
        return fichier
    fichier = fichier.replace("\\", "/")
    return str(racine / fichier) if fichier.startswith(LIVRES) else fichier


def _du_module(fichier: str, racine: Path) -> bool:
    """Dit si un fichier est dans un module du projet, et non dans le socle de Kora.

    Args:
        fichier: Chemin complet du fichier.
        racine: Dossier du projet.

    Returns:
        Vrai s'il est sous « backend/app/modules ».
    """
    return Path(fichier).is_relative_to(racine / _MODULES)


def _decrire(endroit: Endroit, racine: Path) -> dict[str, Any]:
    """Décrit une ligne de code avec les noms d'OpenTelemetry.

    Args:
        endroit: La ligne.
        racine: Dossier du projet.

    Returns:
        Son fichier, son numéro et sa fonction. Le fichier part du projet, ou du nom de sa
        bibliothèque : le reste du chemin dirait où le serveur range ses programmes.
    """
    chemin = Path(endroit.fichier)
    if _BIBLIOTHEQUES in chemin.parts:
        suite = chemin.parts[chemin.parts.index(_BIBLIOTHEQUES) + 1 :]
        court = Path(*suite)
    elif _du_projet(endroit.fichier, racine):
        court = chemin.relative_to(racine)
    elif chemin.is_relative_to(_PYTHON):
        court = "python" / chemin.relative_to(_PYTHON)
    else:
        court = Path(chemin.name)
    return {
        "code.file.path": court.as_posix()[:_LONGUEUR],
        "code.line.number": endroit.ligne,
        "code.function.name": endroit.fonction[:_LONGUEUR],
    }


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
        fichier, ligne = _complet(erreur.filename or "<inconnu>", racine), erreur.lineno
        if ligne and _du_projet(fichier, racine):
            return Endroit(fichier, ligne)
    # La trace va du premier appel au dernier : on part de la fin, au plus
    # près de l'erreur, et on s'arrête à la première ligne du projet.
    for passage in reversed(traceback.extract_tb(erreur.__traceback__)):
        fichier = _complet(passage.filename, racine)
        if passage.lineno and _du_projet(fichier, racine):
            fonction = "" if passage.name == "<module>" else passage.name
            return Endroit(fichier, passage.lineno, fonction)
    return None


def _du_projet(fichier: str, racine: Path) -> bool:
    """Dit si un fichier fait partie du code du projet.

    Args:
        fichier: Chemin complet du fichier.
        racine: Dossier du projet.

    Returns:
        Vrai si le fichier est dans le projet, hors des dépendances installées
        (backend/.venv et node_modules, ou python dans un paquet installé).

    Example:
        Le code du projet, puis celui d'une dépendance::

            _du_projet("/projet/backend/app/front.py", Path("/projet"))  # True
            _du_projet("/projet/backend/.venv/lib/x.py", Path("/projet"))  # False
    """
    chemin = Path(fichier)
    if not chemin.is_relative_to(racine) or chemin.is_relative_to(racine / PYTHON_LIVRE):
        return False
    return DOSSIERS_ECARTES.isdisjoint(chemin.parts)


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
