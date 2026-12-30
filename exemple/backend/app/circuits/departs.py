"""Circuits de départ : posés une fois chez chaque client, qui les règle ensuite comme il veut.

Le développeur les écrit dans circuits.yaml, et « kora gen » les traduit dans app/departs.py. Les
ouvriers appellent « poser_les_circuits » en arrivant chez un client, juste après les rôles.

Aucune table ne retient ce qui a été posé : une version d'un circuit ne s'efface jamais. Un circuit
qui n'en a pas n'a donc été réglé ni par le client, ni par l'application.
"""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.connexion import REGLAGE
from app.circuits import demandes
from app.circuits.circuit import Circuits
from app.circuits.modeles import VersionDuCircuit
from app.circuits.regles import Etape, Regles, lire
from app.comptes.departs import RolePose
from app.droits.modeles import ROLES, Role
from app.erreurs import ModifieEntreTempsError
from app.saisie import SaisieRefuseeError

journal = logging.getLogger("app")


async def poser_les_circuits(
    session: AsyncSession,
    circuits: Circuits,
    departs: Mapping[str, Regles],
    deja_dits: set[tuple[UUID, str]] | None = None,
) -> list[str]:
    """Règle chez un client les circuits de départ que personne n'a encore réglés chez lui.

    Un rôle que le client a supprimé n'est pas remplacé : une étape sans personne bloquerait tout.
    Le circuit reste alors à régler, page « Circuits », ou se règle quand un rôle de ce nom revient.

    Args:
        session: Session de la base, ouverte sur le client, sans personne. Ses rôles de départ y
            sont déjà.
        circuits: Les circuits que les modules déclarent.
        departs: Les règles de chacun, par table. Les rôles y sont par leur nom.
        deja_dits: Ce qui est déjà au journal, à garder d'un appel à l'autre. Les ouvriers
            reviennent chaque heure : la même ligne s'y répéterait sans fin. None pour tout dire.

    Returns:
        Les tables des circuits réglés.
    """
    client = cast("UUID", session.info[REGLAGE])
    dits = set[tuple[UUID, str]]() if deja_dits is None else deja_dits

    def dire(niveau: int, texte: str) -> None:
        """Écrit une ligne au journal, si ce client ne l'a pas encore eue.

        Args:
            niveau: Celui du journal, comme logging.INFO.
            texte: La phrase, sans le client.
        """
        if (client, texte) not in dits:
            dits.add((client, texte))
            journal.log(niveau, "%s (client %s)", texte, client)

    poses: list[str] = []
    for table in await _jamais_regles(session, departs):
        circuit = circuits.get(table)
        if circuit is None:
            # Un test livré avec le projet le refuse déjà.
            dire(logging.WARNING, f"✗ Circuit de départ « {table} » : ce module n'en a pas")
            continue
        cles = await _chercher_les_roles(session, _cites(departs[table]))
        if absents := [nom for nom in _cites(departs[table]) if nom not in cles]:
            manquants = ", ".join(f"« {nom} »" for nom in absents)
            dire(
                logging.INFO,
                f"Circuit de départ « {circuit.titre} » laissé à régler : "
                f"ce client n'a pas de rôle {manquants}",
            )
            continue
        try:
            await demandes.regler(session, circuit, _avec_les_cles(departs[table], cles), depuis=0)
        except ModifieEntreTempsError:
            # Une autre copie de l'application, ou l'administrateur, vient de le régler.
            continue
        except SaisieRefuseeError as refus:
            raisons = ", ".join(f"{place} : {raison}" for place, raison in refus.refus.items())
            dire(logging.WARNING, f"✗ Circuit de départ « {circuit.titre} » : {raisons}")
            continue
        poses.append(table)
    return poses


async def signaler_les_ecarts(session: AsyncSession, departs: Mapping[str, Regles]) -> None:
    """Écrit au journal les circuits dont les règles ne sont plus celles de circuits.yaml.

    Pour « kora dev » seulement, comme pour les rôles (app/comptes/departs.py).

    Args:
        session: Session de la base, ouverte sur le client.
        departs: Les règles de chaque circuit, par table. Les rôles y sont par leur nom.
    """
    ecarts: list[str] = []
    for table, regles in departs.items():
        version = await demandes.en_vigueur(session, table)
        cles = await _chercher_les_roles(session, _cites(regles))
        complet = len(cles) == len(_cites(regles))
        if version is None or not complet or lire(version.regles) != _avec_les_cles(regles, cles):
            ecarts.append(f"« {table} »")
    if ecarts:
        journal.warning(
            "⚠ Ici, un circuit ne suit pas circuits.yaml : %s. Réglez-le aussi dans la page "
            "« Circuits », ou repartez d'une base neuve (docs/exploitation.md).",
            ", ".join(ecarts),
        )


async def _jamais_regles(session: AsyncSession, tables: Iterable[str]) -> list[str]:
    """Dit quels circuits n'ont aucune version chez un client.

    Args:
        session: Session de la base, ouverte sur le client.
        tables: Les tables des modules.

    Returns:
        Celles qui n'en ont pas, dans le même ordre.
    """
    voulues = list(tables)
    if not voulues:
        return []
    regles = set(
        await session.scalars(
            sa.select(VersionDuCircuit.module).where(VersionDuCircuit.module.in_(voulues))
        )
    )
    return [table for table in voulues if table not in regles]


def _etapes(regles: Regles) -> list[Etape]:
    """Réunit les étapes d'un circuit.

    Args:
        regles: Ses règles.

    Returns:
        Toutes ses étapes.
    """
    return [etape for tranche in regles for etape in tranche.etapes]


def _cites(regles: Regles) -> list[str]:
    """Donne le nom des rôles qu'un circuit de départ cite.

    Args:
        regles: Ses règles.

    Returns:
        Chaque nom une fois, dans l'ordre des étapes.
    """
    return [*dict.fromkeys(nom for etape in _etapes(regles) for nom in etape.roles)]


async def _chercher_les_roles(session: AsyncSession, noms: Iterable[str]) -> dict[str, str]:
    """Trouve chez un client les rôles que le développeur a nommés.

    Args:
        session: Session de la base, ouverte sur le client.
        noms: Les noms écrits dans roles.yaml, et ceux des rôles fournis.

    Returns:
        La clé de chacun, par nom. Un rôle posé puis renommé par le client garde la sienne ; un
        rôle supprimé n'y est pas.
    """
    fournis = {nom: cle for cle, nom in ROLES.items()}
    cles: dict[str, str] = {}
    for nom in noms:
        if nom in fournis:
            cles[nom] = fournis[nom]
            continue
        # PostgreSQL compare, comme pour poser les rôles.
        pose = await session.scalar(
            sa.select(RolePose.role_id).where(sa.func.lower(RolePose.nom) == sa.func.lower(nom))
        )
        # Supprimé, puis créé de nouveau par le client sous le même nom : c'est encore le sien.
        role = pose or await session.scalar(
            sa.select(Role.id).where(sa.func.lower(Role.nom) == sa.func.lower(nom))
        )
        if role is not None:
            cles[nom] = str(role)
    return cles


def _avec_les_cles(regles: Regles, cles: Mapping[str, str]) -> Regles:
    """Remplace le nom de chaque rôle par sa clé chez un client.

    Args:
        regles: Les règles du développeur.
        cles: La clé de chaque rôle, par nom.

    Returns:
        Les mêmes règles, telles que la base les garde.
    """
    return tuple(
        replace(
            tranche,
            etapes=tuple(
                replace(etape, roles=tuple(cles[nom] for nom in etape.roles if nom in cles))
                for etape in tranche.etapes
            ),
        )
        for tranche in regles
    )
