"""Outils des tests qui parlent à une vraie base PostgreSQL.

La base vient de « kora test », qui la crée puis l'efface. Les montages
« base_vide » et « base_a_jour » (conftest.py) la donnent aux tests.
"""

import asyncio
import base64
import contextlib
import time
from collections.abc import AsyncGenerator, Callable, Coroutine, Generator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import horloge
from app.base import migrer
from app.base.connexion import Base
from app.base.modeles import DuClient, Modele
from app.base.portees import TOUTES, Limites
from app.base.tables import creer_table_du_client
from app.comptes.gestion import donner_les_roles
from app.comptes.modeles import Compte
from app.droits.modeles import MEMBRE, DroitDuRole, Role, VersionDesDroits
from app.principal import creer_api
from app.reglages import Reglages
from tests.conformite import comparer

SECRET = base64.b64encode(bytes(range(32))).decode()
"""Secret de l'application pendant les tests. Il ne protège rien."""

PAGE = """<!doctype html><script src="/_next/static/a1b2.js"></script>
<script>self.essai = "é < à"</script><script id="b">alert(1)</script>"""
"""Page compilée d'exemple, avec deux scripts écrits dans la page."""


@dataclass(frozen=True, slots=True)
class Adresses:
    """Les deux comptes de la base de test.

    Attributes:
        application: Adresse avec le compte de l'application, sans privilège.
        proprietaire: Adresse avec le compte qui possède les tables.
    """

    application: str
    proprietaire: str


class Facture(DuClient, Modele):
    """Table d'exemple, créée par « creer_factures ».

    Attributes:
        numero: Numéro de la facture, unique chez un même client.
        montant: Montant, en décimal comme toute somme d'argent.
    """

    __tablename__ = "factures_de_test"

    numero: Mapped[str]
    montant: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))


def socle(reglages: Reglages) -> FastAPI:
    """Crée l'API sans aucun module du projet.

    Les tests du socle ajoutent leurs propres routes et leurs propres droits. Ils
    passent ainsi de la même façon quels que soient les modules du projet.

    Args:
        reglages: Réglages de l'application.

    Returns:
        L'API, à compléter puis à donner à « assembler ».
    """
    return creer_api(reglages, modules=())


def navigateur(application: ASGIApp, hote: str = "testserver", schema: str = "http") -> TestClient:
    """Ouvre un navigateur simulé, dont les demandes viennent de l'application.

    Args:
        application: Application entière, rendue par « assembler » ou « creer ».
        hote: Nom de serveur visité.
        schema: « http » ou « https ».

    Returns:
        Un client qui annonce l'adresse de la page, comme un vrai navigateur. Une réponse que
        son contrat ne prévoit pas fait échouer le test qui la reçoit.
    """
    servie: Scope = {}

    async def noter(scope: Scope, receive: Receive, send: Send) -> None:
        """Retient quelle route sert la demande en cours.

        Args:
            scope: Description de la demande, que l'API complète avec sa route.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """

        async def partir(message: Message) -> None:
            """Note la route au départ de la réponse : le navigateur n'attend pas la suite.

            Args:
                message: Morceau de réponse.
            """
            servie["endpoint"] = scope.get("endpoint")
            await send(message)

        await application(scope, receive, partir)

    def controler(reponse: Response) -> None:
        """Compare une réponse à son contrat, si la route est celle de l'application.

        Args:
            reponse: La réponse reçue.
        """
        # Un test ajoute parfois sa propre route. Son adresse peut être aussi celle d'un
        # module du projet, dont le contrat ne dit rien d'elle.
        route = servie.get("endpoint")
        if route is None or route.__module__.startswith("app."):
            comparer(reponse)

    adresse = f"{schema}://{hote}"
    client = TestClient(noter, base_url=adresse, headers={"origin": adresse})
    client.event_hooks = {"response": [controler]}
    return client


def en_proprietaire[T](
    adresses: Adresses, travail: Callable[[AsyncEngine], Coroutine[Any, Any, T]]
) -> T:
    """Fait un travail avec le compte propriétaire, hors de toute application.

    Args:
        adresses: Adresses de la base de test.
        travail: Fonction asynchrone qui reçoit le moteur, comme « migrer.monter ».

    Returns:
        Ce que le travail rend.
    """

    async def faire() -> T:
        """Ouvre la base, fait le travail et la referme.

        Returns:
            Ce que le travail rend.
        """
        moteur = migrer.ouvrir(adresses.proprietaire)
        try:
            return await travail(moteur)
        finally:
            await moteur.dispose()

    # Dans un fil à part : un test asynchrone a déjà une boucle en marche.
    with ThreadPoolExecutor(1) as fil:
        return fil.submit(asyncio.run, faire()).result()


def en_transaction[T](adresses: Adresses, travail: Callable[[Connection], T]) -> T:
    """Fait un travail avec le compte propriétaire, dans une transaction.

    Args:
        adresses: Adresses de la base de test.
        travail: Fonction ordinaire qui reçoit la connexion.

    Returns:
        Ce que le travail rend.
    """

    async def faire(moteur: AsyncEngine) -> T:
        """Fait le travail et le valide.

        Args:
            moteur: Moteur du compte propriétaire.

        Returns:
            Ce que le travail rend.
        """
        async with moteur.begin() as connexion:
            return await connexion.run_sync(travail)

    return en_proprietaire(adresses, faire)


def executer(adresses: Adresses, *ordres: str) -> None:
    """Exécute des ordres SQL avec le compte propriétaire, tous ou aucun.

    Args:
        adresses: Adresses de la base de test.
        *ordres: Ordres SQL.
    """

    def faire(connexion: Connection) -> None:
        """Exécute les ordres l'un après l'autre.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        for ordre in ordres:
            connexion.execute(sa.text(ordre))

    en_transaction(adresses, faire)


def jouer(adresses: Adresses, *gestes: Callable[[], None]) -> None:
    """Fait ce qu'une migration ferait.

    Args:
        adresses: Adresses de la base de test.
        *gestes: Ce que la migration fait.
    """

    def faire(connexion: Connection) -> None:
        """Joue la migration.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        with Operations.context(MigrationContext.configure(connexion)):
            for geste in gestes:
                geste()

    en_transaction(adresses, faire)


def recente(date: datetime | None) -> bool:
    """Dit si une date vient d'être écrite.

    Args:
        date: La date.

    Returns:
        Vrai à moins d'une minute de maintenant.
    """
    return date is not None and abs(datetime.now(UTC) - date) < timedelta(minutes=1)


def vider(adresses: Adresses) -> None:
    """Retire tout ce que les migrations et les tests ont créé.

    Args:
        adresses: Adresses de la base de test.
    """

    def faire(connexion: Connection) -> None:
        """Supprime les objets, sans toucher aux droits préparés par Kora.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        connexion.execute(sa.text("drop schema if exists kora cascade"))
        for genre, nom in connexion.execute(
            sa.text("""
                select case relkind when 'm' then 'materialized view' when 'v' then 'view'
                       else 'table' end, relname
                from pg_class where relnamespace = 'public'::regnamespace
                and relkind in ('r', 'p', 'v', 'm')
            """)
        ).all():
            connexion.execute(sa.text(f'drop {genre} if exists public."{nom}" cascade'))
        # Toutes, même celle qu'un test a posée pour tromper l'application : elle tromperait aussi
        # les tests suivants.
        for fonction in connexion.scalars(
            sa.text("""
                select oid::regprocedure::text from pg_proc
                where pronamespace = 'public'::regnamespace and proowner = current_user::regrole
            """)
        ).all():
            connexion.execute(sa.text(f"drop routine if exists {fonction} cascade"))

    en_transaction(adresses, faire)


def mettre_a_jour(adresses: Adresses) -> None:
    """Applique toutes les migrations du projet.

    Args:
        adresses: Adresses de la base de test.
    """
    en_proprietaire(adresses, migrer.monter)


_COPIEES: set[str] = set()
"""Bases dont le modèle est prêt, dans ce processus."""


def ouvrir_a_jour(adresses: Adresses) -> None:
    """Rend la base telle que les migrations la laissent, sans rien d'un test d'avant.

    La première fois, les migrations sont jouées, puis la base est recopiée à côté, dans
    « <base>__modele ». Ensuite, chaque test repart de cette copie : un vingtième de seconde, au
    lieu d'une seconde ou deux. Un test qui contrôle les migrations elles-mêmes prend « base_vide ».

    Sans le droit de créer une base, les migrations sont jouées à chaque test. C'est le cas sur un
    PostgreSQL préparé par un « kora » plus ancien que le projet.

    Args:
        adresses: Adresses de la base de test.
    """
    if adresses.proprietaire in _COPIEES:
        _copier(adresses, "__modele", "")
        return
    vider(adresses)
    mettre_a_jour(adresses)
    if _peut_copier(adresses):
        _copier(adresses, "", "__modele")
        _COPIEES.add(adresses.proprietaire)


def _peut_copier(adresses: Adresses) -> bool:
    """Dit si le compte propriétaire peut recopier la base.

    Args:
        adresses: Adresses de la base de test.

    Returns:
        Vrai s'il peut créer une base, et si la seconde base est là : une base ne s'efface pas
        depuis elle-même.
    """
    question = sa.text("""
        select rolcreatedb and exists (
            select from pg_database where datname = current_database() || '__essai'
        ) from pg_roles where rolname = current_user
    """)
    return bool(en_transaction(adresses, lambda connexion: connexion.scalar(question)))


def _copier(adresses: Adresses, depuis: str, vers: str) -> None:
    """Remplace une base par la copie d'une autre.

    Args:
        adresses: Adresses de la base de test.
        depuis: Fin du nom de la base à recopier. Vide : la base de test.
        vers: Fin du nom de la base à remplacer. Vide : la base de test.
    """
    base = make_url(adresses.application)
    proprietaire = make_url(adresses.proprietaire)
    seconde = f"{base.database}__essai"

    async def ordonner(compte: URL, *ordres: str) -> None:
        """Exécute des ordres depuis la seconde base, hors de toute transaction.

        Args:
            compte: Adresse du compte qui les donne.
            *ordres: Les ordres.
        """
        adresse = compte.set(database=seconde).render_as_string(hide_password=False)
        moteur = migrer.ouvrir(adresse).execution_options(isolation_level="AUTOCOMMIT")
        try:
            async with moteur.connect() as connexion:
                for ordre in ordres:
                    await connexion.execute(sa.text(ordre))
        finally:
            await moteur.dispose()

    async def faire() -> None:
        """Efface la base à remplacer, puis la recopie."""
        nom = f"{base.database}{vers}"
        effacer = f'drop database if exists "{nom}"'
        try:
            await ordonner(proprietaire, f"{effacer} with (force)")
        except DBAPIError:
            # Une connexion que le propriétaire ne peut pas couper. Celle de l'application, oubliée
            # par un test : elle seule le peut. Ou le nettoyage automatique de PostgreSQL : sans
            # « force », il s'arrête de lui-même.
            couper = f"""
                select pg_terminate_backend(pid, 10000) from pg_stat_activity
                where datname = '{nom}' and usename = current_user
            """  # noqa: S608
            await ordonner(base, couper)
            await ordonner(proprietaire, couper, effacer)
        await ordonner(
            proprietaire,
            f'create database "{nom}" template "{base.database}{depuis}"',
            # PostgreSQL recopie tout, sauf qui peut entrer.
            f'revoke all on database "{nom}" from public',
            f'grant connect on database "{nom}" to "{base.username}"',
        )

    # Dans un fil à part : un test asynchrone a déjà une boucle en marche.
    with ThreadPoolExecutor(1) as fil:
        fil.submit(asyncio.run, faire()).result()


def creer_factures(adresses: Adresses) -> None:
    """Crée la table de « Facture », comme une migration le ferait.

    Args:
        adresses: Adresses d'une base à jour.
    """

    def faire(connexion: Connection) -> None:
        """Joue la migration.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        with Operations.context(MigrationContext.configure(connexion)):
            creer_table_du_client(
                Facture.__tablename__,
                sa.Column("numero", sa.Text, nullable=False),
                sa.Column("montant", sa.Numeric(14, 2), nullable=False),
                # Contrôlée à la validation seulement : une route peut donc finir sans
                # erreur, et sa validation échouer.
                sa.UniqueConstraint("tenant_id", "numero", deferrable=True, initially="DEFERRED"),
            )

    en_transaction(adresses, faire)


TEMPORAIRES = """do $$ begin
    execute format('{} temporary on database %I {} public', current_database());
end $$"""
"""Donne à tout compte le droit de créer des tables temporaires, ou le retire : « grant » et
« to », ou « revoke » et « from »."""


def creer_client(adresses: Adresses, nom: str, *, actif: bool = True) -> UUID:
    """Ajoute un client à l'application.

    Args:
        adresses: Adresses d'une base à jour.
        nom: Nom court du client.
        actif: Faux pour un client suspendu.

    Returns:
        L'identifiant du client.
    """
    return en_transaction(
        adresses,
        lambda connexion: connexion.execute(
            sa.text("""
                insert into kora.tenants (id, identifiant, nom, actif)
                values (gen_random_uuid(), :nom, :nom, :actif) returning id
            """),
            {"nom": nom, "actif": actif},
        ).scalar_one(),
    )


@contextlib.asynccontextmanager
async def ouverte(adresse: str) -> AsyncGenerator[Base]:
    """Ouvre la base comme l'application le fait, et la referme ensuite.

    Args:
        adresse: Adresse à ouvrir.

    Yields:
        La base.
    """
    base = Base(adresse)
    try:
        await base.ouvrir()
        yield base
    finally:
        await base.fermer()


@dataclass
class Horloge:
    """Heure des tests, donnée par le montage « horloge ». Elle n'avance pas seule.

    Attributes:
        heure: L'heure que l'application croit être.
    """

    heure: datetime = field(default_factory=lambda: datetime(2026, 1, 5, 8, tzinfo=UTC))

    def avancer(self, duree: timedelta) -> None:
        """Fait passer du temps.

        Args:
            duree: Temps à ajouter.
        """
        self.heure += duree


async def creer_compte(
    base: Base,
    client: UUID,
    email: str,
    *,
    nom: str | None = None,
    role: str | list[str] = MEMBRE,
    mot_de_passe: str | None = None,
) -> Compte:
    """Ajoute un compte à un client.

    Args:
        base: La base ouverte.
        client: Client du compte.
        email: Adresse e-mail, écrite telle quelle dans la base.
        nom: Nom de la personne. Par défaut, le début de l'adresse.
        role: Clé de son rôle, fourni ou rendu par « creer_role ». Une liste s'il en a plusieurs.
        mot_de_passe: Empreinte du mot de passe, ou None s'il n'est pas choisi.

    Returns:
        Le compte.
    """
    compte = Compte(
        email=email,
        nom=nom or email.partition("@")[0],
        mot_de_passe=mot_de_passe,
        cree_le=horloge.maintenant(),
    )
    async with base.session(client) as session:
        session.add(compte)
        await session.flush()
        await donner_les_roles(session, compte, [role] if isinstance(role, str) else role)
    return compte


async def creer_role(
    base: Base, client: UUID, nom: str, *droits: str, limites: Limites | None = None
) -> str:
    """Ajoute un rôle à un client, sans passer par l'API.

    Args:
        base: La base ouverte.
        client: Le client.
        nom: Nom du rôle.
        *droits: Ses droits.
        limites: Portée de ceux qui ne valent pas pour tous les éléments.

    Returns:
        La clé du rôle.
    """
    role, portees = Role(nom=nom), limites or {}
    async with base.session(client) as session:
        session.add(role)
        await session.flush()
        session.add_all(
            DroitDuRole(role_id=role.id, droit=droit, portee=portees.get(droit, TOUTES))
            for droit in droits
        )
        await changer_de_version(session)
    return str(role.id)


async def changer_de_version(session: AsyncSession) -> None:
    """Dit à l'application que les rôles du client ont changé.

    Args:
        session: Session de la base, ouverte sur le client.
    """
    await session.execute(
        insert(VersionDesDroits)
        .values(version=1)
        .on_conflict_do_update(
            index_elements=[VersionDesDroits.tenant_id],
            set_={"version": VersionDesDroits.version + 1},
        )
    )


async def attendre_en_base(session: AsyncSession, requete: str, **valeurs: object) -> Any:  # noqa: ANN401
    """Attend que PostgreSQL réponde autre chose que rien, zéro ou faux, en 20 secondes au plus.

    Args:
        session: Session qui pose la question. Elle garde ce qu'elle a déjà pris.
        requete: La question, en SQL. Elle rend une seule valeur.
        **valeurs: Ce que la question nomme avec « : ».

    Returns:
        La réponse.
    """
    async with asyncio.timeout(20):
        while not (reponse := await session.scalar(sa.text(requete), valeurs)):
            await session.execute(sa.text("select pg_sleep(0.02)"))
    return reponse


async def attendre_un_bloque(session: AsyncSession) -> int:
    """Attend qu'un autre travail soit bloqué par ce que cette session a pris.

    À prendre pour prouver que deux travaux se croisent. Compter les attentes de « pg_locks » ne
    suffit pas : cette table montre celles de tout le serveur, donc aussi celles des tests que
    « kora test » mène à côté, dans une autre base.

    Args:
        session: Session qui a pris la ligne ou la table.

    Returns:
        Le numéro, dans PostgreSQL, de la connexion bloquée.

    Example:
        await session.get_one(Compte, cle, with_for_update=True)
        demande = groupe.create_task(visite.delete(adresse))
        await attendre_un_bloque(session)
    """
    return await attendre_en_base(
        session,
        "select pid from pg_locks"
        " where not granted and pg_backend_pid() = any(pg_blocking_pids(pid)) limit 1",
    )


def par_un_relais(adresse: str, port: int) -> str:
    """Fait passer une adresse par un port de cette machine.

    Args:
        adresse: Adresse PostgreSQL.
        port: Port du relais.

    Returns:
        La même adresse, avec le même compte, qui vise le relais.
    """
    return make_url(adresse).set(host="127.0.0.1", port=port).render_as_string(hide_password=False)


def attendre(condition: Callable[[], bool]) -> None:
    """Attend un travail de fond de l'application.

    Args:
        condition: Ce qui doit devenir vrai, en 10 secondes au plus.
    """
    fin = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < fin, "la condition attendue n'arrive pas"
        time.sleep(0.02)


@contextlib.contextmanager
def relais_a_part(adresse: str) -> Generator[Interrupteur]:
    """Met un relais devant PostgreSQL, pour un test qui n'est pas asynchrone.

    Args:
        adresse: Adresse PostgreSQL à atteindre.

    Yields:
        De quoi couper et rétablir la base. Elle répond au début.
    """
    boucle = asyncio.new_event_loop()
    # Fermée en dernier, même si le test échoue.
    with contextlib.closing(boucle), ThreadPoolExecutor(1) as fil:
        fil.submit(boucle.run_forever)
        interrupteur = Interrupteur(Relais(adresse), boucle, adresse)
        interrupteur.retablir()
        try:
            yield interrupteur
        finally:
            interrupteur.couper()
            boucle.call_soon_threadsafe(boucle.stop)


class Interrupteur:
    """Coupe et rétablit PostgreSQL pour l'application d'un test.

    Attributes:
        adresse: Adresse à donner à l'application.
    """

    def __init__(self, relais: Relais, boucle: asyncio.AbstractEventLoop, adresse: str) -> None:
        """Prépare l'interrupteur.

        Args:
            relais: Relais à commander.
            boucle: Boucle où il travaille, dans un autre fil.
            adresse: Adresse PostgreSQL à atteindre.
        """
        self._relais = relais
        self._boucle = boucle
        self._cible = adresse
        self._coupe = True

    @property
    def adresse(self) -> str:
        """Donne l'adresse du relais.

        Returns:
            L'adresse, avec le même compte.
        """
        return par_un_relais(self._cible, self._relais.port)

    def couper(self) -> None:
        """Arrête PostgreSQL pour l'application, s'il ne l'est pas déjà."""
        if not self._coupe:
            self._coupe = True
            asyncio.run_coroutine_threadsafe(self._relais.couper(), self._boucle).result(10)

    def retablir(self) -> None:
        """Relance PostgreSQL pour l'application."""
        self._coupe = False
        asyncio.run_coroutine_threadsafe(self._relais.ouvrir(), self._boucle).result(10)


class Relais:
    """Port de cette machine qui mène à PostgreSQL, et qui peut être coupé.

    Le couper imite l'arrêt de PostgreSQL, sans toucher au vrai.

    Attributes:
        port: Port d'écoute, le même après chaque reprise.
    """

    def __init__(self, adresse: str) -> None:
        """Prépare le relais, sans encore l'ouvrir.

        Args:
            adresse: Adresse PostgreSQL à atteindre.
        """
        cible = make_url(adresse)
        self._cible = (cible.host or "127.0.0.1", cible.port or 5432)
        self.port = 0
        self._serveur: asyncio.Server | None = None
        self._liens: set[asyncio.StreamWriter] = set()

    async def ouvrir(self) -> None:
        """Laisse passer les connexions."""
        self._serveur = await asyncio.start_server(self._relier, "127.0.0.1", self.port)
        self.port = self._serveur.sockets[0].getsockname()[1]

    async def couper(self) -> None:
        """Coupe les connexions en cours et refuse les suivantes."""
        assert self._serveur is not None
        self._serveur.close()
        for lien in list(self._liens):
            lien.transport.abort()
        await self._serveur.wait_closed()

    async def _relier(self, lecture: asyncio.StreamReader, ecriture: asyncio.StreamWriter) -> None:
        """Relie un visiteur à PostgreSQL, jusqu'à la fin de l'un des deux.

        Args:
            lecture: Ce que le visiteur envoie.
            ecriture: Ce qu'il reçoit.
        """
        lecture_base, ecriture_base = await asyncio.open_connection(*self._cible)
        self._liens |= {ecriture, ecriture_base}
        try:
            async with asyncio.TaskGroup() as groupe:
                groupe.create_task(self._copier(lecture, ecriture_base))
                groupe.create_task(self._copier(lecture_base, ecriture))
        finally:
            self._liens -= {ecriture, ecriture_base}

    @staticmethod
    async def _copier(lecture: asyncio.StreamReader, ecriture: asyncio.StreamWriter) -> None:
        """Recopie un sens de la conversation.

        Args:
            lecture: D'où viennent les octets.
            ecriture: Où ils vont. Fermée à la fin.
        """
        try:
            while morceau := await lecture.read(65536):
                ecriture.write(morceau)
                await ecriture.drain()
        except ConnectionError:
            pass
        finally:
            ecriture.close()
