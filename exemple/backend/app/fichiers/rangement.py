"""Rangement des fichiers. Le code d'un module ne sait pas lequel est en place."""

import asyncio
import contextlib
import logging
import os
import shutil
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from starlette.responses import FileResponse, Response

from app.secours.fichiers import insister

journal = logging.getLogger("app")

_PLACE_GARDEE = 1_000_000_000
"""Octets laissés libres sur le disque, ou un vingtième s'il est petit. La même marge que les
sauvegardes de Kora : PostgreSQL s'arrête sur un disque plein, et une photo ne doit pas en être la
cause."""

_ABANDON = 86_400
"""Secondes après lesquelles un envoi jamais fini est effacé."""


class PlusDePlaceError(Exception):
    """Le disque est presque plein."""


class RangementIndisponibleError(OSError):
    """Le rangement ne répond pas, ou refuse. Le message dit pourquoi, pour l'administrateur.

    Attributes:
        incertain: Vrai si le fichier est parti, sans qu'on sache s'il a été gardé.
    """

    def __init__(self, cause: str, *, incertain: bool = False) -> None:
        """Prépare l'erreur.

        Args:
            cause: Ce qui se passe, comme « ne répond pas ».
            incertain: Vrai si le fichier a pu être gardé malgré tout.
        """
        super().__init__(cause)
        self.incertain = incertain


class RangementRefuseError(RangementIndisponibleError):
    """Le rangement répond, mais refuse. Un autre fichier passerait peut-être."""


class Attente:
    """Dossier où un envoi s'écrit au fil de l'eau, avant d'être contrôlé puis rangé.

    Attributes:
        dossier: Son emplacement, sur un disque du serveur.
    """

    def __init__(self, dossier: Path) -> None:
        """Prépare l'attente, sans rien créer.

        Args:
            dossier: Emplacement du dossier.
        """
        self.dossier = dossier

    def ouvrir(self, taille: int) -> Path:
        """Donne un nom de fichier neuf, s'il reste de la place.

        Args:
            taille: Octets attendus.

        Returns:
            L'emplacement d'un fichier qui n'existe pas encore.

        Raises:
            PlusDePlaceError: Le disque est presque plein.
            OSError: Le dossier ne se crée pas.
        """
        self.dossier.mkdir(mode=0o700, parents=True, exist_ok=True)
        disque = shutil.disk_usage(self.dossier)
        if disque.free < min(_PLACE_GARDEE, disque.total // 20) + taille:
            raise PlusDePlaceError
        return self.dossier / uuid4().hex

    @staticmethod
    def oublier(fichier: Path) -> None:
        """Efface un envoi refusé. Sans effet s'il est déjà rangé.

        Un échec se tait : la personne doit lire la raison du refus. Le démarrage suivant l'efface.

        Args:
            fichier: L'emplacement rendu par « ouvrir ».
        """
        with contextlib.suppress(OSError):
            insister(lambda: fichier.unlink(missing_ok=True))

    def vider(self) -> None:
        """Efface les envois abandonnés par un arrêt brutal. À appeler au démarrage."""
        if not self.dossier.is_dir():
            return
        for fichier in self.dossier.iterdir():
            # Un récent peut être celui d'une autre copie de l'application, qui finit : il disparaît
            # alors sous nos yeux. Rien de tout cela ne doit empêcher de démarrer.
            try:
                if fichier.stat().st_mtime < time.time() - _ABANDON:
                    fichier.unlink()
            except FileNotFoundError:
                continue
            except OSError as erreur:
                journal.warning("✗ Envoi abandonné non effacé : %s", erreur)


class Rangement(Protocol):
    """Ce que sait faire tout rangement. Un fichier rangé ne change jamais."""

    async def ranger(self, client: UUID, id: UUID, source: Path) -> None:
        """Garde un fichier. « source » n'existe plus ensuite.

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            source: Le fichier reçu et contrôlé.

        Raises:
            RangementIndisponibleError: Il n'est pas gardé, ou nul ne sait s'il l'est.
        """
        ...

    async def rendre(
        self, client: UUID, id: UUID, entetes: Mapping[str, str], plage: str | None = None
    ) -> Response | None:
        """Prépare la réponse qui porte un fichier.

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            entetes: En-têtes de la réponse, dont son type.
            plage: En-tête « Range » de la demande : le navigateur ne veut qu'une partie.

        Returns:
            La réponse, ou None s'il n'est plus là.

        Raises:
            RangementIndisponibleError: Le rangement ne répond pas.
        """
        ...

    async def copier(self, client: UUID, id: UUID, vers: Path) -> bool:
        """Copie un fichier sur le disque du serveur, pour le mettre dans un dossier compressé.

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            vers: Où écrire la copie. Après une erreur, il peut y en avoir une partie.

        Returns:
            Faux s'il n'est plus là.

        Raises:
            RangementIndisponibleError: Le rangement ne répond pas.
        """
        ...

    async def effacer(self, client: UUID, id: UUID) -> None:
        """Efface un fichier. Sans effet s'il n'est plus là.

        Args:
            client: Client à qui il est.
            id: Son identifiant.

        Raises:
            RangementIndisponibleError: Le rangement ne répond pas.
        """
        ...


class Disque:
    """Rangement dans un dossier du serveur : un sous-dossier par client.

    Attributes:
        dossier: Son emplacement. Il est créé au premier fichier.
    """

    def __init__(self, dossier: Path) -> None:
        """Prépare le rangement.

        Args:
            dossier: Emplacement du dossier.
        """
        self.dossier = dossier

    async def ranger(self, client: UUID, id: UUID, source: Path) -> None:
        """Voir « Rangement.ranger ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            source: Le fichier, sur le même disque : il est déplacé, pas recopié.
        """
        await asyncio.to_thread(self._deplacer, source, self.chemin(client, id))

    async def rendre(
        self, client: UUID, id: UUID, entetes: Mapping[str, str], plage: str | None = None
    ) -> Response | None:
        """Voir « Rangement.rendre ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            entetes: En-têtes de la réponse, dont son type.
            plage: Inutile ici : la réponse lit elle-même la demande.

        Returns:
            La réponse, qui sait n'envoyer qu'une partie : un long PDF s'ouvre ainsi à sa première
            page. None s'il n'est plus là.
        """
        chemin = self.chemin(client, id)
        if not await asyncio.to_thread(chemin.is_file):
            return None
        return FileResponse(chemin, headers=entetes)

    async def copier(self, client: UUID, id: UUID, vers: Path) -> bool:
        """Voir « Rangement.copier ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            vers: Où écrire la copie.

        Returns:
            Faux s'il n'est plus là.
        """
        try:
            await asyncio.to_thread(shutil.copyfile, self.chemin(client, id), vers)
        except FileNotFoundError:
            return False
        return True

    async def effacer(self, client: UUID, id: UUID) -> None:
        """Voir « Rangement.effacer ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
        """
        await asyncio.to_thread(self.chemin(client, id).unlink, missing_ok=True)

    def chemin(self, client: UUID, id: UUID) -> Path:
        """Donne l'emplacement d'un fichier.

        Args:
            client: Client à qui il est.
            id: Son identifiant.

        Returns:
            Le chemin. Ses deux derniers caractères font un dossier : un seul, avec cent mille
            fichiers, serait lent à lire.
        """
        return self.dossier / str(client) / id.hex[-2:] / str(id)

    @staticmethod
    def _deplacer(source: Path, vers: Path) -> None:
        """Déplace un fichier d'un seul geste, et s'assure que le disque l'a noté.

        Args:
            source: Le fichier, déjà écrit pour de bon.
            vers: Sa place.
        """
        vers.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        insister(lambda: os.replace(source, vers))
        if os.name == "posix":
            # Sans cela, une coupure de courant peut faire oublier le nouveau nom.
            dossier = os.open(vers.parent, os.O_RDONLY)
            try:
                os.fsync(dossier)
            finally:
                os.close(dossier)
