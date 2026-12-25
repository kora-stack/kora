"""Application des migrations, avec le compte propriétaire de la base.

« kora dev » et « kora test » s'en chargent ; en production, c'est le wrapper.
L'application elle-même ne migre jamais : elle n'a pas ce compte.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

DOSSIER = Path(__file__).resolve().parents[1] / "migrations"
"""Dossier des migrations, livré avec l'application."""

SOMMET = "head"
"""Version la plus récente, pour « monter »."""

VIDE = "base"
"""Base sans aucune migration, pour « descendre »."""


@dataclass(frozen=True, slots=True)
class Migration:
    """Une étape de la base, d'une version à la suivante.

    Attributes:
        version: Son numéro, par exemple « 0001 ».
        titre: Première ligne de sa description.
    """

    version: str
    titre: str


def _reglages(connexion: Connection | None = None) -> Config:
    """Prépare les réglages d'Alembic, sans fichier de configuration.

    Args:
        connexion: Connexion à donner à app/migrations/env.py. Inutile pour lire
            la liste des migrations.

    Returns:
        Les réglages, à donner à une commande d'Alembic.
    """
    reglages = Config(attributes={"connexion": connexion})
    # « % » annonce une variable dans ces réglages ; il se double dans un chemin.
    reglages.set_main_option("script_location", str(DOSSIER).replace("%", "%%"))
    # L'application livrée ne contient que la forme compilée des migrations. Là où le
    # code est présent, elle est ignorée : Python la garde après la suppression d'un
    # fichier, et une migration retirée s'appliquerait encore.
    if not any((DOSSIER / "versions").glob("*.py")):
        reglages.set_main_option("sourceless", "true")
    return reglages


def liste() -> list[Migration]:
    """Donne toutes les migrations du code, de la plus ancienne à la plus récente.

    Returns:
        Les migrations. La dernière est la version que le code attend.
    """
    script = ScriptDirectory.from_config(_reglages())
    return [Migration(m.revision, m.doc) for m in reversed(list(script.walk_revisions()))]


async def version(moteur: AsyncEngine) -> str | None:
    """Lit la version de la base avec le compte propriétaire.

    Args:
        moteur: Moteur rendu par « ouvrir ».

    Returns:
        Le numéro de la dernière migration appliquée, ou None si la base est vide.
    """
    async with moteur.connect() as connexion:
        presente = await connexion.scalar(sa.text("select to_regclass('kora.alembic_version')"))
        if presente is None:
            return None
        return await connexion.scalar(sa.text("select version_num from kora.alembic_version"))


async def en_attente(moteur: AsyncEngine) -> list[Migration]:
    """Donne les migrations que la base n'a pas encore reçues.

    Args:
        moteur: Moteur rendu par « ouvrir ».

    Returns:
        Les migrations, dans l'ordre où elles s'appliqueront.

    Raises:
        VersionInconnueError: La base est plus récente que le code.
    """
    toutes, actuelle = liste(), await version(moteur)
    if actuelle is None:
        return toutes
    numeros = [migration.version for migration in toutes]
    if actuelle not in numeros:
        raise VersionInconnueError(
            f"La base est à la version {actuelle}, que ce code ne connaît pas : elle a été mise "
            "à jour par une version plus récente de l'application."
        )
    return toutes[numeros.index(actuelle) + 1 :]


class VersionInconnueError(Exception):
    """La base a reçu une migration que ce code ne contient pas."""


async def monter(moteur: AsyncEngine, cible: str = SOMMET) -> None:
    """Applique les migrations jusqu'à une version.

    Toutes passent dans une seule transaction : si l'une échoue, la base reste
    exactement comme avant.

    Args:
        moteur: Moteur rendu par « ouvrir ».
        cible: Version à atteindre. Par défaut, la plus récente.

    Raises:
        IsolationIncompleteError: Une migration laisse une table mal séparée.
    """
    async with moteur.begin() as connexion:
        await connexion.run_sync(lambda c: command.upgrade(_reglages(c), cible))


async def descendre(moteur: AsyncEngine, cible: str) -> None:
    """Défait des migrations jusqu'à une version, qui reste appliquée.

    Les données que ces migrations ont ajoutées sont perdues.

    Args:
        moteur: Moteur rendu par « ouvrir ».
        cible: Version à retrouver, ou VIDE pour tout défaire.

    Raises:
        IsolationIncompleteError: Un retour laisse une table mal séparée.
    """
    async with moteur.begin() as connexion:
        await connexion.run_sync(lambda c: command.downgrade(_reglages(c), cible))


async def connecter(adresse: str, delai: int, **reglages: str) -> DBAPIConnection:
    """Ouvre une connexion ; SQLAlchemy l'appelle quand il lui en faut une.

    Args:
        adresse: Adresse PostgreSQL. Elle va telle quelle à asyncpg, qui comprend
            les mêmes réglages que les autres outils, comme sslmode.
        delai: Secondes laissées à PostgreSQL pour répondre.
        **reglages: Réglages de PostgreSQL pour cette connexion, comme « statement_timeout ».

    Returns:
        La connexion. Asyncpg ne publie pas ses types : c'est ici qu'on les donne.
    """
    ouverte = await asyncpg.connect(  # pyright: ignore
        adresse, timeout=delai, server_settings=reglages
    )
    return cast("DBAPIConnection", ouverte)


def ouvrir(adresse: str) -> AsyncEngine:
    """Ouvre la base avec le compte propriétaire.

    Args:
        adresse: Adresse PostgreSQL, « postgresql://compte:secret@machine/base ».

    Returns:
        Un moteur qui ne garde aucune connexion ouverte entre deux usages.
    """
    return create_async_engine(
        "postgresql+asyncpg://",
        async_creator=lambda: connecter(adresse, 10),
        poolclass=NullPool,
        # Voir « Base » : les valeurs d'une requête ne vont pas dans un message.
        hide_parameters=True,
    )
