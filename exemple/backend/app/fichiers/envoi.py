"""Envoi et lecture d'un fichier, pour les routes d'un module.

Example:
    ::

        @routeur.post("/fichiers/scan", status_code=201, dependencies=[droit(AJOUTER)])
        async def envoyer_le_scan(envoi: EnvoiDeFichier) -> FichierJoint:
            return await envoi.recevoir(depot.FICHIERS["scan"])

        @routeur.get(
            "/{id}/fichiers/scan/{fichier}", response_class=Response, dependencies=[droit(LIRE)]
        )
        async def ouvrir_le_scan(
            session: SessionDuClient, id: UUID, fichier: UUID, lecture: LectureDeFichier
        ) -> Response:
            if await public.trouver(session, id) is None:
                raise HTTPException(404, ABSENT)
            return await lecture.rendre(depot.FichierDeFacture, "scan", id, fichier)
"""

import asyncio
import hashlib
import logging
import os
import time
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, cast
from urllib.parse import quote, unquote
from uuid import UUID, uuid7

import sqlalchemy as sa
from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect
from starlette.responses import Response

from app import horloge
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.corbeille import ouvrir_la_corbeille, que_rien_ne_designe
from app.base.portees import sans_limite
from app.comptes.acces import Moi
from app.contrats.commun import FichierJoint
from app.erreurs import ProblemeError
from app.fichiers import photo
from app.fichiers.antivirus import AntivirusMuetError, Controle, NonLuError, VirusError
from app.fichiers.champ import DECLARES, Champ, montrer
from app.fichiers.genres import PAR_MIME, PDF, FichierRefuseError, reconnaitre
from app.fichiers.menage import nettoyer
from app.fichiers.modeles import LigneFichier
from app.fichiers.rangement import (
    Attente,
    PlusDePlaceError,
    Rangement,
    RangementIndisponibleError,
)
from app.fichiers.tables import Joint
from app.reglages import Reglages
from app.securite import LIMITE, POLITIQUE_D_UN_PDF, Limite

journal = logging.getLogger("app")

SILENCE = 30
"""Secondes sans rien recevoir après lesquelles un envoi est abandonné. Un réseau lent n'est pas
gêné : seul un envoi à l'arrêt l'est."""

ENSEMBLE = 3
"""Envois en même temps, par personne."""

NON_ENREGISTRES = 200 * 1024 * 1024
"""Octets envoyés par une personne et pas encore enregistrés avec un élément, au plus. Sans cela, un
seul compte volé remplirait le disque."""

MENAGE = 3
"""Secondes de ménage au plus avant un envoi. La suite se fait au suivant."""

_MORCEAU = 1_048_576

# Une image ouverte à son adresse n'est pas une page de l'application : rien ne s'y charge, rien ne
# s'y exécute. « sandbox » lui retire aussi l'adresse de l'application.
_ISOLE = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; sandbox"

_en_cours: Counter[UUID] = Counter()


_SEUL = sa.text("select pg_advisory_xact_lock(hashtextextended(:cle, 0))")
"""Fait passer les envois d'un client l'un après l'autre, le temps d'écrire une ligne."""


class EspacePleinError(ProblemeError):
    """Les fichiers d'un client prennent toute la place qui lui est donnée : réponse 507."""

    def __init__(self, limite: int) -> None:
        """Prépare le refus.

        Args:
            limite: Sa limite, en octets.
        """
        super().__init__(
            507,
            f"L'espace de votre entreprise est plein ({_lisible(limite)}). "
            "Prévenez votre administrateur.",
        )


class TropGrandError(ProblemeError):
    """Un fichier dépasse la limite de son champ : réponse 413, qui la donne."""

    def __init__(self, champ: Champ, taille: int | None = None) -> None:
        """Prépare le refus.

        Args:
            champ: Champ pour lequel il est envoyé.
            taille: Sa taille, si elle est connue.
        """
        limite, faits = _lisible(champ.taille), _lisible(taille or 0)
        # « Il fait 20 Mo, la limite est de 20 Mo » n'aiderait personne.
        dit = "est trop grand" if taille is None or faits == limite else f"fait {faits}"
        super().__init__(413, f"Ce fichier {dit} : la limite est de {limite}.")


class ReceptionDeFichier:
    """L'envoi d'un fichier. Une route le reçoit par « EnvoiDeFichier »."""

    def __init__(self, requete: Request, session: AsyncSession, moi: Moi, nom: str) -> None:
        """Prépare la réception. Rien n'est encore lu.

        Args:
            requete: La demande, dont le corps est le fichier lui-même.
            session: Session de la base.
            moi: Session de la personne.
            nom: Nom annoncé.
        """
        self._requete = requete
        self._session = session
        self._client, self._compte = moi.tenant_id, moi.compte.id
        self._nom = nom

    async def recevoir(self, champ: Champ) -> FichierJoint:
        """Reçoit le fichier, le contrôle et le range.

        Il n'est à rien ni à personne tant qu'un élément ne le désigne pas, et s'efface alors seul
        un jour plus tard.

        Args:
            champ: Champ pour lequel il est envoyé.

        Returns:
            Le fichier. Son identifiant se donne au champ, en enregistrant l'élément.

        Raises:
            TropGrandError: Il est trop grand : réponse 413.
            EspacePleinError: Le client n'a plus de place : réponse 507.
            ProblemeError: Il est d'un genre refusé (415), l'envoi s'est arrêté (408), la personne
                en a trop en cours (429), le disque est presque plein (507), ou
                l'antivirus ou le dossier des fichiers manquent (503).
        """
        etat = self._requete.app.state
        attente = cast("Attente | None", etat.attente)
        rangement = cast("Rangement | None", etat.rangement)
        if attente is None or rangement is None:
            raise ProblemeError(503, "Cette installation n'a pas de dossier pour les fichiers.")
        annoncee = self._requete.headers.get("content-length", "")
        if annoncee.isdecimal() and int(annoncee) > champ.taille:
            raise TropGrandError(champ, int(annoncee))
        with compter(self._compte):
            # Rend la connexion avant chaque attente : un envoi peut durer dix minutes, et la base
            # n'en a qu'une quinzaine pour tout le monde.
            await self._session.commit()
            # D'abord : ce qui a vieilli ne doit pas faire refuser l'envoi.
            await self._nettoyer(rangement)
            await self._exiger_de_la_place(champ, int(annoncee) if annoncee.isdecimal() else 0)
            await self._session.commit()
            return montrer(await self._ranger(champ, attente, rangement))

    async def _ranger(self, champ: Champ, attente: Attente, rangement: Rangement) -> LigneFichier:
        """Écrit le fichier en attente, le contrôle, puis le met à sa place.

        Args:
            champ: Champ pour lequel il est envoyé.
            attente: Où il s'écrit d'abord.
            rangement: Où il va.

        Returns:
            Sa ligne, enregistrée.

        Raises:
            ProblemeError: Les mêmes que « recevoir ».
        """
        recu: Path | None = None
        try:
            recu = await asyncio.to_thread(attente.ouvrir, champ.taille)
            taille, empreinte = await self._ecrire(champ, recu)
            antivirus = cast("Controle", self._requete.app.state.antivirus)
            with _dire_les_refus(self._compte, self._client, champ.nom):
                async with antivirus.blocage(recu):
                    genre, nom = await asyncio.to_thread(reconnaitre, recu, self._nom, champ.genres)
                    await antivirus.controler(recu)
                    if await asyncio.to_thread(photo.nettoyer, recu, genre):
                        taille, empreinte = await asyncio.to_thread(_mesurer, recu)
            ligne = LigneFichier(
                id=uuid7(),
                champ=champ.nom,
                nom=nom,
                genre=genre.mime,
                taille=taille,
                empreinte=empreinte,
                envoye_par=self._compte,
                envoye_le=horloge.maintenant(),
            )
            await self._session.execute(_SEUL, {"cle": f"fichiers {self._client}"})
            await self._exiger_de_la_place(champ, taille)
            self._session.add(ligne)
            # La ligne avant le fichier : un arrêt entre les deux laisse une ligne que le ménage
            # efface, et jamais un fichier dont personne ne sait rien.
            await self._session.commit()
            try:
                await rangement.ranger(self._client, ligne.id, recu)
            except RangementIndisponibleError as panne:
                if not panne.incertain:
                    # Rien n'est gardé : elle prendrait de la place au client pour rien.
                    await self._session.execute(
                        sa.delete(LigneFichier).where(LigneFichier.id == ligne.id)
                    )
                    await self._session.commit()
                raise ProblemeError(503, expliquer(panne, "Ce fichier n'est pas gardé.")) from None
        except FichierRefuseError as refus:
            raise ProblemeError(415, str(refus)) from None
        except PlusDePlaceError:
            journal.error("✗ Fichier refusé : le disque est presque plein")
            raise ProblemeError(
                507, "Le serveur n'a presque plus de place. Prévenez l'administrateur."
            ) from None
        finally:
            if recu is not None:
                await asyncio.to_thread(attente.oublier, recu)
        return ligne

    async def _ecrire(self, champ: Champ, recu: Path) -> tuple[int, str]:
        """Écrit ce qui arrive, par morceaux : la mémoire ne grossit pas avec le fichier.

        Args:
            champ: Champ pour lequel il est envoyé.
            recu: Où écrire.

        Returns:
            Le nombre d'octets reçus, et leur empreinte.

        Raises:
            TropGrandError: Il est trop grand : réponse 413.
            ProblemeError: L'envoi s'est arrêté : réponse 408.
        """
        # Un peu plus que permis : c'est ici que le refus se dit, avec la limite du champ.
        cast("Limite", self._requete.scope[LIMITE]).octets = champ.taille + _MORCEAU
        taille, empreinte = 0, hashlib.sha256()
        flux = self._requete.stream()
        tampon = bytearray()
        with await asyncio.to_thread(open, recu, "xb", opener=_en_prive) as sortie:

            def vider(*, fini: bool = False) -> None:
                """Écrit le tampon, hors de la boucle de l'application.

                Args:
                    fini: Vrai pour s'assurer aussi que le disque a tout noté.
                """
                empreinte.update(tampon)
                sortie.write(tampon)
                if fini:
                    sortie.flush()
                    os.fsync(sortie.fileno())

            try:
                while True:
                    async with asyncio.timeout(SILENCE):
                        morceau = await anext(flux, None)
                    if morceau is None:
                        break
                    taille += len(morceau)
                    if taille > champ.taille:
                        raise TropGrandError(champ)
                    tampon += morceau
                    if len(tampon) >= _MORCEAU:
                        await asyncio.to_thread(vider)
                        tampon.clear()
            except TimeoutError, ClientDisconnect:
                raise ProblemeError(408, "L'envoi s'est arrêté en route. Recommencez.") from None
            await asyncio.to_thread(vider, fini=True)
        return taille, empreinte.hexdigest()

    async def _exiger_de_la_place(self, champ: Champ, taille: int) -> None:
        """Refuse un fichier qui dépasserait la place du client, ou celle de la personne.

        Demandé avant l'envoi, pour ne pas le faire attendre pour rien, puis après, sur sa vraie
        taille et sans qu'un autre envoi compte en même temps.

        Args:
            champ: Champ pour lequel il est envoyé.
            taille: Octets à ajouter. 0 si on ne le sait pas encore.

        Raises:
            EspacePleinError: Le client n'a plus de place : réponse 507.
            ProblemeError: La personne en a trop laissé sans les enregistrer : réponse 429.
        """
        await self._exiger_l_espace_du_client(taille)
        async with sans_limite(self._session), ouvrir_la_corbeille(self._session):
            laisses = await self._session.scalar(
                sa.select(sa.func.coalesce(sa.func.sum(LigneFichier.taille), 0)).where(
                    LigneFichier.envoye_par == self._compte,
                    *await que_rien_ne_designe(self._session, LigneFichier),
                )
            )
        # De quoi, au moins, remplir ce champ une fois.
        if int(laisses or 0) + taille > max(NON_ENREGISTRES, champ.taille * champ.nombre):
            raise ProblemeError(
                429,
                "Trop de fichiers envoyés sans être enregistrés. Enregistrez d'abord les éléments "
                "en cours, ou réessayez demain.",
            )

    async def _exiger_l_espace_du_client(self, taille: int) -> None:
        """Refuse un fichier qui ferait dépasser au client sa limite.

        C'est la sienne s'il en a une, réglée par « kora-wrapper tenant place », sinon celle de
        tous. Elle est relue à chaque envoi : la changer ne demande pas de redémarrer.

        Args:
            taille: Octets à ajouter. 0 si on ne le sait pas encore.

        Raises:
            EspacePleinError: Il n'a plus de place : réponse 507.
        """
        limite = await self._session.scalar(sa.select(sa.func.public.kora_place()))
        if limite is None:
            limite = cast("Reglages", self._requete.app.state.reglages).place_par_client
        if not limite:
            return
        pris = await self._session.scalar(sa.select(sa.func.sum(LigneFichier.taille)))
        if int(pris or 0) + max(taille, 1) > limite:
            raise EspacePleinError(limite)

    async def _nettoyer(self, rangement: Rangement) -> None:
        """Efface les fichiers du client qui ont vieilli. Un échec n'empêche pas l'envoi.

        Args:
            rangement: Où ils sont.
        """
        base = cast("Base", self._requete.app.state.base)
        fin = time.monotonic() + MENAGE
        try:
            while await nettoyer(base, rangement, self._client, fin=fin) and time.monotonic() < fin:
                pass
        except Exception as erreur:
            journal.warning("✗ Vieux fichiers non effacés : %r", erreur)


class OuvertureDeFichier:
    """La lecture d'un fichier. Une route la reçoit par « LectureDeFichier »."""

    def __init__(self, requete: Request, session: AsyncSession, moi: Moi) -> None:
        """Prépare la lecture.

        Args:
            requete: La demande reçue.
            session: Session de la base.
            moi: Session de la personne.
        """
        self._rangement = cast("Rangement | None", requete.app.state.rangement)
        self._session = session
        self._client = moi.tenant_id
        self._plage = requete.headers.get("range")

    async def rendre(
        self, table: type[Joint], champ: str, element: UUID, fichier: UUID
    ) -> Response:
        """Rend un fichier joint à un élément.

        Args:
            table: Table des fichiers du module.
            champ: Nom du champ dont la route parle. Un autre champ demande peut-être un droit.
            element: L'élément. La route s'est assurée que la personne a le droit de le voir :
                sans cela, tout fichier serait ouvert à tous.
            fichier: Identifiant du fichier.

        Returns:
            La réponse, qui porte le contenu.

        Raises:
            ProblemeError: Il n'est pas à cet élément, ou n'est plus sur le serveur : 404. Le
                stockage ne répond pas : 503.
        """
        ligne = await self._session.scalar(
            sa.select(LigneFichier)
            .join(table, table.fichier_id == LigneFichier.id)
            .where(table.element_id == element, table.champ == champ, LigneFichier.id == fichier)
        )
        if ligne is None or self._rangement is None:
            raise ProblemeError(404, "Il n'y a pas de fichier ici.")
        genre = PAR_MIME.get(ligne.genre)
        montrer_ici = genre is not None and genre.montrable
        entetes = {
            # Un genre qu'une version plus récente aurait rangé ne s'ouvre pas dans la page.
            "content-type": ligne.genre if genre else "application/octet-stream",
            "content-disposition": f"{'inline' if montrer_ici else 'attachment'}; "
            f"filename*=UTF-8''{quote(ligne.nom, safe='')}",
            "content-security-policy": POLITIQUE_D_UN_PDF if genre is PDF else _ISOLE,
            # Un droit retiré agit tout de suite, et un ordinateur partagé ne garde rien.
            "cache-control": "private, no-store",
        }
        # Rend la connexion avant d'attendre : un stockage qui traîne ne doit pas priver de la base
        # les autres pages.
        await self._session.commit()
        try:
            reponse = await self._rangement.rendre(self._client, ligne.id, entetes, self._plage)
        except RangementIndisponibleError as panne:
            raise ProblemeError(
                503, expliquer(panne, "Ce fichier ne s'ouvre pas pour le moment.")
            ) from None
        if reponse is None:
            journal.error("✗ Fichier %s absent du rangement, pour %s", ligne.id, ligne.champ)
            raise ProblemeError(
                404, "Ce fichier n'est plus sur le serveur. Prévenez l'administrateur."
            )
        return reponse


@contextmanager
def compter(compte: UUID) -> Generator[None]:
    """Compte un envoi parmi ceux d'une personne, le temps d'un bloc.

    Une route qui lit elle-même un fichier s'en sert aussi : une personne n'en garde ainsi que
    quelques-uns en mémoire.

    Args:
        compte: Compte de qui envoie.

    Yields:
        Rien.

    Raises:
        ProblemeError: Elle en a déjà trop en cours : réponse 429.
    """
    if _en_cours[compte] >= ENSEMBLE:
        raise ProblemeError(429, "Attendez la fin de vos autres envois.")
    _en_cours[compte] += 1
    try:
        yield
    finally:
        _en_cours[compte] -= 1
        if not _en_cours[compte]:
            del _en_cours[compte]


@contextmanager
def _dire_les_refus(compte: UUID, client: UUID, pour: str) -> Generator[None]:
    """Change les refus de l'antivirus en réponses, et les note, le temps d'un bloc.

    Args:
        compte: Compte de qui envoie.
        client: Son client.
        pour: Ce que le fichier devait être.

    Yields:
        Rien.

    Raises:
        ProblemeError: Le fichier contient un virus ou n'a pas été lu en entier (415), ou
            l'antivirus ne répond pas (503).
    """
    try:
        yield
    except VirusError as virus:
        journal.warning(
            "✗ Virus refusé : %s, envoyé par le compte %s, client %s, pour %s",
            virus.nom,
            compte,
            client,
            pour,
        )
        raise ProblemeError(415, str(virus)) from None
    except NonLuError as refus:
        journal.warning("✗ Fichier refusé, pour %s : %s", pour, refus.cause)
        raise ProblemeError(415, str(refus)) from None
    except AntivirusMuetError as muet:
        journal.error("✗ Fichier refusé, faute d'antivirus : %s", muet)
        raise ProblemeError(
            503,
            "L'antivirus du serveur ne répond pas : aucun fichier n'est accepté sans lui. "
            "Prévenez l'administrateur.",
        ) from None


async def passer_a_l_antivirus(requete: Request, moi: Moi, contenu: bytes, pour: str) -> None:
    """Contrôle un petit fichier qui ne sera pas rangé parmi les fichiers joints.

    Sans effet si aucun module ne reçoit de fichiers : ce serveur n'a peut-être pas d'antivirus, et
    personne ne lui en a demandé. À réserver à un contenu que l'application refait à neuf, comme une
    icône, et ne garde jamais tel quel.

    Args:
        requete: La demande reçue.
        moi: Session de la personne.
        contenu: Le fichier, déjà limité en taille.
        pour: Ce qu'il doit être, pour le journal du serveur.

    Raises:
        ProblemeError: Il est refusé (415), l'antivirus ou le dossier d'attente manquent (503), ou
            le disque est presque plein (507).
    """
    attente = cast("Attente | None", requete.app.state.attente)
    if not DECLARES:
        return
    if attente is None:
        raise ProblemeError(503, "Cette installation n'a pas de dossier pour les fichiers.")
    antivirus = cast("Controle", requete.app.state.antivirus)
    recu: Path | None = None
    try:
        recu = await asyncio.to_thread(attente.ouvrir, len(contenu))
        await asyncio.to_thread(_poser, recu, contenu)
        with _dire_les_refus(moi.compte.id, moi.tenant_id, pour):
            async with antivirus.blocage(recu):
                await antivirus.controler(recu)
    except PlusDePlaceError:
        journal.error("✗ Fichier refusé : le disque est presque plein")
        raise ProblemeError(
            507, "Le serveur n'a presque plus de place. Prévenez l'administrateur."
        ) from None
    finally:
        if recu is not None:
            await asyncio.to_thread(attente.oublier, recu)


def _poser(recu: Path, contenu: bytes) -> None:
    """Écrit un fichier que seule l'application peut lire.

    Args:
        recu: Son emplacement, encore libre.
        contenu: Ce qu'il contient.
    """
    with open(recu, "xb", opener=_en_prive) as sortie:
        sortie.write(contenu)


def expliquer(panne: RangementIndisponibleError, suite: str) -> str:
    """Note une panne du stockage, et l'explique à la personne.

    Args:
        panne: Ce qui se passe, pour le journal seulement.
        suite: Ce que cela change pour la personne.

    Returns:
        Le texte de la réponse.
    """
    journal.error("✗ Le stockage des fichiers %s", panne)
    return (
        f"Le stockage des fichiers ne répond pas. {suite} Réessayez dans un instant ; si cela "
        "continue, prévenez l'administrateur."
    )


def _lisible(octets: int) -> str:
    """Écrit une taille pour une personne.

    Args:
        octets: La taille.

    Returns:
        La taille en Mo, en Go ou en To, avec un chiffre après la virgule s'il compte.
    """
    unites = ((1024**4, "To"), (1024**3, "Go"), (1024**2, "Mo"))
    unite, nom = next((u for u in unites if octets >= u[0]), unites[-1])
    return f"{octets / unite:.1f}".removesuffix(".0").replace(".", ",") + f" {nom}"


def _mesurer(recu: Path) -> tuple[int, str]:
    """Mesure un fichier que Kora vient de changer, et s'assure que le disque l'a noté.

    Args:
        recu: Le fichier.

    Returns:
        Sa taille et son empreinte.
    """
    with recu.open("r+b") as entree:
        os.fsync(entree.fileno())
        empreinte = hashlib.file_digest(entree, "sha256").hexdigest()
        return entree.tell(), empreinte


def _en_prive(chemin: str, drapeaux: int) -> int:
    """Crée un fichier que seul le compte de l'application peut lire.

    Args:
        chemin: Fichier à créer.
        drapeaux: Façon de l'ouvrir, donnée par « open ».

    Returns:
        Le numéro du fichier ouvert.
    """
    return os.open(chemin, drapeaux, 0o600)


async def _reception(
    requete: Request,
    session: SessionDuClient,
    moi: Moi,
    nom: Annotated[str, Header(alias="X-Nom-Du-Fichier", max_length=2_000)] = "",
) -> ReceptionDeFichier:
    """Prépare la réception d'un fichier.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Session de la personne.
        nom: Nom du fichier, codé comme dans une adresse : un en-tête n'admet pas les accents.

    Returns:
        La réception.
    """
    return ReceptionDeFichier(requete, session, moi, unquote(nom))


async def _ouverture(requete: Request, session: SessionDuClient, moi: Moi) -> OuvertureDeFichier:
    """Prépare la lecture d'un fichier.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        La lecture.
    """
    return OuvertureDeFichier(requete, session, moi)


EnvoiDeFichier = Annotated[ReceptionDeFichier, Depends(_reception)]
"""À mettre dans les arguments d'une route qui reçoit un fichier."""

LectureDeFichier = Annotated[OuvertureDeFichier, Depends(_ouverture)]
"""À mettre dans les arguments d'une route qui rend un fichier."""
