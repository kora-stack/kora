"""Tenue à jour des copies de secours, tant que la base répond.

Une demande qui écrit réveille la tenue, qui relit alors le client. Chaque minute,
tous les clients sont relus : une commande lancée sur le serveur, comme
« kora-wrapper compte depanner », change la base sans passer par l'application.
"""

import asyncio
import contextlib
import logging
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from app import horloge
from app.base.connexion import Base, BaseIndisponibleError, ClientFermeError
from app.comptes import sessions
from app.droits.politique import Politiques
from app.secours.copie import Copie, CopieRefuseeError
from app.secours.fichiers import Fichiers
from app.secours.mode import Secours

journal = logging.getLogger("app")

TOUR = 60
"""Secondes entre deux lectures de tous les clients."""
TACHE = "copie de secours"
"""Nom de la tâche de fond : un test qui compte les requêtes d'une page met de côté les siennes."""
_REPOS = 1
"""Secondes entre deux réveils : une rafale de demandes ne fait qu'une lecture."""
_FRAICHEUR = timedelta(hours=1)
"""Âge auquel une copie est réécrite, même si rien n'a changé."""


class Tenue:
    """Écrit les copies de secours de tous les clients.

    Une seule tâche écrit, un client après l'autre : une lecture ancienne ne peut pas
    remplacer une plus récente.
    """

    def __init__(
        self,
        base: Base,
        politiques: Politiques,
        fichiers: Fichiers | None,
        secours: Secours | None = None,
    ) -> None:
        """Prépare la tenue, sans encore la lancer.

        Args:
            base: Base de l'application.
            politiques: Droits des clients.
            fichiers: Où ranger les copies. None : il n'y en aura pas.
            secours: Service pendant une panne, prévenu chaque minute tant qu'elle dure.
        """
        self._secours = secours
        self._base = base
        self._politiques = politiques
        self._fichiers = fichiers
        self._noms: dict[UUID, str] = {}
        self._ecrites: dict[UUID, Copie] = {}
        self._a_relire: set[UUID] = set()
        self._reveil = asyncio.Event()
        self._tache: asyncio.Task[None] | None = None
        self._refusee = ""

    async def demarrer(self) -> None:
        """Lance la tenue. À appeler une fois la base ouverte."""
        if self._fichiers is None:
            journal.warning(
                "✗ Copie de secours : KORA_DONNEES n'est pas réglé ; sans la base, "
                "personne ne restera connecté"
            )
            return
        for client in self._fichiers.clients():
            # Une copie illisible reste sur le disque, avec sa raison. La première
            # visite de ce client la remplacera.
            with contextlib.suppress(CopieRefuseeError):
                self._noms.setdefault(client, self._fichiers.lire(client).nom)
        self._tache = asyncio.create_task(self._tourner(), name=TACHE)

    async def arreter(self) -> None:
        """Arrête la tenue, après avoir écrit ce qui attendait."""
        if self._tache is None:
            return
        self._tache.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._tache
        await self._relire(self._a_relire)

    def tout_reprendre(self) -> None:
        """Demande une nouvelle copie de tous les clients. À appeler après une panne."""
        self._ecrites.clear()
        for client in self._noms:
            self.noter(client)

    def suivre(self, client: UUID, nom: str) -> None:
        """Ajoute un client à ceux qui sont relus chaque minute.

        Sa première visite demande une copie sans attendre : juste après une mise à jour,
        des personnes sont déjà connectées et rien n'est encore écrit.

        Args:
            client: Identifiant du client.
            nom: Son nom court, lu dans la demande.
        """
        if self._fichiers is None:
            return
        if client not in self._noms:
            self.noter(client)
        self._noms[client] = nom

    def noter(self, client: UUID) -> None:
        """Demande une nouvelle copie d'un client déjà suivi, sans l'attendre.

        Args:
            client: Identifiant du client.
        """
        if self._fichiers is not None:
            self._a_relire.add(client)
            self._reveil.set()

    async def tour(self) -> None:
        """Relit tous les clients suivis, ou surveille la panne s'il y en a une."""
        if not self._base.prete and self._secours is not None:
            self._secours.surveiller()
            return
        await self._relire(self._noms)

    async def _tourner(self) -> None:
        """Relit les clients signalés dès le réveil, et tous à chaque minute."""
        heure = asyncio.get_running_loop().time
        prochain = heure()
        while True:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout_at(prochain):
                    await self._reveil.wait()
            self._reveil.clear()
            if heure() >= prochain:
                await self.tour()
                prochain = heure() + TOUR
            else:
                await self._relire(self._a_relire)
            await asyncio.sleep(_REPOS)

    async def _relire(self, clients: set[UUID] | dict[UUID, str]) -> None:
        """Relit des clients et met leur copie à jour. Une erreur va au journal.

        Args:
            clients: Les clients. Pendant une panne, ils attendent le tour suivant.

        Raises:
            CancelledError: L'application s'arrête.
        """
        if self._fichiers is None:
            return
        echec = ""
        for client in list(clients):
            self._a_relire.discard(client)
            try:
                await self._recopier(self._fichiers, client)
            except ClientFermeError:
                # Ses données sont en train d'être remises. Les autres clients n'attendent pas.
                self._a_relire.add(client)
            except BaseIndisponibleError:
                self._a_relire.add(client)
                return
            except asyncio.CancelledError:
                # L'application s'arrête : « arreter » le relira.
                self._a_relire.add(client)
                raise
            except Exception as erreur:
                echec = f"écriture impossible : {erreur!r}"
        # Une fois pour tous : un seul client en échec ne remplit pas le journal.
        self._refuser(echec)

    async def _recopier(self, fichiers: Fichiers, client: UUID) -> None:
        """Met à jour la copie d'un client, seulement si elle a changé ou vieilli.

        Args:
            fichiers: Où ranger la copie.
            client: Identifiant du client.

        Raises:
            BaseIndisponibleError: La base manque.
            OSError: Le disque refuse l'écriture. L'ancienne copie reste, sauf si elle
                ouvre un accès retiré depuis : elle est alors effacée.
        """
        nom = self._noms.get(client, "")
        lue = await self._lire(client, nom)
        if lue is None or not lue.sessions:
            await asyncio.to_thread(fichiers.effacer, client)
            self._ecrites.pop(client, None)
            if lue is None:
                self._noms.pop(client, None)
            return
        ecrite = self._ecrites.get(client)
        if (
            ecrite is not None
            and timedelta() <= lue.ecrite_le - ecrite.ecrite_le < _FRAICHEUR
            and replace(lue, ecrite_le=ecrite.ecrite_le) == ecrite
        ):
            return
        try:
            await asyncio.to_thread(fichiers.ecrire, lue)
        except OSError:
            self._ecrites.pop(client, None)
            # Une copie refusée n'ouvre rien.
            with contextlib.suppress(CopieRefuseeError):
                ancienne = await asyncio.to_thread(fichiers.lire, client)
                if not lue.garde_les_acces_de(ancienne):
                    # Effacer marche en général sur un disque plein.
                    await asyncio.to_thread(fichiers.effacer, client)
            raise
        self._ecrites[client] = lue

    async def _lire(self, client: UUID, nom: str) -> Copie | None:
        """Lit dans la base ce que la copie d'un client doit contenir.

        Args:
            client: Identifiant du client.
            nom: Son nom court.

        Returns:
            La copie à écrire, ou None si ce nom ne mène plus à ce client : il a été
            suspendu ou renommé.
        """
        # Avant la lecture : la copie ne se dit jamais plus récente qu'elle ne l'est.
        maintenant = horloge.maintenant()
        if await self._base.trouver_client(nom) != client:
            return None
        async with self._base.session(client) as session:
            connectees = await sessions.copier(session)
            droits = await self._politiques.lire(session, client)
        return Copie(client, nom, maintenant, droits.version, droits.crees, connectees)

    def _refuser(self, raison: str) -> None:
        """Dit au journal que les copies ne s'écrivent plus, puis qu'elles s'écrivent.

        Args:
            raison: Ce qui ne va pas, ou un texte vide si l'écriture a réussi.
        """
        if raison == self._refusee:
            return
        self._refusee = raison
        if raison:
            journal.error("✗ Copie de secours : %s", raison)
        else:
            journal.info("✓ Copie de secours de nouveau à jour")
