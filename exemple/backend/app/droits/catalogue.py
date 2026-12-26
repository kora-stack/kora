"""Catalogue des droits : ce que chaque module permet de faire.

Un droit se déclare dans le code, à côté des routes qui le demandent. L'écran des rôles
montre sa phrase ; une route le demande par son nom.

Example:
    Les droits d'un module de factures. L'application les déclare elle-même quand elle
    branche le module (app/module.py)::

        DROITS = (
            Droit("factures.lire", "Voir les factures", lecture=True, membre=True),
            Droit("factures.annuler", "Annuler une facture"),
        )
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import cast, override

from fastapi import FastAPI

RESERVE = "kora."
"""Début des droits que Kora emploie lui-même : « kora.connecte » et « kora.publique »."""

_NOM = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*")

_CHAMP = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")


class DroitMalDeclareError(Exception):
    """Un module déclare mal un droit. Le message dit lequel et pourquoi."""


@dataclass(frozen=True, slots=True)
class Droit:
    """Une chose qu'un rôle permet, ou non.

    L'administrateur a tous les droits. Les rôles créés par un client ne reçoivent
    jamais un nouveau droit tout seuls.

    Attributes:
        nom: Nom de la forme « module.action », comme « factures.lire ». Il est gardé
            dans la base de chaque client : le changer retire le droit à leurs rôles.
        phrase: Ce que le droit permet, pour l'écran des rôles : « Voir les factures ».
        lecture: Vrai si le rôle « Lecteur » l'a.
        membre: Vrai si le rôle « Membre » l'a.
        sensible: Vrai si l'avoir exige la double authentification.
        portee: Vrai si un rôle peut le limiter aux éléments de la personne ou de son équipe. La
            migration du module appelle alors « app.base.tables.limiter ».
        champ: Pour le droit d'un champ réservé, sa table et sa colonne : « factures.marge ». Sans
            ce droit, la personne ne voit pas la valeur et ne la change pas. La migration du module
            appelle « app.base.tables.reserver », et le contrat porte « x-droit » sur le champ.
    """

    nom: str
    phrase: str
    lecture: bool = False
    membre: bool = False
    sensible: bool = False
    portee: bool = False
    champ: str = ""


class Catalogue(Mapping[str, Droit]):
    """Droits déclarés par tous les modules, dans l'ordre, rangés par nom."""

    def __init__(self) -> None:
        """Crée un catalogue vide."""
        self._droits: dict[str, Droit] = {}
        self._modules: dict[str, list[Droit]] = {}

    @override
    def __getitem__(self, nom: str) -> Droit:
        """Donne un droit.

        Args:
            nom: Son nom.

        Returns:
            Le droit.
        """
        return self._droits[nom]

    @override
    def __iter__(self) -> Iterator[str]:
        """Parcourt les noms.

        Returns:
            Les noms, dans l'ordre des déclarations.
        """
        return iter(self._droits)

    @override
    def __len__(self) -> int:
        """Compte les droits.

        Returns:
            Leur nombre.
        """
        return len(self._droits)

    def modules(self) -> list[tuple[str, tuple[Droit, ...]]]:
        """Range les droits par module, pour l'écran des rôles.

        Returns:
            Le titre de chaque module et ses droits, dans l'ordre des déclarations.
        """
        return [(titre, tuple(droits)) for titre, droits in self._modules.items()]

    def declarer(self, module: str, droits: Iterable[Droit]) -> None:
        """Ajoute les droits d'un module.

        Args:
            module: Titre du module, montré dans l'écran des rôles.
            droits: Ses droits.

        Raises:
            DroitMalDeclareError: L'un d'eux ne convient pas. Aucun n'est alors ajouté.
        """
        nouveaux: dict[str, Droit] = {}
        for droit in droits:
            if raison := self._defaut(droit, nouveaux):
                raise DroitMalDeclareError(f"Droit « {droit.nom} » du module {module} : {raison}")
            nouveaux[droit.nom] = droit
        self._droits |= nouveaux
        self._modules.setdefault(module, []).extend(nouveaux.values())

    def _defaut(self, droit: Droit, nouveaux: Mapping[str, Droit]) -> str:
        """Cherche ce qui ne va pas dans un droit.

        Args:
            droit: Le droit.
            nouveaux: Ceux que le même module vient de déclarer.

        Returns:
            La raison du refus, ou un texte vide.
        """
        if not _NOM.fullmatch(droit.nom):
            return "le nom doit être de la forme « module.action », en minuscules sans accent."
        if droit.nom.startswith(RESERVE):
            return f"le début « {RESERVE} » est réservé."
        if not droit.phrase.strip():
            return "il lui faut une phrase, montrée dans l'écran des rôles."
        if droit.nom in self._droits or droit.nom in nouveaux:
            return "il est déjà déclaré."
        if droit.champ and not _CHAMP.fullmatch(droit.champ):
            return "« champ » doit être de la forme « table.colonne »."
        if droit.champ and droit.portee:
            return "le droit d'un champ vaut pour tous les éléments que la personne voit."
        if droit.sensible and (droit.lecture or droit.membre):
            return "un droit sensible ne se donne ni au lecteur ni au membre d'office."
        return ""


def declarer(api: FastAPI, module: str, droits: Iterable[Droit]) -> None:
    """Ajoute les droits d'un module à l'application. « creer_api » s'en charge.

    Args:
        api: L'API.
        module: Titre du module, montré dans l'écran des rôles.
        droits: Ses droits.

    Raises:
        DroitMalDeclareError: L'un d'eux ne convient pas ; l'application ne démarre pas.
    """
    catalogue_de(api).declarer(module, droits)


def catalogue_de(api: FastAPI) -> Catalogue:
    """Donne le catalogue d'une application.

    Args:
        api: L'API rendue par « creer_api ».

    Returns:
        Son catalogue.
    """
    return cast("Catalogue", api.state.droits)
