"""Fichiers d'une personne effacée que le stockage n'a pas encore supprimés.

L'effacement les retire de la base, puis essaie de les supprimer. Un stockage arrêté ou lent en
laisse. Le ménage ordinaire (app/fichiers/menage.py) attend qu'un autre fichier arrive : ici, on
n'attend personne, car la page a promis de les supprimer.
"""

import asyncio
import contextlib
import logging
import time
from uuid import UUID

import sqlalchemy as sa

from app.base.connexion import Base, BaseIndisponibleError, ClientFermeError
from app.fichiers import menage
from app.fichiers.rangement import Rangement

RYTHME = 3600
"""Secondes entre deux passages."""

RELANCE = 60
"""La même chose quand la base n'a pas répondu, ou qu'un client était fermé."""

DUREE = 20
"""Secondes données à un passage chez un client, après un fichier au moins."""

_PERSONNE = UUID(int=0)
_CLIENTS = sa.text("select distinct client from public.kora_effacements()")

journal = logging.getLogger("app")


class Restes:
    """Supprime ces fichiers au démarrage, puis toutes les heures.

    Attributes:
        reveil: À lever pour qu'un passage commence tout de suite, comme après une restauration.
    """

    def __init__(self, base: Base, rangement: Rangement | None) -> None:
        """Prépare le travail, sans le lancer.

        Args:
            base: La base.
            rangement: Où sont les fichiers. None : l'application n'en garde pas.
        """
        self.reveil = asyncio.Event()
        self._base = base
        self._rangement = rangement
        self._tache: asyncio.Task[None] | None = None
        self._delai = RYTHME

    def demarrer(self) -> None:
        """Lance le travail à côté des demandes. Sans effet si l'application ne garde rien."""
        if self._rangement is not None:
            self._tache = asyncio.create_task(self._tourner())

    async def arreter(self) -> None:
        """Arrête le travail. Un fichier à moitié traité reste, avec sa ligne."""
        if self._tache is None:
            return
        self._tache.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._tache

    async def passer(self) -> int:
        """Supprime ce qui reste, chez chaque client où quelqu'un a été effacé.

        Returns:
            Le nombre de fichiers supprimés.
        """
        if self._rangement is None:
            return 0
        async with self._base.session(_PERSONNE) as session:
            clients = [*await session.scalars(_CLIENTS)]
        total = 0
        for client in clients:
            fin = time.monotonic() + DUREE
            try:
                while faits := await menage.nettoyer(
                    self._base, self._rangement, client, fin=fin, avant=menage.SANS_DELAI
                ):
                    total += faits
                    if time.monotonic() >= fin:
                        # Un client qui en a beaucoup ne fait pas attendre les autres.
                        self.reveil.set()
                        break
            except ClientFermeError:
                # Ses données sont en train d'être remises. Les autres n'attendent pas.
                self._delai = RELANCE
        return total

    async def _tourner(self) -> None:
        """Passe, attend, et recommence."""
        while True:
            self.reveil.clear()
            self._delai = RYTHME
            try:
                await self.passer()
            except BaseIndisponibleError:
                # La base le dit déjà elle-même au journal.
                self._delai = RELANCE
            except Exception as erreur:
                # Rien ne doit l'arrêter : les fichiers resteraient, sans que personne ne le sache.
                journal.warning("✗ Fichiers de personnes effacées non supprimés : %r", erreur)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self._delai):
                    await self.reveil.wait()
