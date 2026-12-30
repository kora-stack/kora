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
import time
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
from app.base import duree
from app.base.connexion import (
    Base,
    BaseIndisponibleError,
    ClientFermeError,
    TravailArreteError,
    agir_pour,
)
from app.base.portees import sans_limite
from app.carnet import Carnet
from app.diagnostic import raconter
from app.lenteurs import LONG, raconter_les_recherches
from app.reglages import RACINE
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
OCCUPE = "Quelqu'un d'autre, ou un autre travail, changeait la même chose. Rien n'a été enregistré."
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
_A_RATE_AVANT = (
    sa.select(sa.literal(value=True))
    .where(
        LigneDeTravail.genre == sa.bindparam("genre"),
        LigneDeTravail.regulier,
        LigneDeTravail.etat == Etat.ECHEC,
        # Un jour de plus que la console ne regarde en arrière.
        LigneDeTravail.fini_le > sa.bindparam("depuis"),
    )
    .limit(1)
)
"""Dit si un travail régulier a échoué un jour d'avant, chez ce client."""
_LAISSER = sa.text("select set_config('statement_timeout', :delai, true)")

journal = logging.getLogger("app")


@dataclass(frozen=True, slots=True)
class _Pris:
    """Un travail dont un essai vient d'être compté.

    Attributes:
        id: Sa ligne.
        essai: Numéro de cet essai. Un autre ouvrier qui en compte un de plus rend celui-ci caduc.
        travail: Ce que c'est.
        regulier: Vrai s'il revient de lui-même.
    """

    id: UUID
    essai: int
    travail: Travail[Any]
    regulier: bool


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
        carnet: Carnet | None = None,
        plusieurs: bool = True,
        accueil: Callable[[AsyncSession], Awaitable[object]] | None = None,
    ) -> None:
        """Prépare les ouvriers, sans les lancer.

        Args:
            base: La base.
            travaux: Tous ceux que l'application sait faire.
            fuseau: Fuseau du lieu, pour ceux qui reviennent à heure fixe.
            garder: Vrai pour garder les données d'un travail fini, afin de les lire en développant.
                Sinon elles s'effacent avec lui : elles peuvent nommer une personne.
            carnet: Où noter ceux qui ratent ou qui durent, pour la console de diagnostic.
            plusieurs: Faux si l'application ne sert qu'un client : ses notes ne le nomment pas.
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
        self._carnet = carnet or Carnet(None)
        self._plusieurs = plusieurs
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
            remplaces: Sequence[UUID] = ()
            if ligne.etat == Etat.ECHEC and travail is not None:
                remplaces = await self._apres_un_echec(session, ligne, travail)
            # La ligne ne se lit plus une fois la session fermée.
            rate = None
            # En retard sans avoir échoué, il attend une décision, et la page « Travaux » le dit.
            if ligne.etat == Etat.ECHEC or (ligne.etat == Etat.RETARD and ligne.erreur):
                rate = (ligne.id, ligne.genre, ligne.essais, ligne.etat, ligne.regulier)
        if rate is not None:
            self._noter_l_arret(client, *rate, remplaces)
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
        return _Pris(ligne.id, ligne.essais, travail, ligne.regulier)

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
        mesure, depart = duree.compter(), time.perf_counter()
        imprevue: BaseException | None = None
        reprise = False
        try:
            async with delai, self._base.session(client) as session:
                reprise = await self._faire(session, pris)
        except BaseIndisponibleError:
            raise
        except TravailRefuseError as refus:
            # La phrase va à la page « Travaux ». Elle peut citer ce qu'un service a répondu.
            raison, definitif, genre = masquer(str(refus)), refus.definitif, "refus"
        except ServiceNonRegleError as manque:
            # Recommencer sert : quelqu'un peut donner le code entre deux essais.
            raison, genre = str(manque), "service"
        except Exception as erreur:
            if isinstance(erreur, TimeoutError) and delai.expired():
                # L'arrêt du délai dit où le travail attendait. L'erreur elle-même naît ici.
                raison, genre, imprevue = TROP_LONG, "trop_long", erreur.__cause__ or erreur
            else:
                # Le texte de l'erreur peut contenir une saisie : il va au journal, jamais à la
                # page. Un service qui ne répond pas lève aussi « TimeoutError » : il vient ici.
                journal.exception("✗ Travail « %s » : essai %d", pris.travail.nom, pris.essai)
                raison, genre = IMPREVU.format(nom=type(erreur).__name__), "imprevu"
                if isinstance(erreur, TravailArreteError) and erreur.occupe:
                    # Deux travaux qui se croisent : recommencer suffit, et personne n'a de faute.
                    raison = OCCUPE
                imprevue = erreur
        else:
            secondes = time.perf_counter() - depart
            self._noter(client, pris, mesure, secondes, reprise=reprise)
            return
        secondes, prochain = time.perf_counter() - depart, None
        remplaces: Sequence[UUID] = ()
        # Ranger l'échec ne fait plus partie de l'essai.
        mesure.arreter()
        async with self._base.session(client) as session:
            ligne = await _retrouver(session, pris)
            if ligne is not None:
                prochain, remplaces = await self._remettre(
                    session, ligne, pris, raison, definitif=definitif
                )
        self._noter(client, pris, mesure, secondes, genre, prochain, imprevue, remplaces)

    def _noter(
        self,
        client: UUID,
        pris: _Pris,
        mesure: duree.Mesure,
        secondes: float,
        raison: str = "",
        prochain: datetime | None = None,
        erreur: BaseException | None = None,
        remplaces: Sequence[UUID] = (),
        *,
        reprise: bool = False,
    ) -> None:
        """Note un essai raté, ou long, ou qui réussit après un échec. Rien ne lève.

        Args:
            client: Le client. Son nom court n'est pas connu ici : le wrapper le retrouve.
            pris: L'essai.
            mesure: Ce qu'il a demandé à la base.
            secondes: Sa durée.
            raison: « refus », « service », « trop_long » ou « imprevu ». Vide s'il a réussi. La
                phrase montrée au client n'y est pas : elle peut citer ce qu'un service a répondu.
            prochain: Date du prochain essai, s'il y en a un.
            erreur: Ce qui dit la ligne de code en cause.
            remplaces: Les échecs que celui-ci a remplacés dans la file.
            reprise: Vrai s'il réussit après un échec : la console ne le montre plus.
        """
        en_detail = self._carnet.detaille
        long = secondes >= LONG
        voulue = bool(raison) or long or reprise
        if not voulue and not en_detail:
            return
        try:
            note = self._commencer(
                client, pris.id, pris.travail.nom, pris.essai, raison, regulier=pris.regulier
            )
            note["duree_ms"] = round(secondes * 1000, 1)
            note["base_ms"] = round(mesure.secondes * 1000, 1)
            if prochain is not None:
                note["prochain"] = prochain.isoformat()
            note |= _dire_les_remplaces(remplaces)
            if erreur is not None:
                note |= raconter(erreur, RACINE)
            if raison == "trop_long":
                note["exception.type"] = TimeoutError.__name__
            if long or en_detail:
                note |= raconter_les_recherches(mesure, RACINE)
            (self._carnet.noter if voulue else self._carnet.detailler)(note)
        except Exception:
            journal.exception("✗ Le travail « %s » n'est pas noté", pris.travail.nom)

    def noter_le_renoncement(self, client: UUID, ligne: UUID, nom: str) -> None:
        """Note qu'un travail raté n'est plus à regarder : la console ne le montre plus.

        Une personne y a renoncé, ou le code ne le demande plus.

        Args:
            client: Le client.
            ligne: Le travail.
            nom: Son nom, dans le code.
        """
        self._carnet.noter(self._commencer(client, ligne, nom, 0, ""))

    def _noter_l_arret(
        self,
        client: UUID,
        ligne: UUID,
        nom: str,
        essais: int,
        etat: str,
        regulier: bool,
        remplaces: Sequence[UUID],
    ) -> None:
        """Note un travail qui ne se fera plus, sans nouvel essai.

        Args:
            client: Le client.
            ligne: Le travail.
            nom: Son nom, dans le code.
            essais: Essais déjà comptés.
            etat: En échec, ou en retard s'il est trop tard pour un autre essai.
            regulier: Vrai s'il revient de lui-même.
            remplaces: Les échecs que celui-ci a remplacés dans la file.
        """
        raison = "retard" if etat == Etat.RETARD else "interrompu"
        if nom not in self.connus:
            raison = "inconnu"
        note = self._commencer(client, ligne, nom, essais, raison, regulier=regulier)
        self._carnet.noter(note | _dire_les_remplaces(remplaces))

    def _commencer(
        self,
        client: UUID,
        ligne: UUID,
        nom: str,
        essai: int,
        raison: str,
        *,
        regulier: bool = False,
    ) -> dict[str, Any]:
        """Commence la note d'un travail, sans rien de ses données.

        Args:
            client: Le client.
            ligne: Le travail, dans la file.
            nom: Son nom, dans le code.
            essai: Numéro de l'essai.
            raison: Pourquoi il a raté, en un mot, ou un texte vide.
            regulier: Vrai s'il revient de lui-même : la réussite de demain efface cet échec.

        Returns:
            La note, à compléter.
        """
        travail = self.connus.get(nom)
        return {
            "sorte": "travail",
            "travail": nom,
            "titre": travail.titre if travail else "",
            "travail.id": str(ligne),
            "client.id": str(client) if self._plusieurs else "",
            "essai": essai,
            "essais": travail.essais if travail else essai,
            "raison": raison,
            "regulier": regulier,
        }

    async def _faire(self, session: AsyncSession, pris: _Pris) -> bool:
        """Fait le travail et note sa fin, dans la même transaction.

        Args:
            session: Session chez le client.
            pris: L'essai.

        Returns:
            Vrai s'il réussit après un échec : le sien, ou celui d'un jour d'avant.

        Raises:
            TravailRefuseError: Une autre version de l'application a écrit ses données autrement.
        """
        ligne = await _retrouver(session, pris)
        if ligne is None:
            return False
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
        # Relancé à la main, il repart au premier essai.
        reprise = pris.essai > 1 or ligne.decide_par is not None
        if not reprise and ligne.regulier:
            avant = {"genre": ligne.genre, "depuis": horloge.maintenant() - timedelta(days=8)}
            reprise = bool(await session.scalar(_A_RATE_AVANT, avant))
        return reprise

    async def _remettre(
        self,
        session: AsyncSession,
        ligne: LigneDeTravail,
        pris: _Pris,
        raison: str,
        *,
        definitif: bool,
    ) -> tuple[datetime | None, Sequence[UUID]]:
        """Prévoit un autre essai, ou arrête là.

        Args:
            session: Session chez le client.
            ligne: Le travail, verrouillé.
            pris: L'essai qui vient d'échouer.
            raison: Pourquoi, en une phrase à montrer.
            definitif: Vrai si recommencer ne changerait rien.

        Returns:
            La date du prochain essai, ou None s'il n'y en aura pas, et les échecs que celui-ci a
            remplacés.
        """
        if definitif or pris.essai >= pris.travail.essais:
            _finir(ligne, Etat.ECHEC, raison)
            return None, await self._apres_un_echec(session, ligne, pris.travail)
        ligne.erreur, ligne.commence_le = raison, None
        delai = DELAIS[min(pris.essai, len(DELAIS)) - 1]
        maintenant = horloge.maintenant()
        ligne.a_faire_le = maintenant + delai
        if isinstance(pris.travail.chaque, Minutes) and _est_un_tour(ligne, pris.travail):
            # Attendre six heures ferait sauter des dizaines de tours : il reprend au prochain.
            tour = pris.travail.chaque.suivant(maintenant, self._fuseau)
            ligne.a_faire_le = min(ligne.a_faire_le, tour)
        return ligne.a_faire_le, ()

    async def _apres_un_echec(
        self, session: AsyncSession, ligne: LigneDeTravail, travail: Travail[Any]
    ) -> Sequence[UUID]:
        """Prévoit la fois suivante d'un travail régulier qui vient d'échouer pour de bon.

        Args:
            session: Session chez le client.
            ligne: Le travail, verrouillé.
            travail: Sa déclaration.

        Returns:
            Les échecs que celui-ci remplace. Sa note doit les dire : la console les montrerait
            sinon une semaine, alors que la page « Travaux » ne les a plus.
        """
        remplaces: Sequence[UUID] = ()
        if isinstance(travail.chaque, Minutes) and _est_un_tour(ligne, travail):
            # Une nuit de panne en laisserait des dizaines, tous à décider : le dernier suffit. Ce
            # que le code a lancé avec ses propres données reste : aucun tour ne le refera.
            retires = await session.scalars(
                sa.delete(LigneDeTravail)
                .where(
                    LigneDeTravail.genre == ligne.genre,
                    LigneDeTravail.donnees == ligne.donnees,
                    LigneDeTravail.etat == Etat.ECHEC,
                    LigneDeTravail.id != ligne.id,
                )
                .returning(LigneDeTravail.id)
            )
            remplaces = retires.all()
        # Celui de demain a peut-être sa chance.
        await self._prevoir(session, travail, ligne.a_faire_le)
        return remplaces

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
            partis = await session.execute(
                sa.delete(LigneDeTravail)
                .where(LigneDeTravail.id.in_(retires))
                .returning(LigneDeTravail.id, LigneDeTravail.genre, LigneDeTravail.erreur)
            )
            # Celui qui attendait un autre essai est dans la console : il n'aura pas lieu.
            rates = [(ligne, nom) for ligne, nom, erreur in partis if erreur is not None]
            for nom in reguliers:
                await self._prevoir(session, self.connus[nom], maintenant)
        for rate in rates:
            self.noter_le_renoncement(client, *rate)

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


def _dire_les_remplaces(remplaces: Sequence[UUID]) -> dict[str, Any]:
    """Écrit dans une note les échecs que celui-ci remplace.

    Args:
        remplaces: Leurs identifiants.

    Returns:
        De quoi compléter la note. Rien s'il n'en remplace aucun.
    """
    return {"travail.remplace": [str(remplace) for remplace in remplaces]} if remplaces else {}


def _finir(ligne: LigneDeTravail, etat: Etat, erreur: str | None) -> None:
    """Note la fin d'un travail.

    Args:
        ligne: Le travail, verrouillé.
        etat: Comment il finit.
        erreur: Pourquoi il a échoué. None s'il a réussi.
    """
    fin: datetime = horloge.maintenant()
    ligne.etat, ligne.erreur, ligne.fini_le = etat, erreur, fin
