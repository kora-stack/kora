"""Connexion à la base, sessions des clients, et ce qui se passe si elle manque.

L'application démarre même sans base : la page s'ouvre, les routes qui ont besoin
de données répondent 503, et tout reprend seul quand la base revient. En revanche,
une base qui ne sépare pas les clients n'est jamais utilisée.
"""

import asyncio
import contextlib
import logging
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Generator,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager
from uuid import UUID

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
import sqlalchemy as sa
from sqlalchemy import Connection, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as AttenteError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, SessionTransaction

from app import horloge
from app.base import duree, isolation, migrer
from app.base.boucles import refus_de_la_boucle
from app.base.evenements import ABONNEMENTS, Abonnement
from app.base.isolation import IsolationIncompleteError
from app.base.periodes import refus_de_la_periode
from app.base.portees import HorsDePorteeError, refus_du_champ
from app.base.recherche import RESERVES
from app.base.suites import refus_de_la_suite
from app.base.tables import COMPTE, HORS_DE_PORTEE, JOUR, LIMITES, REGLAGE
from app.base.unicite import DejaPrisError, refus_de_l_unicite
from app.base.verrous import VerrouilleError, refus_du_verrou
from app.saisie import SaisieRefuseeError

journal = logging.getLogger("app")

ATTENTE = 5
"""Secondes laissées à PostgreSQL pour accepter une connexion."""

PAUSE = 5
"""Secondes entre deux essais quand PostgreSQL ne répond pas.

À part d'« ATTENTE » : un test qui veut un retour rapide raccourcit cette pause seule. S'il
raccourcissait aussi l'attente, une connexion un peu lente passerait pour une panne."""

DUREE = 30
"""Secondes laissées à une requête. Une plus longue est arrêtée : une quinzaine d'entre
elles suffirait à prendre toutes les connexions, et plus personne ne travaillerait."""

ATTENTE_ELEMENT = 10
"""Secondes d'attente d'une ligne ou d'une table que quelqu'un d'autre est en train de
changer."""

# « true » : le réglage ne vaut que pour la transaction. La connexion sert ensuite quelqu'un
# d'autre sans rien en garder.
_REGLER = sa.text("select set_config(:reglage, :valeur, true)")

# Le verrou est partagé : deux sessions ne s'attendent pas. « try » : une session n'attend pas non
# plus la fin d'une remise. Elle le garde jusqu'à la fin de sa transaction, et la remise l'attend :
# ce qu'elle enregistre est ainsi dans la sauvegarde qui précède, ou refusé.
_COMMENCER = sa.text("""
    select set_config(:reglage, :valeur, true),
        pg_try_advisory_xact_lock_shared(:fermeture, :cle),
        set_config(:jour, :aujourd_hui, true)
""")


type OuvrirSession = Callable[[UUID], AbstractAsyncContextManager[AsyncSession]]
"""Ouvre une session chez un client, comme « Base.session »."""


REVEIL = "kora.reveil"
"""Où la session garde de quoi réveiller les ouvriers (app/travaux/ouvriers.py)."""


class BaseIndisponibleError(Exception):
    """La base ne peut pas servir pour l'instant.

    L'API répond alors 503. La raison est dans le journal, pas dans la réponse.
    """


class ClientFermeError(BaseIndisponibleError):
    """Les données de ce client sont en train d'être remises (app/base/remise.py).

    L'API répond aussi 503. Les autres clients, eux, sont servis.
    """

    def __init__(self) -> None:
        """Dit quoi faire, pour une commande."""
        super().__init__("les données de ce client sont en train d'être remises ; réessayez après")


FERMETURE = 7_305_813
"""Premier nombre du verrou qui ferme un client. Il est quelconque, mais aucun autre verrou de Kora
ne s'en sert. « cle_de_fermeture » donne le second."""


def cle_de_fermeture(client: UUID) -> int:
    """Donne le nombre qui désigne un client dans le verrou qui le ferme.

    PostgreSQL le rend seul si la remise s'arrête, même par une coupure de courant : un client ne
    peut pas rester fermé.

    Args:
        client: Identifiant du client.

    Returns:
        Un entier, dans ce que PostgreSQL accepte. Deux clients peuvent avoir le même, une fois sur
        quatre milliards : l'autre serait fermé en même temps, et rien de plus.
    """
    # Le début dit surtout l'heure de sa création.
    return int.from_bytes(client.bytes[-4:], signed=True)


class TravailArreteError(Exception):
    """PostgreSQL a arrêté un travail trop long. La base, elle, va bien.

    L'API répond alors 503, et rien n'est enregistré.

    Attributes:
        occupe: Vrai s'il attendait ce que quelqu'un d'autre était en train de changer ;
            faux si la requête elle-même durait trop.
        requete: La requête arrêtée, sans ses valeurs. Pour le journal.
        numero: Vrai s'il attendait son tour pour recevoir un numéro (app/base/numeros.py).
    """

    def __init__(self, requete: str, *, occupe: bool, numero: bool = False) -> None:
        """Décrit l'arrêt.

        Args:
            requete: La requête arrêtée, sans ses valeurs.
            occupe: Vrai s'il attendait quelqu'un d'autre.
            numero: Vrai s'il attendait son tour pour recevoir un numéro.
        """
        super().__init__("travail arrêté par PostgreSQL")
        self.requete = requete
        self.occupe = occupe
        self.numero = numero


class _InjoignableError(SQLAlchemyError):
    """PostgreSQL n'a pas pu être joint.

    De la famille de SQLAlchemy, pour ne pas la confondre avec une erreur de fichier
    ou de réseau du code d'une route : pour Python, toutes sont des « OSError ».
    """


class _PleineError(_InjoignableError):
    """PostgreSQL répond, mais toutes ses connexions servent déjà, peut-être à d'autres."""


def est_une_perte(erreur: BaseException) -> bool:
    """Dit si une erreur vient de la connexion, et non de ce qui était demandé.

    Args:
        erreur: Erreur levée pendant l'usage de la base.

    Returns:
        Vrai si PostgreSQL est arrêté, injoignable ou refuse le compte : réessayer
        plus tard a un sens. Faux pour une donnée refusée, un ordre SQL faux ou une
        requête trop longue : PostgreSQL, lui, va bien.
    """
    if isinstance(erreur, DBAPIError):
        if erreur.connection_invalidated:
            return True
        erreur = erreur.__cause__ or erreur
        # SQLAlchemy entoure l'erreur d'asyncpg d'une des siennes.
        erreur = erreur.__cause__ or erreur
    return isinstance(
        erreur,
        _InjoignableError
        | OSError
        | TimeoutError
        | AttenteError
        | asyncpg.PostgresConnectionError
        | asyncpg.InvalidAuthorizationSpecificationError
        | asyncpg.InvalidCatalogNameError
        | asyncpg.AdminShutdownError
        | asyncpg.CrashShutdownError
        | asyncpg.CannotConnectNowError
        | asyncpg.TooManyConnectionsError,
    )


def lire_l_arret(erreur: SQLAlchemyError) -> TravailArreteError | None:
    """Reconnaît un travail que PostgreSQL a arrêté pour sa durée.

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        L'arrêt, ou None si l'erreur dit autre chose.
    """
    if not isinstance(erreur, DBAPIError):
        return None
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    # Deux travaux qui s'attendent l'un l'autre : PostgreSQL en arrête un tout de suite.
    occupe = isinstance(origine, asyncpg.LockNotAvailableError | asyncpg.DeadlockDetectedError)
    if not occupe and not isinstance(origine, asyncpg.QueryCanceledError):
        return None
    # PostgreSQL dit quelle fonction il exécutait : la requête, elle, ne parle que de l'ajout.
    numero = occupe and "kora_numeroter" in (getattr(origine, "context", None) or "")
    requete = " ".join((erreur.statement or "").split())
    return TravailArreteError(requete, occupe=occupe, numero=numero)


def _refus_dit(
    erreur: SQLAlchemyError,
) -> DejaPrisError | HorsDePorteeError | SaisieRefuseeError | VerrouilleError | None:
    """Reconnaît les refus que la base adresse à une personne.

    Ce sont ceux de « kora_limiter », de « kora_reserver » et d'une valeur unique
    (app/base/tables.py), celui d'une date qui vient avant celle qu'elle suit (app/base/suites.py),
    celui d'une période déjà prise (app/base/periodes.py), et le verrou d'un circuit de validation
    (app/base/verrous.py).

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, prêt à montrer, ou None si l'erreur dit autre chose.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    code, detail = getattr(origine, "sqlstate", None), str(getattr(origine, "detail", ""))
    if code == HORS_DE_PORTEE:
        return HorsDePorteeError(detail)
    return (
        refus_du_champ(erreur)
        or refus_du_verrou(erreur)
        or refus_de_l_unicite(erreur)
        or refus_de_la_suite(erreur)
        or refus_de_la_periode(erreur)
        or refus_de_la_boucle(erreur)
    )


class Base:
    """La base de l'application, ouverte une fois pour toutes ses demandes.

    Attributes:
        prete: Vrai si la base répond, est à jour et sépare bien les clients.
        raison: Pourquoi elle ne l'est pas, pour l'administrateur. Vide si elle l'est.
        au_retour: Travail à faire à chaque retour de la base, avant toute demande, et au
            démarrage. Il reçoit de quoi ouvrir une session, et rend les clients chez qui il reste à
            faire, car leurs données sont en train d'être remises. Ils restent fermés jusque-là, et
            le travail est refait un peu plus tard, pendant que les autres sont servis.
        portees: Droits qu'un rôle peut limiter à certains éléments, donnés par « creer_api ».
        reserves: Droit de chaque champ réservé, avec ce champ, donnés de même.
            La base doit savoir appliquer chacun.
        verrous: Tables dont les éléments suivent un circuit de validation, données de même, avec
            les deux champs que le circuit recopie : celui qui nomme l'élément, et celui qui choisit
            les étapes. La base doit refuser d'y changer un élément validé.
        abonnements: Qui écoute les modules, donné par « creer_api ». None tant que personne ne
            l'a dit : un module refuse alors d'enregistrer, plutôt que d'oublier un abonné.
        reveil: À appeler quand un travail de fond vient d'être enregistré, pour qu'il commence
            tout de suite. None : il attend le prochain passage des ouvriers.
        apports: Ce que le reste du socle confie à chaque session, par nom, comme le poste des
            e-mails. Une fonction le retrouve dans « session.info », sans que la route le lui passe.
    """

    def __init__(self, adresse: str | None) -> None:
        """Prépare la connexion, sans encore l'ouvrir.

        Args:
            adresse: Adresse du compte de l'application, ou None si la base n'est
                pas réglée.
        """
        self.prete = False
        self.portees: Collection[str] = ()
        self.reserves: Mapping[str, str] = {}
        self.verrous: Mapping[str, tuple[str, str]] = {}
        self.au_retour: Callable[[OuvrirSession], Awaitable[Collection[UUID]]] | None = None
        self.abonnements: Sequence[Abonnement] | None = None
        self.reveil: Callable[[], None] | None = None
        self.apports: Mapping[str, object] = {}
        self._adresse = adresse
        self.raison = ""
        self._reprise: asyncio.Task[None] | None = None
        self._en_retard: Collection[UUID] = ()
        self._moteur = create_async_engine(
            "postgresql+asyncpg://",
            async_creator=self._connecter,
            # Une connexion coupée pendant qu'elle ne servait pas est remplacée
            # sans que la demande suivante échoue.
            pool_pre_ping=True,
            pool_timeout=ATTENTE,
            # Une erreur imprévue va au journal avec sa requête, mais sans ses valeurs :
            # il y aurait des noms, des adresses, l'empreinte d'un mot de passe.
            hide_parameters=True,
        )
        self._sessions = async_sessionmaker(self._moteur, expire_on_commit=False)

    def chronometrer(self) -> None:
        """Mesure le temps que chaque demande passe à l'attendre (app/base/duree.py)."""
        duree.chronometrer(self._moteur.sync_engine)

    async def ouvrir(self) -> None:
        """Contrôle la base une première fois. À appeler au démarrage.

        Si la base manque, l'application démarre quand même : les essais
        continuent en arrière-plan.

        Raises:
            IsolationIncompleteError: La base répond, mais ne sépare pas les clients.
                L'application ne doit pas démarrer.
        """
        if self._adresse is None:
            self._signaler("aucune base n'est réglée ; les données sont indisponibles")
            return
        await self._controler()
        if (not self.prete or self._en_retard) and self._reprise is None:
            self._reprise = asyncio.create_task(self._reprendre())

    async def fermer(self) -> None:
        """Arrête les essais et ferme les connexions. À appeler à l'arrêt."""
        if self._reprise is not None:
            self._reprise.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reprise
        await self._moteur.dispose()

    async def sonder(self) -> bool:
        """Demande à la base si elle répond, sans attendre qu'un travail le découvre.

        « prete » ne change sinon qu'au premier travail qui échoue.

        Returns:
            La nouvelle valeur de « prete ».

        Raises:
            Exception: Une erreur imprévue, qui n'est pas une perte de connexion.
        """
        if self.prete:
            with contextlib.suppress(BaseIndisponibleError), self._surveiller():
                # Une base figée garde la connexion ouverte sans répondre. Une seconde de
                # plus que l'attente d'une connexion libre, qui n'est pas une panne.
                async with asyncio.timeout(ATTENTE + 1), self._moteur.connect() as connexion:
                    await connexion.execute(sa.text("select 1"))
        return self.prete

    async def _connecter(self) -> DBAPIConnection:
        """Ouvre une connexion, au démarrage comme au milieu d'un travail.

        Returns:
            La connexion.

        Raises:
            _InjoignableError: PostgreSQL ne répond pas, ou refuse le compte.
            _PleineError: Il n'a plus de connexion libre.
            Exception: Une erreur imprévue, telle quelle.
        """
        try:
            return await migrer.connecter(
                self._adresse or "",
                ATTENTE,
                statement_timeout=f"{DUREE}s",
                lock_timeout=f"{ATTENTE_ELEMENT}s",
            )
        except Exception as erreur:
            if not est_une_perte(erreur):
                raise
            pleine = isinstance(erreur, asyncpg.TooManyConnectionsError)
            raise (_PleineError if pleine else _InjoignableError) from erreur

    async def _controler(self) -> None:
        """Met à jour « prete » d'après l'état réel de la base.

        Raises:
            IsolationIncompleteError: La base ne sépare pas les clients.
            Exception: Une erreur imprévue, qui n'est pas une perte de connexion.
        """
        try:
            async with self._moteur.connect() as connexion:
                # La séparation d'abord : une base en retard peut aussi être mal
                # séparée, et c'est plus grave.
                manques = await connexion.run_sync(isolation.manques_du_compte)
                manques += await connexion.run_sync(isolation.manques_des_tables)
                isolation.exiger(manques)
                raison = _ecart_de_version(await connexion.run_sync(_version))
                if not raison:
                    # Après la version : les migrations en attente posent peut-être ces règles.
                    isolation.exiger_les_portees(
                        await connexion.run_sync(isolation.portees_manquantes, self.portees)
                    )
                    isolation.exiger_les_reserves(
                        await connexion.run_sync(isolation.reserves_manquantes, self.reserves)
                    )
                    isolation.exiger_les_verrous(
                        await connexion.run_sync(isolation.verrous_manquants, self.verrous)
                    )
                    isolation.exiger_les_secrets(
                        await connexion.run_sync(isolation.personnels_recopies, self.verrous)
                    )
        except Exception as erreur:
            if not est_une_perte(erreur):
                raise
            raison = (
                "PostgreSQL n'a plus de connexion libre"
                if isinstance(erreur, _PleineError)
                else "PostgreSQL ne répond pas, ou refuse le compte de l'application"
            )
        if raison:
            self._signaler(raison)
            return
        if self.au_retour is not None:
            try:
                self._en_retard = await self.au_retour(self._ouvrir)
            except BaseIndisponibleError:
                # Perdue de nouveau, ce que le journal sait déjà.
                return
            except Exception as erreur:
                # Une base en lecture seule, par exemple. Servir sans ce travail rouvrirait
                # les sessions fermées pendant la panne : mieux vaut y rester.
                self._signaler(f"reprise après la panne impossible : {erreur!r}")
                return
        if self.prete:
            # Il ne restait qu'un client à reprendre.
            return
        # Rien n'attend entre les deux : aucune demande ne se glisse après « au_retour ».
        self.prete, self.raison = True, ""
        journal.info("✓ Base de données prête")

    async def _reprendre(self) -> None:
        """Réessaie jusqu'à ce que la base soit prête, pour tous ses clients."""
        while not self.prete or self._en_retard:
            await asyncio.sleep(PAUSE)
            try:
                await self._controler()
            except IsolationIncompleteError as erreur:
                # Trop tard pour refuser de démarrer : la base reste fermée.
                self._signaler(str(erreur))
            except Exception as erreur:
                self._signaler(f"contrôle de la base impossible : {erreur!r}")

    def _signaler(self, raison: str) -> None:
        """Ferme l'accès aux données, et le dit au journal une seule fois.

        Args:
            raison: Ce qui ne va pas, pour l'administrateur.
        """
        self.prete = False
        if raison != self.raison:
            self.raison = raison
            journal.warning("✗ Base de données : %s", raison)

    def _perdre(self, erreur: Exception) -> None:
        """Note que la base ne répond plus, et relance les essais.

        Args:
            erreur: Perte reconnue par « est_une_perte ».
        """
        if isinstance(erreur, AttenteError | _PleineError):
            # Toutes les connexions servent déjà, celles de l'application ou celles du
            # serveur : PostgreSQL répond, et les autres demandes doivent pouvoir finir.
            journal.warning("✗ Base de données : aucune connexion libre")
            return
        self._signaler("PostgreSQL ne répond plus")
        if self._reprise is None or self._reprise.done():
            self._reprise = asyncio.create_task(self._reprendre())

    @contextlib.contextmanager
    def _surveiller(self) -> Generator[None]:
        """Traduit une perte de la base pendant un bloc, et lance la reprise.

        Yields:
            Rien ; le bloc parle à la base.

        Raises:
            BaseIndisponibleError: La base a été perdue pendant le bloc.
            Exception: Toute autre erreur du bloc, telle quelle.
        """
        try:
            yield
        except Exception as erreur:
            if not est_une_perte(erreur):
                raise
            self._perdre(erreur)
            raise BaseIndisponibleError from erreur

    @contextlib.asynccontextmanager
    async def session(self, client: UUID) -> AsyncGenerator[AsyncSession]:
        """Ouvre une session où seules les données d'un client existent.

        Le travail est validé à la sortie du bloc, ou défait si une erreur en
        sort. Une route reçoit plutôt la sienne de « SessionDuClient ».

        Args:
            client: Client à servir, tel que « trouver_client » le rend.

        Yields:
            La session.

        Raises:
            BaseIndisponibleError: La base manque, ou a été perdue en route.
            ClientFermeError: Les données de ce client sont en train d'être remises.
            TravailArreteError: Une requête a duré plus de DUREE, ou attendu plus
                d'ATTENTE_ELEMENT.
            HorsDePorteeError: La personne change un élément que ses droits ne lui laissent pas.
            DejaPrisError: Elle donne une valeur unique qu'un autre élément a déjà.
            SaisieRefuseeError: Elle remplit un champ réservé sans en avoir le droit.
            VerrouilleError: Elle change un élément envoyé pour validation, ou déjà validé.
            SQLAlchemyError: PostgreSQL refuse ce que le bloc demande.

        Example:
            Dans une tâche de fond, hors de toute demande::

                async with base.session(client) as session:
                    session.add(Facture(numero="2026-001"))

            Un long rapport, qui a besoin de plus de temps. Le réglage ne vaut que pour ce
            travail::

                await session.execute(sa.text("set local statement_timeout = '5min'"))
        """
        if not self.prete:
            raise BaseIndisponibleError
        if client in self._en_retard:
            raise ClientFermeError
        async with self._ouvrir(client) as session:
            yield session

    @contextlib.asynccontextmanager
    async def _ouvrir(self, client: UUID) -> AsyncGenerator[AsyncSession]:
        """Fait ce que « session » promet, même si la base n'est pas encore déclarée prête.

        Args:
            client: Client à servir.

        Yields:
            La session.

        Raises:
            BaseIndisponibleError: La base a été perdue en route.
            TravailArreteError: PostgreSQL a arrêté un travail trop long.
            HorsDePorteeError: La personne change un élément que ses droits ne lui laissent pas.
            DejaPrisError: Elle donne une valeur unique qu'un autre élément a déjà.
            SaisieRefuseeError: Elle remplit un champ réservé sans en avoir le droit.
            VerrouilleError: Elle change un élément envoyé pour validation, ou déjà validé.
            SQLAlchemyError: PostgreSQL refuse ce que le bloc demande.
        """
        async with self._sessions() as session:
            attacher(session, client)
            session.info[ABONNEMENTS] = self.abonnements
            session.info[REVEIL] = self.reveil
            session.info.update(self.apports)
            session.info[RESERVES] = {champ: droit for droit, champ in self.reserves.items()}
            with self._surveiller(), duree.attendre():
                # Ouvre la connexion tout de suite : la suite n'échoue plus pour cela.
                await session.connection()
            try:
                yield session
                with duree.attendre():
                    await session.commit()
            except SQLAlchemyError as erreur:
                # Seulement les erreurs de la base : un fichier absent, dans le code
                # de la route, n'est pas une panne de PostgreSQL.
                if not est_une_perte(erreur):
                    if arret := lire_l_arret(erreur) or _refus_dit(erreur):
                        raise arret from erreur
                    raise
                self._perdre(erreur)
                raise BaseIndisponibleError from erreur

    async def trouver_client(self, nom: str) -> UUID | None:
        """Cherche un client actif par son nom court.

        Args:
            nom: Nom court, comme « acme » dans « acme.exemple.ci ».

        Returns:
            Son identifiant, ou None s'il n'existe pas ou s'il est suspendu.

        Raises:
            BaseIndisponibleError: La base manque.
            Exception: Une erreur imprévue, qui n'est pas une perte de connexion.
        """
        if not self.prete:
            raise BaseIndisponibleError
        with self._surveiller(), duree.attendre():
            async with self._moteur.connect() as connexion:
                return await connexion.scalar(
                    sa.text("select public.kora_tenant(:nom)"), {"nom": nom}
                )


async def agir_pour(session: AsyncSession, compte: UUID) -> None:
    """Dit à PostgreSQL pour qui la session travaille, jusqu'à sa fin.

    La base écrit ce compte comme auteur de chaque ajout et de chaque changement. Une route
    réservée n'a rien à appeler : « Moi » s'en charge. Une tâche de fond commencée par une
    personne l'appelle elle-même ; sans cela, l'auteur est l'application. Elle appelle ensuite
    « app.base.portees.dire_les_limites » : sinon, les tables à portée lui paraissent vides.

    Args:
        session: Session de la base, rendue par « Base.session ».
        compte: Compte de la personne, chez le client de la session.

    Example:
        ::

            async with base.session(client) as session:
                await agir_pour(session, moi.compte.id)
                session.add(Facture(numero="2026-001"))
    """
    # Relu au début de chaque transaction : voir « attacher ».
    session.info[COMPTE] = str(compte)
    await session.execute(_REGLER, {"reglage": COMPTE, "valeur": str(compte)})


def attacher(session: AsyncSession, client: UUID, *, meme_ferme: bool = False) -> None:
    """Choisit le client au début de chaque transaction d'une session.

    Le choix ne vaut que pour la transaction : la connexion sert ensuite un autre
    client sans rien en garder. Il est refait à chaque fois, sinon un « commit » au
    milieu d'un travail laisserait la suite sans client. La personne donnée à
    « agir_pour » est redite avec lui, et ses limites aussi.

    Une transaction ne commence pas chez un client dont les données sont en train d'être remises :
    « ClientFermeError » sort alors de la première requête.

    Args:
        session: Session neuve.
        client: Client à servir.
        meme_ferme: Vrai pour ne lire que son journal d'audit, qu'une remise ne change pas.
    """
    debut = {
        "reglage": REGLAGE,
        "valeur": str(client),
        "fermeture": FERMETURE,
        "cle": cle_de_fermeture(client),
        "jour": JOUR,
    }

    def choisir(_: Session, __: SessionTransaction, connexion: Connection) -> None:
        """Donne le client à PostgreSQL, et la personne si elle est connue.

        Args:
            _: La session, inutile ici.
            __: La transaction, inutile ici.
            connexion: Connexion où la transaction vient de commencer.

        Raises:
            ClientFermeError: Les données du client sont en train d'être remises.
        """
        if meme_ferme:
            connexion.execute(_REGLER, {"reglage": REGLAGE, "valeur": str(client)})
        elif not connexion.execute(
            # Le jour change pendant qu'une session reste ouverte : il est relu à chaque fois.
            _COMMENCER,
            debut | {"aujourd_hui": horloge.aujourd_hui().isoformat()},
        ).one()[1]:
            raise ClientFermeError
        if compte := session.info.get(COMPTE):
            connexion.execute(_REGLER, {"reglage": COMPTE, "valeur": compte})
        if limites := session.info.get(LIMITES):
            connexion.execute(_REGLER, {"reglage": LIMITES, "valeur": limites})

    session.info[REGLAGE] = client
    event.listen(session.sync_session, "after_begin", choisir)


def _version(connexion: Connection) -> str | None:
    """Lit la version de la base avec le compte de l'application.

    Args:
        connexion: Connexion du compte de l'application.

    Returns:
        Le numéro de la dernière migration appliquée, ou None si la base est vide.
    """
    if connexion.scalar(sa.text("select to_regproc('public.kora_version')")) is None:
        return None
    return connexion.scalar(sa.text("select public.kora_version()"))


def _ecart_de_version(actuelle: str | None) -> str:
    """Compare la version de la base à celle que le code attend.

    Args:
        actuelle: Version de la base, ou None si elle est vide.

    Returns:
        Ce qui ne va pas, ou un texte vide si les deux s'accordent.
    """
    attendue = migrer.liste()[-1].version
    if actuelle == attendue:
        return ""
    return (
        f"la base est à la version {actuelle or 'vide'}, le code attend la {attendue} ; "
        "appliquez les migrations (« kora dev » le fait à son lancement)"
    )
