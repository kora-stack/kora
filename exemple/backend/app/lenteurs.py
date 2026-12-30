"""Dit ce qu'une page ou un travail de fond a demandé à la base, sans aucune valeur.

Une liste des chambres met quatre secondes : la console de diagnostic montre « 200 fois la même
recherche », son texte, et la ligne du projet qui la lance. Ce texte vient de PostgreSQL, et un
développeur a pu y écrire une saisie au lieu de la lier. Ici, tout nombre et tout texte devient
« ? » avant d'aller dans une note (app/carnet.py) : tests/test_lenteurs.py le contrôle.

Rien de tout cela ne se fait pour une demande rapide.
"""

import heapq
import re
from pathlib import Path
from typing import Any

from app.base.duree import Mesure, Recherche, apercu
from app.diagnostic import decrire

LENTE = 1
"""Secondes au-delà desquelles une demande est notée, même réussie."""

LONG = 60
"""La même chose pour un travail de fond."""

GARDEES = 20
"""Recherches différentes gardées par note, les plus lourdes d'abord."""

LONGUEUR = 1000
"""Lettres gardées du texte d'une recherche."""

_LETTRES_LUES = 10_000
_LETTRES_EN_TOUT = 30_000
"""Lettres nettoyées au plus, par recherche et par note. Une liste de cent mille valeurs ne doit pas
ajouter à une page déjà lente, ni faire attendre les autres visiteurs. La coupure peut tomber dans
un texte : ce qui n'est pas fermé est retiré."""

_JETON = re.compile(
    r"""
    (?=--|/\*|["'$\d.]|[eEnNbBxX]'|[uU]&')                          # sans quoi, rien à retirer
    (?:
      --[^\r\n]*                                                     # commentaire d'une ligne
    | (?P<bloc> /\* )                                                # commentaire, imbriqué parfois
    | (?P<nom> "[^"]*(?:""[^"]*)*(?:"|\Z) )                          # nom d'une colonne
    | (?P<valeur>
          (?<![\w$])[eE]'(?:[^'\\]|\\.|'')*+                        # E'l\'eau'
          # Repris à la ligne, un texte garde les règles de son début : E'l'\n'\'eau'
          (?:'(?:[ \t\f\v]|--[^\r\n]*+)*+[\r\n](?:\s|--[^\r\n]*+)*+'(?:[^'\\]|\\.|'')*+)*+
          (?:'|\\?\Z)
        | (?:(?<![\w$])(?:[nNbBxX]|[uU]&))?'[^']*(?:''[^']*)*(?:'|\Z)
        | (?<![\w$])\$(?P<marque>(?:[^\W\d]\w*)?)\$.*?(?:\$(?P=marque)\$|\Z)
        | (?<![\w$])\$\d+                                            # valeur liée, et son type
          (?:::(?:(?:TIMESTAMP|TIME)\ WITH(?:OUT)?\ TIME\ ZONE|DOUBLE\ PRECISION|\w+)
             (?:\(\d+(?:,\s*\d+)?\))?(?:\[\])?)?
        | (?<![\w$])(?:\d|\.\d)[\w.]*
          (?:(?<=[eE])(?:[+-]\d+|'(?:[^'\\]|\\.|'')*+'?))?             # 1e-5, ou 1E'l\'eau'
      )
    )
    """,
    re.DOTALL | re.VERBOSE,
)
_NOM_SIMPLE = re.compile(r'"[a-z_][a-z0-9_]*"')
_BORNE = re.compile(r"/\*|\*/")
_LISTE = re.compile(r"([(\[])\s*\?(?:\s*,\s*\?)+\s*([)\]])")
_SUITE = re.compile(r"\(\?\)(?:\s*,\s*\(\?\))+")


def sans_valeurs(sql: str) -> str:
    """Retire d'une recherche tout ce qui pourrait nommer quelqu'un.

    Args:
        sql: Le texte reçu par PostgreSQL.

    Returns:
        Le même sur une ligne, sans commentaire, où chaque valeur est « ? ». Une liste de valeurs
        n'en montre qu'une : deux pages de tailles différentes font la même recherche. Une colonne
        nommée autrement qu'en minuscules sans accent est aussi « ? » : son nom peut être une
        saisie.

    Example:
        Une recherche écrite à la main::

            sans_valeurs("select nom from patients where nom = 'Awa' and id in (3, 4)")
            # "select nom from patients where nom = ? and id in (?)"
    """
    sql = sql[:_LETTRES_LUES]
    morceaux: list[str] = []
    ici = 0
    while trouve := _JETON.search(sql, ici):
        morceaux.append(sql[ici : trouve.start()])
        ici = trouve.end()
        if trouve["valeur"]:
            morceaux.append("?")
        elif trouve["nom"]:
            morceaux.append(trouve[0] if _NOM_SIMPLE.fullmatch(trouve[0]) else '"?"')
        elif trouve["bloc"]:
            fin = _fin_du_commentaire(sql, ici)
            morceaux.append(" " if fin else "?")
            ici = fin or len(sql)
    morceaux.append(sql[ici:])
    propre = " ".join("".join(morceaux).split())
    propre = _SUITE.sub("(?)", _LISTE.sub(r"\1?\2", propre))
    return propre if len(propre) <= LONGUEUR else propre[: LONGUEUR - 1] + "…"


def _fin_du_commentaire(sql: str, ici: int) -> int:
    """Cherche où finit un commentaire, qui peut en contenir d'autres.

    Args:
        sql: Le texte.
        ici: Juste après son ouverture.

    Returns:
        L'endroit juste après sa fermeture, ou 0 s'il n'est pas fermé.
    """
    ouverts = 1
    for borne in _BORNE.finditer(sql, ici):
        ouverts += 1 if borne[0] == "/*" else -1
        if not ouverts:
            return borne.end()
    return 0


def raconter_les_recherches(mesure: Mesure, racine: Path) -> dict[str, Any]:
    """Dit ce qu'une demande a demandé à la base, pour sa note.

    Args:
        mesure: Ce qui a été compté.
        racine: Dossier du projet.

    Returns:
        « recherches_faites », leur nombre, et « recherches », les plus lourdes d'abord : le texte
        sans valeur, le nombre de fois, la durée de toutes et de la plus longue en millisecondes,
        et la ligne du projet. Les noms sont ceux d'OpenTelemetry quand il en a un.
    """
    lourdes = sorted(mesure.recherches.items(), key=lambda r: r[1].secondes, reverse=True)
    reunies: dict[str, Recherche] = {}
    # Nettoyer coûte cher : une seule fois pour celles qui ne diffèrent que par leurs valeurs.
    propres: dict[str, str] = {}
    lettres = 0
    for sql, recherche in lourdes:
        vue = apercu(sql)
        if vue not in propres:
            if lettres >= _LETTRES_EN_TOUT:
                continue
            lettres += min(len(sql), _LETTRES_LUES)
            propres[vue] = sans_valeurs(sql)
        # La première est la plus lourde : c'est sa ligne que l'on montre.
        meme = reunies.setdefault(propres[vue], Recherche(endroit=recherche.endroit))
        meme.fois += recherche.fois
        meme.secondes += recherche.secondes
        meme.maximum = max(meme.maximum, recherche.maximum)
    gardees = heapq.nlargest(GARDEES, reunies.items(), key=lambda r: r[1].secondes)
    return {
        "recherches_faites": mesure.faites,
        "recherches": [
            {
                "db.query.text": texte,
                "fois": recherche.fois,
                "ms": round(recherche.secondes * 1000, 1),
                "max_ms": round(recherche.maximum * 1000, 1),
                **(decrire(recherche.endroit, racine) if recherche.endroit else {}),
            }
            for texte, recherche in gardees
        ],
    }
