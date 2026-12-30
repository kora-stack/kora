"""Temps que chaque demande passe à attendre la base, pour la surveillance en direct.

« Les consultations sont lentes » a deux causes très différentes : une requête à la base qui manque
d'un index, ou un calcul de l'application. Ce module additionne la durée des requêtes d'une demande,
sans garder leur texte ni leurs valeurs.
"""

import contextlib
import time
from collections.abc import Generator
from contextvars import ContextVar
from typing import Any

from sqlalchemy import Engine, ExceptionContext, event

_ATTENTE: ContextVar[list[float] | None] = ContextVar("attente_de_la_base", default=None)
"""Secondes attendues par la demande en cours, dans une liste d'un nombre. Une fonction
qu'elle lance à côté reçoit la même liste, et y ajoute les siennes. None hors d'une demande."""


def compter() -> list[float]:
    """Commence à compter pour la demande en cours.

    Returns:
        Une liste d'un nombre : les secondes attendues jusqu'ici, tenues à jour.
    """
    attente = [0.0]
    _ATTENTE.set(attente)
    return attente


def lire() -> float | None:
    """Dit combien la demande en cours a attendu la base.

    Returns:
        Des secondes, ou None hors d'une demande, ou si personne ne compte.
    """
    attente = _ATTENTE.get()
    return None if attente is None else attente[0]


@contextlib.contextmanager
def attendre() -> Generator[None]:
    """Compte tout un bloc comme une attente de la base.

    Pour ce qui n'est pas une requête : obtenir une connexion quand toutes servent, ou valider un
    travail. Les requêtes du bloc, déjà mesurées, ne comptent pas deux fois.

    Yields:
        Rien ; le bloc parle à la base.
    """
    attente = _ATTENTE.get()
    if attente is None:
        yield
        return
    avant, depart = attente[0], time.perf_counter()
    try:
        yield
    finally:
        attente[0] = max(attente[0], avant + time.perf_counter() - depart)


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

    def ajouter(contexte: Any) -> None:  # noqa: ANN401
        """Ajoute la durée d'une requête à la demande en cours, une seule fois.

        Args:
            contexte: Contexte de la requête, ou None si l'erreur est venue avant elle.
        """
        attente = _ATTENTE.get()
        depart = getattr(contexte, "kora_depart", None)
        if attente is not None and depart is not None:
            attente[0] += time.perf_counter() - depart
            contexte.kora_depart = None

    def arriver(*recus: Any) -> None:  # noqa: ANN401
        """Compte une requête réussie.

        Args:
            *recus: Comme pour « partir ».
        """
        ajouter(recus[4])

    def rater(erreur: ExceptionContext) -> None:
        """Compte une requête refusée par la base, trop longue, ou abandonnée.

        Args:
            erreur: Ce que SQLAlchemy sait de l'échec.
        """
        ajouter(erreur.execution_context)

    event.listen(moteur, "before_cursor_execute", partir)
    event.listen(moteur, "after_cursor_execute", arriver)
    event.listen(moteur, "handle_error", rater)
