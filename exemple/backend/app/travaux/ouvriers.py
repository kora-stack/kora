"""Ouvriers : ils font les travaux de fond, à côté des demandes.

Un travail se fait en deux transactions. La première compte un essai de plus. La seconde verrouille
la ligne, fait le travail et note sa fin : le processus tué au milieu, PostgreSQL défait tout et
rend la ligne, et un autre essai commence. Comme l'essai est déjà compté, un travail qui tue
l'application à chaque fois finit par s'arrêter, au lieu de la tuer sans fin.

« for update skip locked » donne chaque ligne à un seul ouvrier, même si plusieurs copies de
l'application se partagent la base.
"""

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import Base, BaseIndisponibleError, ClientFermeError, agir_pour
from app.base.portees import sans_limite
from app.services import ServiceNonRegleError, masquer
from app.travaux.rythme import Minutes
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail, TravailMalDeclareError, TravailRefuseError

ENSEMBLE = 4
"""Travaux faits en même temps. Chacun garde une connexion : les demandes ont besoin des autres."""

PAR_CLIENT = 2
"""La même chose chez un seul client : un client qui en lance mille ne bloque pas les autres."""

RYTHME = 5
"""Secondes entre deux regards sur la file. Un travail lancé par cette application n'attend pas."""

BALAYAGE = 3600
"""Secondes entre deux passages chez tous les clients : travaux réguliers, ménage, oubliés."""

DELAIS = tuple(timedelta(minutes=minutes) for minutes in (1, 5, 30, 120, 360))
"""Attente après chaque échec. La dernière vaut pour les suivants."""

PATIENCE = 5
"""Secondes laissées à un travail en cours quand l'application s'arrête. Le serveur la tue au bout
de dix : le reste est pour fermer la base."""

REPRISE = timedelta(minutes=1)
"""Temps laissé à un essai compté pour verrouiller sa ligne. Avant, un autre ouvrier le croirait
interrompu. Le même est dans la migration 0018."""

GARDE = {
    Etat.FINI: timedelta(days=7),
    Etat.ECHEC: timedelta(days=90),
    Etat.ABANDONNE: timedelta(days=90),
}
"""Temps où un travail terminé reste visible."""

GARDE_FREQUENT = timedelta(days=1)
"""La même chose pour une réussite d'un travail qui revient plusieurs fois par heure : une semaine
en ferait des centaines, et cacherait les autres."""

INCONNU = "L'application ne connaît plus ce travail : son module a été retiré ou renommé."
ILLISIBLE = "Ce travail a été demandé par une version qui l'écrivait autrement."
TROP_LONG = "Le travail n'a pas fini à temps."
IMPREVU = "Une erreur imprévue ({nom}). Le journal du serveur en dit plus."
INTERROMPU = "L'application s'est arrêtée pendant le travail, à chaque essai."

_PERSONNE = UUID(int=0)
_REVEILS = sa.text("select id, client from public.kora_reveils(:jusqu_a)")
_VUS = sa.text("select public.kora_reveils_vus(:reveils)").bindparams(
    sa.bindparam("reveils", type_=sa.ARRAY(sa.BigInteger))
)
_CLIENTS = sa.text("select public.kora_clients_actifs()")
_ACTIF = sa.text("select :client in (select public.kora_clients_actifs())").bindparams(
    sa.bindparam("client", type_=sa.Uuid)
)
_LAISSER = sa.text("select set_config('statement_timeout', :delai, true)")

journal = logging.getLogger("app")


@dataclass(frozen=True, slots=True)
class _Pris:
    """Un travail dont un essai vient d'être compté.

    Attributes:
        id: Sa ligne.
        essai: Numéro de cet essai. Un autre ouvrier qui en compte un de plus rend celui-ci caduc.
        travail: Ce que c'est.
    """

    id: UUID
    essai: int
    travail: Travail[Any]


class Ouvriers:
    """Fait les travaux de fond de tous les clients.

    Attributes:
        connus: Les travaux que l'application sait faire, par nom.
        a_la_demande: Vrai dans un test : rien ne se fait de soi-même, seulement par « tout_faire ».
            Il sait ainsi quand un travail est fini.
    """

    def __init__(
        self,
        base: Base,
        travaux: Iterable[Travail[Any]],
        fuseau: ZoneInfo,
        *,
        garder: bool = False,
        accueil: Callable[[AsyncSession], Awaitable[object]] | None = None,
    ) -> None:
        """Prépare les ouvriers, sans les lancer.

        Args:
            base: La base.
            travaux: Tous ceux que l'application sait faire.
            fuseau: Fuseau du lieu, pour ceux qui reviennent à heure fixe.
            garder: Vrai pour garder les données d'un travail fini, afin de les lire en développant.
                Sinon elles s'effacent avec lui : elles peuvent nommer une personne.
            accueil: Ce que l'application prépare chez chaque client en y arrivant, puis chaque
                heure. Il reçoit une session chez lui, et ne refait pas ce qui l'est déjà.

        Raises:
            TravailMalDeclareError: Deux travaux ont le même nom.
        """
        self.connus: dict[str, Travail[Any]] = {}
        for travail in travaux:
            if self.connus.setdefault(travail.nom, travail) is not travail:
                raise TravailMalDeclareError(f"deux travaux se nomment « {travail.nom} »")
        self.a_la_demande = False
        self._base = base
        self._fuseau = fuseau
        self._garder = garder
        self._accueil = accueil
        self._reveil = asyncio.Event()
        self._places = asyncio.Semaphore(ENSEMBLE)
        self._chez: Counter[UUID] = Counter()
        self._accueillis: set[UUID] = set()
        self._en_service: set[asyncio.Task[None]] = set()
        self._tache: asyncio.Task[None] | None = None
        self._arret = False

    def reveiller(self) -> None:
        """Fait regarder la file tout de suite."""
        self._reveil.set()

    def demarrer(self) -> None:
        """Lance les ouvriers à côté des demandes."""
        if self.a_la_demande:
            return
        self._arret = False
        self._base.reveil = self.reveiller
        self._tache = asyncio.create_task(self._tourner())

    async def arreter(self) -> None:
        """Arrête les ouvriers, après leur avoir laissé un moment pour finir.

        Un e-mail parti juste avant repartirait sinon au prochain démarrage. Un travail plus long
        est interrompu, et recommence alors.
        """
        if self._tache is None:
            return
        self._base.reveil = None
        self._arret = True
        self._tache.cancel()
        taches = [self._tache, *self._en_service]
        _, restent = await asyncio.wait(taches, timeout=PATIENCE)
        for tache in restent:
            tache.cancel()
        await asyncio.gather(*taches, return_exceptions=True)

    async def tout_faire(self) -> int:
        """Passe chez tous les clients et fait ce qui est à faire, l'un après l'autre.

        Pour les tests : l'application, elle, laisse tourner ses ouvriers.

        Returns:
            Le nombre d'essais faits.
        """
        faits = 0
        for client in await self._clients():
            await self._preparer(client)
            await self._installer(client)
            while await self._en_faire_un(client):
                faits += 1
        return faits

    async def _tourner(self) -> None:
        """Regarde la file, envoie des ouvriers, attend, et recommence."""
        boucle = asyncio.get_running_loop()
        balayer_a = boucle.time()
        while True:
            self._reveil.clear()
            try:
                if boucle.time() >= balayer_a:
                    for client in await self._clients():
                        if await self._accueillir(client):
                            self._envoyer(client, [])
                    balayer_a = boucle.time() + BALAYAGE
                for client, reveils in (await self._lire_les_reveils()).items():
                    # Ajouté depuis le dernier passage : son premier travail régulier est peut-être
                    # pour bientôt.
                    if client in self._accueillis or await self._accueillir(client):
                        self._envoyer(client, reveils)
            except BaseIndisponibleError:
                # La base le dit déjà elle-même au journal. À son retour, tout est à revoir.
                balayer_a = boucle.time()
            except Exception as erreur:
                # Rien ne doit les arrêter : plus aucun travail ne se ferait, sans que ça se voie.
                journal.warning("✗ Travaux de fond : %r", erreur)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(RYTHME):
                    await self._reveil.wait()

    async def _accueillir(self, client: UUID) -> bool:
        """Prépare la file d'un client. Ce qui échoue chez lui n'arrête rien chez les autres.

        Args:
            client: Le client.

        Returns:
            Faux si ses données sont en train d'être remises : ses réveils restent, et le prochain
            regard revient.

        Raises:
            BaseIndisponibleError: La base s'est arrêtée.
        """
        try:
            await self._preparer(client)
        except ClientFermeError:
            return False
        except BaseIndisponibleError:
            raise
        except Exception:
            journal.exception("✗ Travaux de fond : ceux qui reviennent, chez le client %s", client)
        try:
            await self._installer(client)
        except ClientFermeError:
            return False
        except BaseIndisponibleError:
            raise
        except Exception:
            # À part : ses travaux se font même s'il lui manque un rôle.
            journal.exception("✗ Ce que l'application prépare, chez le client %s", client)
        self._accueillis.add(client)
        return True

    async def _installer(self, client: UUID) -> None:
        """Prépare chez un client ce que l'application lui donne au départ.

        Args:
            client: Le client.
        """
        if self._accueil is not None:
            async with self._base.session(client) as session:
                await self._accueil(session)

    async def _clients(self) -> Sequence[UUID]:
        """Donne tous les clients actifs.

        Returns:
            Leurs identifiants.
        """
        async with self._base.session(_PERSONNE) as session:
            return (await session.scalars(_CLIENTS)).all()

    async def _lire_les_reveils(self) -> dict[UUID, list[int]]:
        """Dit chez qui un travail est peut-être à faire.

        Returns:
            Les réveils échus, par client.
        """
        chez: dict[UUID, list[int]] = {}
        async with self._base.session(_PERSONNE) as session:
            for reveil, client in await session.execute(
                _REVEILS, {"jusqu_a": horloge.maintenant()}
            ):
                chez.setdefault(client, []).append(reveil)
        return chez

    def _envoyer(self, client: UUID, reveils: list[int]) -> None:
        """Envoie un ouvrier chez un client, s'il n'y en a pas déjà assez.

        Args:
            client: Le client.
            reveils: Réveils à retirer quand il n'y a plus rien à faire.
        """
        if self._chez[client] >= PAR_CLIENT:
            return
        self._chez[client] += 1
        tache = asyncio.create_task(self._servir(client, reveils))
        self._en_service.add(tache)
        tache.add_done_callback(self._en_service.discard)

    async def _servir(self, client: UUID, reveils: list[int]) -> None:
        """Fait les travaux d'un client jusqu'au dernier.

        Args:
            client: Le client.
            reveils: Réveils lus avant de venir. Un travail ajouté depuis en a un autre.
        """
        try:
            while True:
                # Rendue entre deux travaux : les clients qui attendent passent à leur tour.
                async with self._places:
                    if self._arret:
                        return
                    if not await self._en_faire_un(client):
                        break
            # Un travail en cours ailleurs garde les siens : la copie qui le fait peut s'arrêter, et
            # quelqu'un doit revenir voir.
            if reveils and not await self._en_cours(client):
                async with self._base.session(_PERSONNE) as session:
                    await session.execute(_VUS, {"reveils": reveils})
        except BaseIndisponibleError:
            # La base manque, ou ses données sont en train d'être remises. Les réveils restent.
            pass
        except Exception as erreur:
            journal.warning("✗ Travaux de fond : %r", erreur)
        finally:
            self._chez[client] -= 1
            if not self._chez[client]:
                del self._chez[client]

    async def _en_cours(self, client: UUID) -> bool:
        """Dit si un travail se fait en ce moment chez un client, ou a été interrompu.

        Args:
            client: Le client.

        Returns:
            Vrai s'il y en a un.
        """
        voulu = sa.select(LigneDeTravail.id).where(
            LigneDeTravail.etat == Etat.ATTENTE, LigneDeTravail.commence_le.is_not(None)
        )
        async with self._base.session(client) as session:
            return await session.scalar(voulu.limit(1)) is not None

    async def _en_faire_un(self, client: UUID) -> bool:
        """Fait un travail d'un client.

        Args:
            client: Le client.

        Returns:
            Faux s'il n'y en a plus à faire maintenant, ou si le client vient d'être suspendu.
        """
        maintenant = horloge.maintenant()
        async with self._base.session(client) as session:
            if not await session.scalar(_ACTIF, {"client": client}):
                return False
            ligne = await session.scalar(
                sa.select(LigneDeTravail)
                .where(
                    LigneDeTravail.etat == Etat.ATTENTE,
                    LigneDeTravail.a_faire_le <= maintenant,
                    sa.or_(
                        LigneDeTravail.commence_le.is_(None),
                        LigneDeTravail.commence_le <= maintenant - REPRISE,
                    ),
                )
                .order_by(LigneDeTravail.a_faire_le, LigneDeTravail.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if ligne is None:
                return False
            pris = self._prendre(ligne)
            travail = self.connus.get(ligne.genre)
            if ligne.etat == Etat.ECHEC and travail is not None:
                await self._apres_un_echec(session, ligne, travail)
        if pris is not None:
            await self._essayer(client, pris)
        return True

    def _prendre(self, ligne: LigneDeTravail) -> _Pris | None:
        """Compte un essai de plus, ou dit pourquoi il n'y en aura pas.

        Args:
            ligne: Le travail, verrouillé.

        Returns:
            L'essai à faire. None si le travail ne se fait pas : son état le dit.
        """
        maintenant = horloge.maintenant()
        travail = self.connus.get(ligne.genre)
        if travail is None:
            _finir(ligne, Etat.ECHEC, INCONNU)
            return None
        if ligne.essais >= travail.essais:
            _finir(ligne, Etat.ECHEC, ligne.erreur or INTERROMPU)
            return None
        # Un essai interrompu se compte depuis son début. Après un échec, la date a été repoussée.
        attendu = ligne.commence_le or ligne.a_faire_le
        if maintenant - attendu > travail.perime and not ligne.regulier:
            ligne.etat, ligne.commence_le = Etat.RETARD, None
            return None
        ligne.essais += 1
        ligne.commence_le = maintenant
        return _Pris(ligne.id, ligne.essais, travail)

    async def _essayer(self, client: UUID, pris: _Pris) -> None:
        """Fait un essai, et note comment il finit.

        Args:
            client: Le client.
            pris: L'essai.

        Raises:
            BaseIndisponibleError: La base s'est arrêtée, ou le client a été fermé. L'essai
                recommencera.
        """
        delai, definitif = asyncio.timeout(pris.travail.duree.total_seconds()), False
        try:
            async with delai, self._base.session(client) as session:
                await self._faire(session, pris)
        except BaseIndisponibleError:
            raise
        except TravailRefuseError as refus:
            # La phrase va à la page « Travaux ». Elle peut citer ce qu'un service a répondu.
            raison, definitif = masquer(str(refus)), refus.definitif
        except ServiceNonRegleError as manque:
            # Recommencer sert : quelqu'un peut donner le code entre deux essais.
            raison = str(manque)
        except Exception as erreur:
            if isinstance(erreur, TimeoutError) and delai.expired():
                raison = TROP_LONG
            else:
                # Le texte de l'erreur peut contenir une saisie : il va au journal, jamais à la
                # page. Un service qui ne répond pas lève aussi « TimeoutError » : il vient ici.
                journal.exception("✗ Travail « %s » : essai %d", pris.travail.nom, pris.essai)
                raison = IMPREVU.format(nom=type(erreur).__name__)
        else:
            return
        async with self._base.session(client) as session:
            ligne = await _retrouver(session, pris)
            if ligne is not None:
                await self._remettre(session, ligne, pris, raison, definitif=definitif)

    async def _faire(self, session: AsyncSession, pris: _Pris) -> None:
        """Fait le travail et note sa fin, dans la même transaction.

        Args:
            session: Session chez le client.
            pris: L'essai.

        Raises:
            TravailRefuseError: Une autre version de l'application a écrit ses données autrement.
        """
        ligne = await _retrouver(session, pris)
        if ligne is None:
            return
        try:
            donnees = pris.travail.forme.model_validate(ligne.donnees)
        except ValidationError as ecart:
            raise TravailRefuseError(ILLISIBLE) from ecart
        if ligne.lance_par is not None:
            # Le journal dit ainsi qui l'a demandé. L'application agit pourtant pour elle-même :
            # les limites de cette personne ne sont pas celles du travail.
            await agir_pour(session, ligne.lance_par)
        # Les requêtes d'une page s'arrêtent à 30 secondes. Ici, c'est la durée du travail qui
        # compte.
        delai = f"{int(pris.travail.duree.total_seconds() * 1000)}ms"
        await session.execute(_LAISSER, {"delai": delai})
        async with sans_limite(session):
            await pris.travail.faire(session, donnees)
        _finir(ligne, Etat.FINI, None)
        if not self._garder:
            ligne.donnees = {}
        await self._prevoir(session, pris.travail, ligne.a_faire_le)

    async def _remettre(
        self,
        session: AsyncSession,
        ligne: LigneDeTravail,
        pris: _Pris,
        raison: str,
        *,
        definitif: bool,
    ) -> None:
        """Prévoit un autre essai, ou arrête là.

        Args:
            session: Session chez le client.
            ligne: Le travail, verrouillé.
            pris: L'essai qui vient d'échouer.
            raison: Pourquoi, en une phrase à montrer.
            definitif: Vrai si recommencer ne changerait rien.
        """
        if definitif or pris.essai >= pris.travail.essais:
            _finir(ligne, Etat.ECHEC, raison)
            await self._apres_un_echec(session, ligne, pris.travail)
            return
        ligne.erreur, ligne.commence_le = raison, None
        delai = DELAIS[min(pris.essai, len(DELAIS)) - 1]
        maintenant = horloge.maintenant()
        ligne.a_faire_le = maintenant + delai
        if isinstance(pris.travail.chaque, Minutes) and _est_un_tour(ligne, pris.travail):
            # Attendre six heures ferait sauter des dizaines de tours : il reprend au prochain.
            tour = pris.travail.chaque.suivant(maintenant, self._fuseau)
            ligne.a_faire_le = min(ligne.a_faire_le, tour)

    async def _apres_un_echec(
        self, session: AsyncSession, ligne: LigneDeTravail, travail: Travail[Any]
    ) -> None:
        """Prévoit la fois suivante d'un travail régulier qui vient d'échouer pour de bon.

        Args:
            session: Session chez le client.
            ligne: Le travail, verrouillé.
            travail: Sa déclaration.
        """
        if isinstance(travail.chaque, Minutes) and _est_un_tour(ligne, travail):
            # Une nuit de panne en laisserait des dizaines, tous à décider : le dernier suffit. Ce
            # que le code a lancé avec ses propres données reste : aucun tour ne le refera.
            await session.execute(
                sa.delete(LigneDeTravail).where(
                    LigneDeTravail.genre == ligne.genre,
                    LigneDeTravail.donnees == ligne.donnees,
                    LigneDeTravail.etat == Etat.ECHEC,
                    LigneDeTravail.id != ligne.id,
                )
            )
        # Celui de demain a peut-être sa chance.
        await self._prevoir(session, travail, ligne.a_faire_le)

    async def _preparer(self, client: UUID) -> None:
        """Prévoit les travaux réguliers d'un client, et efface les anciens.

        Args:
            client: Le client.
        """
        maintenant = horloge.maintenant()
        reguliers = [travail.nom for travail in self.connus.values() if travail.chaque]
        frequents = [
            travail.nom for travail in self.connus.values() if isinstance(travail.chaque, Minutes)
        ]
        async with self._base.session(client) as session:
            for etat, garde in GARDE.items():
                await session.execute(
                    sa.delete(LigneDeTravail).where(
                        LigneDeTravail.etat == etat, LigneDeTravail.fini_le < maintenant - garde
                    )
                )
            await session.execute(
                sa.delete(LigneDeTravail).where(
                    LigneDeTravail.genre.in_(frequents),
                    LigneDeTravail.regulier,
                    LigneDeTravail.etat == Etat.FINI,
                    LigneDeTravail.fini_le < maintenant - GARDE_FREQUENT,
                )
            )
            # Le code ne le demande plus : il n'a pas échoué, il n'a plus lieu d'être. Une copie
            # d'avant le fait peut-être encore : elle finira sans que celle-ci l'attende.
            retires = (
                sa.select(LigneDeTravail.id)
                .where(
                    LigneDeTravail.regulier,
                    LigneDeTravail.etat == Etat.ATTENTE,
                    LigneDeTravail.genre.not_in(reguliers),
                )
                .with_for_update(skip_locked=True)
            )
            await session.execute(sa.delete(LigneDeTravail).where(LigneDeTravail.id.in_(retires)))
            for nom in reguliers:
                await self._prevoir(session, self.connus[nom], maintenant)

    async def _prevoir(
        self, session: AsyncSession, travail: Travail[Any], derniere: datetime
    ) -> None:
        """Met la prochaine fois d'un travail régulier dans la file, ou la corrige.

        Args:
            session: Session chez le client.
            travail: Le travail.
            derniere: Date de la fois qui vient de se faire. L'horloge du serveur a pu reculer
                depuis : la prochaine fois vient après elle, jamais le même matin.
        """
        if travail.chaque is None:
            return
        # La fin de celui-ci d'abord : deux fois en attente seraient refusées.
        await session.flush()
        maintenant = horloge.maintenant()
        suivant = travail.chaque.suivant(max(maintenant, derniere), self._fuseau)
        a_corriger = sa.and_(LigneDeTravail.essais == 0, LigneDeTravail.a_faire_le != suivant)
        if isinstance(travail.chaque, Minutes):
            # Revenait-il chaque jour avant cette version ? Son nouvel essai est peut-être dans six
            # heures.
            a_corriger |= sa.and_(
                LigneDeTravail.commence_le.is_(None), LigneDeTravail.a_faire_le > suivant
            )
        # Le fuseau du lieu ou le rythme ont pu changer. Une date déjà passée reste : ce travail
        # manqué est à faire.
        await session.execute(
            sa.update(LigneDeTravail)
            .where(
                LigneDeTravail.genre == travail.nom,
                LigneDeTravail.regulier,
                LigneDeTravail.etat == Etat.ATTENTE,
                LigneDeTravail.a_faire_le > maintenant,
                a_corriger,
            )
            .values(a_faire_le=suivant)
        )
        await session.execute(
            insert(LigneDeTravail)
            .values(
                genre=travail.nom,
                donnees=travail.forme().model_dump(mode="json"),
                etat=Etat.ATTENTE,
                regulier=True,
                a_faire_le=suivant,
                essais=0,
                lance_le=maintenant,
            )
            .on_conflict_do_nothing()
        )


async def _retrouver(session: AsyncSession, pris: _Pris) -> LigneDeTravail | None:
    """Verrouille un travail pris juste avant.

    Elle attend la ligne si elle est verrouillée, au lieu de la sauter comme celui qui cherche du
    travail. Un autre ouvrier peut la tenir un instant sans la prendre : PostgreSQL verrouille une
    ligne avant de voir qu'elle vient de changer, et garde ce verrou jusqu'à la fin de la
    transaction. Sautée, elle resterait « en cours » jusqu'à REPRISE sans que personne la fasse, et
    un essai serait perdu. Un travail vraiment repris ailleurs ne se fait pas attendre : son nombre
    d'essais a changé, et la recherche ne le trouve plus.

    Args:
        session: Session chez le client.
        pris: L'essai.

    Returns:
        Le travail, ou None si quelqu'un l'a abandonné ou repris entre-temps.
    """
    return await session.scalar(
        sa.select(LigneDeTravail)
        .where(
            LigneDeTravail.id == pris.id,
            LigneDeTravail.essais == pris.essai,
            LigneDeTravail.etat == Etat.ATTENTE,
        )
        .with_for_update()
    )


def _est_un_tour(ligne: LigneDeTravail, travail: Travail[Any]) -> bool:
    """Dit si un travail est un de ceux qui reviennent d'eux-mêmes, même relancé à la main.

    Args:
        ligne: Le travail.
        travail: Sa déclaration.

    Returns:
        Faux si le code l'a lancé avec ses propres données : aucun tour ne le remplacera.
    """
    return ligne.donnees == travail.forme().model_dump(mode="json")


def _finir(ligne: LigneDeTravail, etat: Etat, erreur: str | None) -> None:
    """Note la fin d'un travail.

    Args:
        ligne: Le travail, verrouillé.
        etat: Comment il finit.
        erreur: Pourquoi il a échoué. None s'il a réussi.
    """
    fin: datetime = horloge.maintenant()
    ligne.etat, ligne.erreur, ligne.fini_le = etat, erreur, fin
