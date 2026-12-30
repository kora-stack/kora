"""Temps que chaque demande passe à attendre la base, et ce qu'elle lui demande.

« Les consultations sont lentes » a deux causes très différentes : une recherche à qui il manque un
index, ou qui se répète, et un calcul de l'application. Ce module additionne la durée des
recherches d'une demande ou d'un travail de fond, et compte combien de fois chacune revient, et
depuis quelle ligne du projet. La surveillance en direct en montre la somme ; la console de
diagnostic, le détail d'une page lente (app/lenteurs.py).

Le texte d'une recherche reste ici tel quel, le temps de la demande. Il peut citer une saisie : qui
l'écrit quelque part passe d'abord par « sans_valeurs ». Les valeurs liées ne sont jamais gardées.
"""

import contextlib
import re
import time
from collections.abc import Generator, MutableMapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, ExceptionContext, event

from app.diagnostic import Endroit, appelant
from app.reglages import RACINE

TEXTES = 200
"""Recherches différentes gardées par demande, telles quelles. Ensuite, celles qui ne diffèrent que
par une valeur sont réunies, jusqu'à autant de sortes."""

_VALEUR = re.compile(r"'[^']*'|(?<![\w$])\d[\w.]*")
_BOUT = 1_500

_CLE = "kora.mesure"


def apercu(sql: str) -> str:
    """Reconnaît vite deux recherches qui ne diffèrent que par leurs valeurs.

    Args:
        sql: Le texte d'une recherche.

    Returns:
        Le même sans ses textes et ses nombres les plus courants. Il peut encore citer quelqu'un :
        il sert à comparer, et ne s'écrit nulle part. Voir « sans_valeurs » pour cela.
    """
    if len(sql) > 2 * _BOUT:
        # Le début dit les colonnes, et la fin les conditions. Ce qui les sépare coûterait cher.
        sql = sql[:_BOUT] + sql[-_BOUT:]
    return _VALEUR.sub("?", sql)


@dataclass(slots=True)
class Recherche:
    """Une recherche, et ce qu'elle a coûté à une demande.

    Attributes:
        fois: Nombre de fois.
        secondes: Leur durée, ensemble.
        maximum: Durée de la plus longue.
        endroit: Ligne du projet qui l'a lancée la première fois, si elle se trouve.
    """

    fois: int = 0
    secondes: float = 0.0
    maximum: float = 0.0
    endroit: Endroit | None = None


@dataclass(slots=True)
class Mesure:
    """Ce qu'une demande a demandé à la base jusqu'ici.

    Attributes:
        secondes: Temps passé à l'attendre, connexion et validation comprises.
        faites: Nombre de recherches, même celles dont le texte n'est pas gardé.
        recherches: Les recherches, par texte.
        arretee: Vrai quand plus rien ne se compte.
    """

    secondes: float = 0.0
    faites: int = 0
    recherches: dict[str, Recherche] = field(default_factory=dict[str, Recherche])
    arretee: bool = False
    _semblables: dict[str, str] = field(default_factory=dict[str, str])

    def arreter(self) -> None:
        """Cesse de compter : la réponse est partie, et ce qui suit ne fait attendre personne."""
        self.arretee = True

    def ajouter(self, sql: str, secondes: float) -> None:
        """Compte une recherche qui vient de finir.

        Args:
            sql: Son texte, tel que PostgreSQL l'a reçu.
            secondes: Sa durée.
        """
        if self.arretee:
            return
        self.secondes += secondes
        self.faites += 1
        recherche = self.recherches.get(sql)
        if recherche is None and len(self.recherches) >= TEXTES:
            # Une valeur écrite dans le texte le change à chaque fois : c'est la même recherche.
            vue = apercu(sql)
            if vue not in self._semblables and len(self._semblables) >= TEXTES:
                return
            sql = self._semblables.setdefault(vue, sql)
            recherche = self.recherches.get(sql)
        if recherche is None:
            # Une seule fois par texte : remonter les appels coûte plus que compter.
            recherche = self.recherches[sql] = Recherche(endroit=appelant(RACINE))
        recherche.fois += 1
        recherche.secondes += secondes
        recherche.maximum = max(recherche.maximum, secondes)


_MESURE: ContextVar[Mesure | None] = ContextVar("mesure_de_la_base", default=None)
"""Mesure de la demande en cours. Une fonction qu'elle lance à côté reçoit la même, et y ajoute
les siennes. None hors d'une demande."""


def compter() -> Mesure:
    """Commence à compter pour la demande ou le travail en cours.

    Returns:
        Sa mesure, tenue à jour.
    """
    mesure = Mesure()
    _MESURE.set(mesure)
    return mesure


def suivre(scope: MutableMapping[str, Any]) -> Mesure:
    """Donne la mesure d'une demande, et la commence si personne ne l'a fait.

    La surveillance en direct et le carnet comptent la même demande : le premier des deux qui la
    voit passer commence.

    Args:
        scope: Description de la demande, au sens de la norme ASGI. La mesure y est rangée.

    Returns:
        La mesure.
    """
    mesure: Mesure | None = scope.get(_CLE)
    if mesure is None:
        mesure = scope[_CLE] = compter()
    return mesure


@contextlib.contextmanager
def attendre() -> Generator[None]:
    """Compte tout un bloc comme une attente de la base.

    Pour ce qui n'est pas une requête : obtenir une connexion quand toutes servent, ou valider un
    travail. Les requêtes du bloc, déjà mesurées, ne comptent pas deux fois.

    Yields:
        Rien ; le bloc parle à la base.
    """
    mesure = _MESURE.get()
    if mesure is None:
        yield
        return
    avant, depart = mesure.secondes, time.perf_counter()
    try:
        yield
    finally:
        if not mesure.arretee:
            mesure.secondes = max(mesure.secondes, avant + time.perf_counter() - depart)


def chronometrer(moteur: Engine) -> None:
    """Mesure chaque requête envoyée par un moteur, même refusée ou arrêtée en route.

    Obtenir une connexion et valider un travail se mesurent avec « attendre ».

    Args:
        moteur: Moteur de SQLAlchemy.
    """

    def partir(*recus: Any) -> None:  # noqa: ANN401
        """Note l'heure de départ d'une requête.

        Args:
            *recus: Ce que donne SQLAlchemy : la connexion, le curseur, le texte, les valeurs, puis
                le contexte de la requête, qui garde l'heure.
        """
        recus[4].kora_depart = time.perf_counter()

    def ajouter(contexte: Any, sql: str | None) -> None:  # noqa: ANN401
        """Ajoute une requête à la demande en cours, une seule fois.

        Args:
            contexte: Contexte de la requête, ou None si l'erreur est venue avant elle.
            sql: Son texte.
        """
        mesure = _MESURE.get()
        depart = getattr(contexte, "kora_depart", None)
        if mesure is not None and depart is not None:
            contexte.kora_depart = None
            mesure.ajouter(sql or "", time.perf_counter() - depart)

    def arriver(*recus: Any) -> None:  # noqa: ANN401
        """Compte une requête réussie.

        Args:
            *recus: Comme pour « partir ».
        """
        ajouter(recus[4], recus[2])

    def rater(erreur: ExceptionContext) -> None:
        """Compte une requête refusée par la base, trop longue, ou abandonnée.

        Args:
            erreur: Ce que SQLAlchemy sait de l'échec.
        """
        ajouter(erreur.execution_context, erreur.statement)

    event.listen(moteur, "before_cursor_execute", partir)
    event.listen(moteur, "after_cursor_execute", arriver)
    event.listen(moteur, "handle_error", rater)
