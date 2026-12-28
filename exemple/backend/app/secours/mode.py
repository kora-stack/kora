"""Service pendant une panne de la base, d'après les copies de secours.

Qui était connecté le reste, avec ses droits, sans rien pouvoir écrire. Ce que la copie
ne dit pas est refusé. Tout s'arrête dès que la base revient.
"""

import contextlib
import logging
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import ClientFermeError, OuvrirSession
from app.comptes import jetons
from app.comptes.modeles import SessionOuverte
from app.comptes.sessions import DUREE_MAXIMALE, INACTIVITE
from app.droits.politique import Politique, Politiques
from app.erreurs import ProblemeError
from app.secours.copie import Copie, CopieRefuseeError, SessionCopiee
from app.secours.fichiers import Fichiers

journal = logging.getLogger("app")

SECOURS = "kora:secours"
"""Champ « type » des refus que la page reconnaît (frontend/src/lib/api.ts)."""
_RAPPEL = timedelta(hours=24)
"""Temps entre deux alertes sur des copies trop vieilles."""


class SecoursError(ProblemeError):
    """La demande a besoin de la base, qui manque : réponse 503.

    La personne, elle, reste connectée : la page le lui dit.
    """

    def __init__(self, *, ecriture: bool) -> None:
        """Prépare le refus.

        Args:
            ecriture: Vrai si la demande voulait enregistrer quelque chose.
        """
        super().__init__(
            503,
            "La base de données est arrêtée : rien ne peut être enregistré, ni exporté."
            if ecriture
            else "La base de données est arrêtée : ces données reviendront avec elle.",
            genre=SECOURS,
        )
        self.headers = {"retry-after": "5"}


class ClientEnSecours:
    """Un client servi depuis sa copie, le temps d'une panne.

    Une route le reçoit à la place de la session de la base
    (« app.base.client.DonneesDuClient »).

    Attributes:
        copie: Sa copie, à jour des déconnexions faites pendant la panne.
        politique: Droits de ses rôles.
        vues: Heure de la dernière demande de chaque session, depuis la panne.
    """

    def __init__(self, copie: Copie, politique: Politique) -> None:
        """Prépare le service d'un client.

        Args:
            copie: Sa copie, contrôlée.
            politique: Droits de ses rôles, composés d'après la copie.
        """
        self.copie = copie
        self.politique = politique
        self.vues: dict[UUID, datetime] = {}
        self._sessions = {copiee.empreinte: copiee for copiee in copie.sessions}

    def session(self, jeton: str, *, active: bool = True) -> SessionCopiee | None:
        """Trouve la session d'un navigateur, et note son activité.

        Args:
            jeton: Jeton reçu du navigateur.
            active: Faux si la page fait cette demande seule, comme pour
                « app.comptes.sessions.retrouver ».

        Returns:
            La session, ou None si la copie ne la connaît pas ou si elle est finie : les
            mêmes durées que « app.comptes.sessions » s'appliquent.
        """
        trouvee = self._sessions.get(jetons.empreinte(jeton).hex())
        if trouvee is None:
            return None
        maintenant = horloge.maintenant()
        vue_le = self.vues.get(trouvee.id, trouvee.vue_le)
        if vue_le <= maintenant - INACTIVITE or trouvee.cree_le <= maintenant - DUREE_MAXIMALE:
            return None
        if active:
            self.vues[trouvee.id] = maintenant
        return trouvee

    def retirer(self, session: UUID) -> None:
        """Oublie une session fermée, et la note pour le retour de la base.

        Args:
            session: Identifiant de la session.
        """
        gardees = tuple(copiee for copiee in self.copie.sessions if copiee.id != session)
        self.copie = replace(self.copie, sessions=gardees, fermees=(*self.copie.fermees, session))
        self._sessions = {copiee.empreinte: copiee for copiee in gardees}
        self.vues.pop(session, None)


class Secours:
    """État de la panne, commun à toute l'application.

    Les copies se lisent sur le disque au début de chaque panne, même si l'application
    vient de les écrire : un seul chemin, donc un seul comportement à prouver.
    """

    def __init__(self, politiques: Politiques, fichiers: Fichiers | None) -> None:
        """Prépare le secours, qui ne sert pas encore.

        Args:
            politiques: Droits des clients.
            fichiers: Où sont les copies. None : il n'y en a pas, tout sera refusé.
        """
        self._politiques = politiques
        self._fichiers = fichiers
        self._clients: dict[UUID, ClientEnSecours] | None = None
        self._debut = horloge.maintenant()
        self._alerte: datetime | None = None
        self._perimees: set[UUID] = set()

    def par_nom(self, nom: str) -> ClientEnSecours | None:
        """Trouve un client par son nom court, quand la base ne peut pas le dire.

        Args:
            nom: Nom lu dans la demande.

        Returns:
            Le client, ou None s'il n'a pas de copie valable.
        """
        memes = [client for client in self._entrer().values() if client.copie.nom == nom]
        # Un client renommé peut avoir laissé son ancien nom à un autre.
        recent = max(memes, key=lambda client: client.copie.ecrite_le, default=None)
        return recent and self._valable(recent)

    def du_client(self, client: UUID) -> ClientEnSecours | None:
        """Trouve un client par son identifiant.

        Args:
            client: Identifiant du client.

        Returns:
            Le client, ou None s'il n'a pas de copie valable.
        """
        trouve = self._entrer().get(client)
        return trouve and self._valable(trouve)

    def surveiller(self) -> None:
        """Entre en secours s'il le faut, et prévient si les copies vieillissent.

        À appeler chaque minute tant que la base manque : la panne se voit ainsi au
        journal même si personne ne visite l'application.
        """
        vieilles = [client.copie for client in self._entrer().values() if client.copie.vieille]
        maintenant = horloge.maintenant()
        if vieilles and (self._alerte is None or maintenant - self._alerte >= _RAPPEL):
            self._alerte = maintenant
            journal.error(
                "✗ Copie de secours : %d ont plus de 24 heures, la plus ancienne est du %s. "
                "Après 7 jours, plus personne n'entre : relancez PostgreSQL",
                len(vieilles),
                _en_clair(min(copie.ecrite_le for copie in vieilles)),
            )

    def fermer(self, client: ClientEnSecours, session: UUID) -> None:
        """Déconnecte un navigateur pendant la panne.

        La session sort de la copie tout de suite, et de la base à son retour.

        Args:
            client: Client de la session.
            session: Identifiant de la session.

        Raises:
            SecoursError: La base vient de revenir : la demande est à refaire.
        """
        if self._fichiers is None or (self._clients or {}).get(client.copie.client) is not client:
            raise SecoursError(ecriture=True)
        client.retirer(session)
        try:
            self._fichiers.ecrire(client.copie)
        except OSError as erreur:
            # Fermée quand même tant que l'application tourne ; un redémarrage avant le
            # retour de la base la rouvrirait.
            journal.error("✗ Copie de secours : déconnexion non écrite (%s)", erreur.strerror)

    async def finir(self, ouvrir: OuvrirSession) -> set[UUID]:
        """Reporte dans la base ce qui s'est passé sans elle, puis quitte le secours.

        La base l'appelle à chaque retour, avant de servir la première demande, et au
        démarrage : l'application a pu être arrêtée pendant la panne.

        Le disque est relu même après une panne vue par l'application : une copie trop
        vieille ne l'a pas servie, mais dit encore quelles sessions sont à fermer.

        Args:
            ouvrir: Ouvre une session de la base chez un client.

        Returns:
            Les clients chez qui rien n'a pu être reporté, car ils sont fermés : rappelez cette
            fonction plus tard. Leur copie garde les déconnexions jusque-là.
        """
        fermes: set[UUID] = set()
        du_disque, inutiles = self._relire_tout()
        reportees: dict[UUID, Copie] = {}
        # Une déconnexion peut arriver pendant le report, et même une nouvelle panne
        # commencer : il reprend jusqu'au calme, avec ce que la mémoire sait de plus.
        while a_reporter := [
            client
            for client in (du_disque | (self._clients or {})).values()
            if (client.copie.fermees or client.vues)
            and reportees.get(client.copie.client) is not client.copie
        ]:
            for client in a_reporter:
                copie = client.copie
                try:
                    async with ouvrir(copie.client) as session:
                        await _reporter(session, client)
                except ClientFermeError:
                    fermes.add(copie.client)
                reportees[copie.client] = copie
        for inutile, raison in inutiles.items():
            # Son client ne reviendra peut-être pas : ses noms ne restent pas pour autant.
            if self._fichiers is not None:
                with contextlib.suppress(OSError):
                    self._fichiers.effacer(inutile)
            journal.warning("✗ Copie de secours du client %s effacée : %s", inutile, raison)
        if self._clients is not None:
            self._clients = None
            duree = horloge.maintenant() - self._debut
            journal.info(
                "✓ Copie de secours : fin de la panne, après %d min",
                max(1, round(duree.total_seconds() / 60)),
            )
        return fermes

    def _entrer(self) -> dict[UUID, ClientEnSecours]:
        """Lit les copies au début de la panne.

        Returns:
            Les clients qui peuvent être servis.
        """
        if self._clients is None:
            self._debut, self._alerte = horloge.maintenant(), None
            self._perimees = set()
            self._clients = self._charger()
            dates = [client.copie.ecrite_le for client in self._clients.values()]
            journal.warning(
                "✗ Copie de secours : la base manque ; %s",
                f"{len(dates)} client(s) servi(s) en lecture seule, la plus ancienne copie est "
                f"du {_en_clair(min(dates))}"
                if dates
                else "aucune copie valable, tout est refusé sauf les pages publiques",
            )
        return self._clients

    def _charger(self) -> dict[UUID, ClientEnSecours]:
        """Lit toutes les copies valables, et dit au journal celles qui sont refusées.

        Returns:
            Les clients, par identifiant.
        """
        clients: dict[UUID, ClientEnSecours] = {}
        if self._fichiers is None:
            return clients
        for client in self._fichiers.clients():
            try:
                copie = self._fichiers.lire(client)
            except CopieRefuseeError as erreur:
                journal.error("✗ Copie de secours du client %s refusée : %s", client, erreur)
                continue
            clients[client] = self._servir(copie)
        return clients

    def _servir(self, copie: Copie) -> ClientEnSecours:
        """Prépare le service d'un client d'après sa copie.

        Args:
            copie: Sa copie.

        Returns:
            Le client.
        """
        droits = self._politiques.composer(copie.client, copie.version, copie.roles)
        return ClientEnSecours(copie, droits)

    def _relire_tout(self) -> tuple[dict[UUID, ClientEnSecours], dict[UUID, str]]:
        """Lit toutes les copies au retour de la base, même trop vieilles.

        Returns:
            Les clients lus, puis ceux dont la copie ne sert plus à rien, avec la raison.
        """
        lus: dict[UUID, ClientEnSecours] = {}
        inutiles: dict[UUID, str] = {}
        if self._fichiers is None:
            return lus, inutiles
        for client in self._fichiers.clients():
            try:
                copie = self._fichiers.lire(client, sans_age=True)
                lus[client] = self._servir(copie)
                copie.exiger_l_age()
            except CopieRefuseeError as erreur:
                # Un fichier que le disque refuse un instant de lire n'est pas inutile.
                if not isinstance(erreur.__cause__, OSError):
                    inutiles[client] = str(erreur)
        return lus, inutiles

    def _valable(self, client: ClientEnSecours) -> ClientEnSecours | None:
        """Refuse une copie devenue trop vieille pendant la panne.

        Args:
            client: Client à servir.

        Returns:
            Le client, ou None.
        """
        try:
            client.copie.exiger_l_age()
        except CopieRefuseeError as erreur:
            if client.copie.client not in self._perimees:
                self._perimees.add(client.copie.client)
                journal.error(
                    "✗ Copie de secours du client %s refusée : %s", client.copie.client, erreur
                )
            return None
        return client


async def _reporter(session: AsyncSession, client: ClientEnSecours) -> None:
    """Écrit dans la base les déconnexions et l'activité d'une panne.

    Args:
        session: Session de la base, chez ce client.
        client: Le client, tel que la panne le laisse.
    """
    if client.copie.fermees:
        await session.execute(
            sa.delete(SessionOuverte).where(SessionOuverte.id.in_(client.copie.fermees))
        )
    # Sans cela, qui a travaillé pendant une panne de 9 heures serait déconnecté.
    for ouverte, vue_le in list(client.vues.items()):
        await session.execute(
            sa.update(SessionOuverte)
            .where(SessionOuverte.id == ouverte, SessionOuverte.vue_le < vue_le)
            .values(vue_le=vue_le)
            .execution_options(synchronize_session=False)
        )


def _en_clair(date: datetime) -> str:
    """Écrit une date pour le journal.

    Args:
        date: La date.

    Returns:
        Par exemple « 23/12/2026 à 14:05 », à l'heure du serveur.
    """
    return date.astimezone().strftime("%d/%m/%Y à %H:%M")
