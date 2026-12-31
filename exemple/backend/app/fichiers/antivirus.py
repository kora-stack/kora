"""Contrôle d'un fichier reçu par l'antivirus du serveur, avant de le ranger.

ClamAV sous Linux, par sa porte locale ; sous Windows, l'antivirus que Windows a choisi, Defender ou
un autre. Ou, au choix de l'administrateur, celui qui surveille déjà le disque du serveur, comme
Kaspersky sous Linux. Kora n'en installe aucun.

Un antivirus muet, sans signatures ou coupé ne doit pas passer pour « aucun virus ». L'application
lui présente donc régulièrement un faux virus fait pour cela, EICAR : tant qu'il ne le voit pas,
elle ne le croit pas. De même, ClamAV répond d'ordinaire « aucun virus » de ce qu'il n'a pas lu en
entier : tant qu'il n'est pas réglé pour le dire, elle ne le croit pas non plus. Un classeur de
quelques Ko suffirait sinon à cacher un virus derrière beaucoup de vide.

« Veille » écrit son état pour l'administrateur, à qui « kora-wrapper doctor » le montre.
"""

import asyncio
import contextlib
import ctypes
import errno
import io
import json
import logging
import socket
import struct
import sys
import time
import zipfile
from collections.abc import AsyncGenerator, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import BinaryIO, Protocol, override
from uuid import uuid4

from app.fichiers.champ import DECLARES
from app.fichiers.genres import FichierRefuseError
from app.reglages import Antivirus as Choix
from app.secours.fichiers import insister

journal = logging.getLogger("app")

PORTES = (
    "/run/clamav/clamd.ctl",
    "/run/clamav/clamd.sock",
    "/run/clamd.scan/clamd.sock",
)
"""Portes de ClamAV : Debian et Ubuntu, Arch et Alpine, puis Red Hat et Fedora."""

FAUX_VIRUS = b"".join(
    (b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$", b"EICAR-STANDARD-ANTIVIRUS", b"-TEST-FILE!$H+H*")
)
"""Coupé en morceaux : l'antivirus d'un poste effacerait sinon ce fichier. « join », et non « + » :
Python réunirait les morceaux dans le fichier compilé, le seul qui soit livré."""

CONFIANCE = 600
"""Secondes pendant lesquelles un essai réussi suffit."""

CONFIANCE_SYSTEME = 3_600
"""La même chose pour l'antivirus qui surveille le disque. Chaque essai fait paraître une alerte
chez son administrateur : un par heure au plus, et seulement quand un fichier arrive."""

RYTHME_SYSTEME = 86_400
"""Secondes entre deux essais de la veille pour ce même antivirus, si aucun fichier n'arrive."""

REGARDS = (1, 2)
"""Secondes avant chaque nouveau regard sur un faux virus que cet antivirus n'a pas bloqué. Il l'a
peut-être vu, mais trop tard. Peu de regards, car chacun peut faire paraître une alerte."""

RELANCE = 60
"""Secondes entre deux essais de la veille, tant que l'antivirus ne répond pas."""

RELANCE_SYSTEME = 600
"""La même durée pour l'antivirus qui surveille déjà le serveur."""

RETENU = 5
"""Secondes pendant lesquelles un essai raté vaut pour les envois suivants. Ils ne font pas la queue
pour apprendre tour à tour la même panne."""

RETENU_SYSTEME = 60
"""La même durée pour l'antivirus qui surveille déjà le serveur."""

ESSAI = 30
"""Secondes laissées à cet antivirus pour bloquer un faux virus. Figé, il ne rend jamais la main."""

ETAT = "antivirus.json"
"""Fichier où la veille écrit, dans le dossier de l'application. « kora-wrapper » le lit
(internal/antivirus, dans Kora Stack)."""

LIMITE = 150
"""Secondes laissées à l'antivirus. ClamAV abandonne lui-même un fichier après 120, et ne le dit que
s'il est réglé pour (voir « signale_ses_limites »)."""

SIGNATURES = Path("/var/lib/clamav")
"""Où ClamAV range ses signatures, sur tous les systèmes connus."""

_TROP_GRAND = "ce fichier dépasse sans doute « StreamMaxLength », dans clamd.conf"
_RIEN_NE_BLOQUE = (
    "rien ne bloque un faux virus dans {dossier} : ce serveur n'a pas d'antivirus, sa protection "
    "en temps réel est coupée, ou elle ne regarde pas ce dossier"
)
_TROP_TARD = (
    "l'antivirus de ce serveur voit un virus, mais laisse le temps de l'ouvrir ; réglez-le pour "
    "qu'il contrôle un fichier avant son ouverture"
)
_LIMITES_MUETTES = (
    "ClamAV répond « aucun virus » de ce qu'il ne lit pas en entier ; réglez les quatre lignes de "
    "clamd.conf que donne le manuel"
)
_MORCEAU = 1_048_576
_VIDE = 26 * _MORCEAU
"""Un peu plus que ce que ClamAV lit d'un fichier avec ses réglages d'origine."""
_VIRUS_SELON_WINDOWS = 0x4000
"""Résultat à partir duquel Windows arrête un contenu : refusé par l'administrateur, puis virus."""
_WINDOWS_A_VU_UN_VIRUS = (225, 226)
_WINDOWS_DIT_OCCUPE = (32, 33)
"""Un autre programme tient le fichier. Python dit « accès refusé », comme pour un blocage."""
_SOUS_WINDOWS: bool = sys.platform == "win32"


class VirusError(FichierRefuseError):
    """L'antivirus a reconnu un virus. Le message est pour la personne."""

    def __init__(self, nom: str) -> None:
        """Prépare le refus.

        Args:
            nom: Nom du virus, donné par l'antivirus.
        """
        super().__init__(
            f"L'antivirus a trouvé un virus dans ce fichier ({nom}). Il n'est pas gardé."
        )
        self.nom = nom


class NonLuError(FichierRefuseError):
    """L'antivirus n'a pas lu tout le fichier : un virus peut y être.

    Le message est pour la personne, et « cause » pour l'administrateur.
    """

    def __init__(self, cause: str) -> None:
        """Prépare le refus.

        Args:
            cause: Ce qui l'en empêche, pour l'administrateur.
        """
        super().__init__(
            "L'antivirus du serveur ne peut pas lire ce fichier en entier : il est trop grand, ou "
            "contient trop de choses. Il n'est pas gardé."
        )
        self.cause = cause


class AntivirusMuetError(Exception):
    """L'antivirus manque ou ne répond pas : on ne sait rien du fichier. Le message dit pourquoi."""


class Moteur(Protocol):
    """Un antivirus.

    Attributes:
        nom: Son nom, pour une personne.
    """

    nom: str

    async def voit_un_virus(self) -> bool:
        """Lui montre un faux virus.

        Returns:
            Faux s'il ne le voit pas : ses signatures manquent.

        Raises:
            NonLuError: Il n'a pas tout lu.
            AntivirusMuetError: Il ne répond pas.
        """
        ...

    async def chercher(self, contenu: BinaryIO) -> str | None:
        """Cherche un virus.

        Args:
            contenu: Le contenu, lu depuis son début.

        Returns:
            Le nom du virus, ou None s'il n'y en a pas.

        Raises:
            NonLuError: Il n'a pas tout lu.
            AntivirusMuetError: Il ne répond pas.
        """
        ...

    async def signale_ses_limites(self) -> bool:
        """Demande s'il dit quand il ne lit pas un fichier en entier.

        Returns:
            Faux s'il répondrait « aucun virus » d'un fichier trop grand pour lui.

        Raises:
            AntivirusMuetError: Il ne répond pas.
        """
        ...


class _Fils:
    """Fils à part, pour attendre un antivirus qui se fige parfois sans rendre la main.

    Ceux de l'application servent à tout : quelques envois les bloqueraient, et elle avec.
    """

    def __init__(self) -> None:
        """Prépare quatre fils. Aucun n'est encore lancé."""
        self._executeur = ThreadPoolExecutor(4, "antivirus")

    async def faire[T](self, geste: Callable[[], T], nom: str, limite: float) -> T:
        """Fait un geste dans un de ces fils.

        Args:
            geste: Le geste, sans argument.
            nom: Nom de l'antivirus, pour une personne.
            limite: Secondes laissées.

        Returns:
            Ce que le geste rend.

        Raises:
            AntivirusMuetError: Le temps est passé. Le geste, lui, attend peut-être encore.
            TimeoutError: C'est le geste qui l'a levée.
        """
        attendu = asyncio.get_running_loop().run_in_executor(self._executeur, geste)
        minuteur = asyncio.timeout(limite)
        try:
            async with minuteur:
                return await attendu
        except TimeoutError:
            if not minuteur.expired():
                raise
            raise AntivirusMuetError(f"{nom} n'a pas répondu en {limite} secondes") from None


class ClamAV:
    """ClamAV, par la porte de son service « clamd »."""

    nom = "ClamAV"

    def __init__(self, adresse: str | None = None, portes: Sequence[str] = PORTES) -> None:
        """Prépare le contrôle. Rien n'est encore joint.

        Args:
            adresse: Sa porte : un fichier, ou « machine:port ». None pour la chercher.
            portes: Où la chercher.
        """
        self._adresse, self._portes = adresse, portes
        self.ici = adresse is None or _separer(adresse) is None
        """Vrai si sa porte est un fichier de cette machine."""

    async def voit_un_virus(self) -> bool:
        """Lui montre un faux virus.

        Returns:
            Faux s'il ne le voit pas.

        Raises:
            NonLuError: Il coupe en route.
            AntivirusMuetError: Il est absent ou arrêté.
        """
        return await self.chercher(io.BytesIO(FAUX_VIRUS)) is not None

    async def chercher(self, contenu: BinaryIO) -> str | None:
        """Cherche un virus.

        Args:
            contenu: Le contenu, lu depuis son début.

        Returns:
            Le nom du virus, ou None s'il n'y en a pas.

        Raises:
            NonLuError: Ce contenu dépasse une de ses limites.
            AntivirusMuetError: ClamAV est absent ou arrêté.
        """
        reponse = await self._demander(contenu)
        if reponse == "stream: OK":
            return None
        if reponse.endswith(" FOUND"):
            nom = reponse.removeprefix("stream: ").removesuffix(" FOUND")
            if nom.startswith("Heuristics.Limits.Exceeded"):
                raise NonLuError(f"limite de clamd.conf dépassée, {nom}")
            return nom
        if "size limit" in reponse:
            raise NonLuError(_TROP_GRAND)
        if not reponse:
            raise NonLuError(f"ClamAV a coupé en route : {_TROP_GRAND}")
        raise AntivirusMuetError(f"ClamAV : {reponse}")

    async def signale_ses_limites(self) -> bool:
        """Demande s'il dit quand il ne lit pas un fichier en entier, avec deux petites archives.

        La première est rangée dans vingt autres : il ne va pas si loin, et doit le dire
        (« AlertExceedsMax »). La seconde cache le faux virus derrière 26 Mo de vide : avec ses
        réglages d'origine, il coupe avant et ne le dit jamais (« MaxFileSize »).

        Returns:
            Faux s'il répondrait « aucun virus » d'un fichier trop grand pour lui.

        Raises:
            AntivirusMuetError: Il est absent ou arrêté.
        """
        gigogne, profonde = await asyncio.to_thread(archives_d_essai)
        try:
            await self.chercher(io.BytesIO(gigogne))
        except NonLuError:
            pass
        else:
            return False
        try:
            return await self.chercher(io.BytesIO(profonde)) is not None
        except NonLuError:
            return True

    async def _demander(self, contenu: BinaryIO) -> str:
        """Envoie un contenu à ClamAV.

        Args:
            contenu: Ce qu'il doit lire.

        Returns:
            Sa réponse.

        Raises:
            NonLuError: Il coupe en route, sans doute parce que c'est trop grand.
            AntivirusMuetError: Il est absent ou arrêté.
        """
        porte = self._adresse or await asyncio.to_thread(_premiere, self._portes)
        if porte is None:
            raise AntivirusMuetError("ClamAV n'est pas installé, ou son service est arrêté")
        try:
            async with asyncio.timeout(LIMITE):
                lecture, ecriture = await _joindre(porte)
                try:
                    await _envoyer(ecriture, contenu)
                    recu = await lecture.read(4_096)
                finally:
                    ecriture.close()
        except TimeoutError:
            raise AntivirusMuetError(f"ClamAV n'a pas répondu en {LIMITE} secondes") from None
        except ConnectionResetError, BrokenPipeError:
            # Il coupe sans lire la suite, et sa réponse se perd souvent.
            raise NonLuError(f"ClamAV a coupé en route : {_TROP_GRAND}") from None
        except (OSError, ValueError, OverflowError) as erreur:
            # Les deux derniers : une adresse mal écrite.
            raise AntivirusMuetError(f"ClamAV ne répond pas sur {porte} ({erreur})") from None
        return recu.rstrip(b"\0\n").decode("utf-8", "replace")


@cache
def archives_d_essai() -> tuple[bytes, bytes]:
    """Prépare ce que « signale_ses_limites » montre à ClamAV.

    Returns:
        Une archive rangée dans vingt autres, puis le faux virus derrière 26 Mo de vide, dans une
        archive elle-même rangée dans une autre. Chacune tient en quelques Ko.
    """
    gigogne = b"vide"
    for _ in range(20):
        gigogne = _archiver(gigogne)
    # Sans compression à l'intérieur : c'est cette archive-là qui doit être trop grande.
    dedans = io.BytesIO()
    with zipfile.ZipFile(dedans, "w") as archive:
        archive.writestr("vide", bytes(_VIDE))
        archive.writestr("essai", FAUX_VIRUS)
    return gigogne, _archiver(dedans.getvalue())


def _archiver(contenu: bytes) -> bytes:
    """Compresse un contenu.

    Args:
        contenu: Le contenu.

    Returns:
        Une archive zip, dont il est le seul fichier.
    """
    dehors = io.BytesIO()
    with zipfile.ZipFile(dehors, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("essai.zip", contenu)
    return dehors.getvalue()


def _premiere(portes: Sequence[str]) -> str | None:
    """Cherche la porte d'un service.

    Args:
        portes: Les chemins possibles.

    Returns:
        Le premier qui existe, ou None.
    """
    return next((porte for porte in portes if Path(porte).exists()), None)


def _separer(porte: str) -> tuple[str, int] | None:
    """Lit une adresse « machine:port ».

    Args:
        porte: L'adresse.

    Returns:
        La machine et le port, ou None si c'est un fichier.
    """
    machine, deux_points, port = porte.rpartition(":")
    return (machine.strip("[]"), int(port)) if deux_points and port.isdecimal() else None


class Prise(socket.socket):
    """Une connexion que l'on peut fermer même si l'autre bout l'a déjà coupée.

    Sous Windows, asyncio appelle « shutdown » avant de fermer. Quand ClamAV a coupé, cet appel
    échoue, et asyncio ne ferme alors plus rien : une erreur part dans le journal, et la connexion
    reste ouverte.
    """

    @override
    def shutdown(self, how: int, /) -> None:
        """Annonce la fin à l'autre bout, s'il est encore là.

        Args:
            how: Le sens à fermer, comme « socket.SHUT_RDWR ».
        """
        with contextlib.suppress(OSError):
            super().shutdown(how)


async def _joindre(porte: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Ouvre une porte.

    Args:
        porte: Un fichier, ou « machine:port ».

    Returns:
        De quoi lire et écrire.

    Raises:
        OSError: Personne n'y répond, ou cette adresse n'en est pas une.
    """
    if reseau := _separer(porte):
        return await _relier(*reseau)
    if sys.platform == "win32":
        raise OSError("sous Windows, donnez « machine:port »")
    return await asyncio.open_unix_connection(porte)


async def _relier(machine: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Ouvre une connexion par le réseau, qui se ferme bien même coupée : voir « Prise ».

    Args:
        machine: Son nom ou son adresse. Un nom peut en donner plusieurs : elles sont essayées
            l'une après l'autre.
        port: Son port.

    Returns:
        De quoi lire et écrire.

    Raises:
        OSError: Aucune de ses adresses ne répond.
    """
    boucle = asyncio.get_running_loop()
    refus = OSError(f"{machine} n'a pas d'adresse")
    for famille, genre, protocole, _, adresse in await boucle.getaddrinfo(
        machine, port, type=socket.SOCK_STREAM
    ):
        try:
            # Échoue déjà ici si le serveur n'a pas ce genre d'adresse, comme IPv6 coupé.
            prise = Prise(famille, genre, protocole)
        except OSError as erreur:
            refus = erreur
            continue
        try:
            prise.setblocking(False)
            await boucle.sock_connect(prise, adresse)
            return await asyncio.open_connection(sock=prise)
        except OSError as erreur:
            prise.close()
            refus = erreur
        except BaseException:
            # Abandonnée en route : personne d'autre ne la fermerait.
            prise.close()
            raise
    raise refus


async def _envoyer(ecriture: asyncio.StreamWriter, contenu: BinaryIO) -> None:
    """Écrit un contenu par morceaux, chacun précédé de sa taille.

    Args:
        ecriture: Où écrire.
        contenu: Le contenu.
    """
    ecriture.write(b"zINSTREAM\0")
    while morceau := await asyncio.to_thread(contenu.read, _MORCEAU):
        ecriture.write(struct.pack(">I", len(morceau)) + morceau)
        await ecriture.drain()
    ecriture.write(struct.pack(">I", 0))
    await ecriture.drain()


class Windows:
    """L'antivirus que Windows a choisi, par la porte qu'il ouvre aux applications (AMSI)."""

    nom = "l'antivirus de Windows"

    def __init__(self) -> None:
        """Prépare le contrôle. Rien n'est encore ouvert."""
        self._fils = _Fils()

    async def voit_un_virus(self) -> bool:
        """Lui montre un faux virus.

        Returns:
            Faux s'il ne le voit pas.

        Raises:
            AntivirusMuetError: Il est coupé ou absent.
        """
        return await self.chercher(io.BytesIO(FAUX_VIRUS)) is not None

    async def chercher(self, contenu: BinaryIO) -> str | None:
        """Cherche un virus.

        Args:
            contenu: Le contenu, lu depuis son début. Il tient en mémoire le temps du contrôle.

        Returns:
            Une façon de nommer le virus, que Windows ne donne pas. None s'il n'y en a pas.

        Raises:
            AntivirusMuetError: Il est coupé ou absent.
        """
        return await self._fils.faire(lambda: self._chercher(contenu), self.nom, LIMITE)

    async def signale_ses_limites(self) -> bool:
        """Dit s'il signale un fichier qu'il ne lit pas en entier.

        Returns:
            Vrai : Windows n'annonce aucune limite de taille pour cette porte.
        """
        return True

    def _chercher(self, contenu: BinaryIO) -> str | None:
        """Cherche un virus, en attendant la réponse.

        Args:
            contenu: Le contenu.

        Returns:
            Comme « chercher ».

        Raises:
            AntivirusMuetError: Il est coupé ou absent.
        """
        if sys.platform != "win32":
            raise AntivirusMuetError("ce serveur n'est pas sous Windows")
        else:
            octets = contenu.read()
            try:
                amsi = ctypes.WinDLL("amsi.dll")
            except OSError:
                raise AntivirusMuetError("ce Windows n'a pas de porte pour l'antivirus") from None
            contexte, resultat = ctypes.c_void_p(), ctypes.c_int()
            if echec := amsi.AmsiInitialize(ctypes.c_wchar_p("Kora"), ctypes.byref(contexte)):
                raise AntivirusMuetError(
                    f"l'antivirus de Windows ne s'ouvre pas ({echec & 0xFFFFFFFF:#x})"
                )
            try:
                echec = amsi.AmsiScanBuffer(
                    contexte,
                    octets,
                    ctypes.c_ulong(len(octets)),
                    ctypes.c_wchar_p("fichier"),
                    None,
                    ctypes.byref(resultat),
                )
            finally:
                amsi.AmsiUninitialize(contexte)
            if echec:
                raise AntivirusMuetError(
                    f"l'antivirus de Windows ne répond pas ({echec & 0xFFFFFFFF:#x}) ; "
                    "sa protection en temps réel est peut-être coupée"
                )
            return self.nom if resultat.value >= _VIRUS_SELON_WINDOWS else None


class Systeme:
    """L'antivirus qui surveille le disque du serveur, quelle que soit sa marque.

    Personne ne lui parle : il regarde chaque fichier quand on l'ouvre, et bloque celui qui a un
    virus. L'application vérifie qu'il est réveillé en posant un faux virus là où elle écrit ce
    qu'elle reçoit. Sous Linux, c'est la seule façon commune à tous les antivirus.
    """

    nom = "l'antivirus de ce serveur"

    def __init__(self, dossier: Path) -> None:
        """Prépare le contrôle.

        Args:
            dossier: Où l'application écrit les fichiers qu'elle reçoit.
        """
        self._dossier = dossier
        self._fils = _Fils()

    async def voit_un_virus(self) -> bool:
        """Pose un faux virus, puis essaie de l'ouvrir.

        Returns:
            Vrai s'il est bloqué ou effacé avant de s'ouvrir.

        Raises:
            AntivirusMuetError: Rien ne le bloque, ou trop tard, ou l'antivirus est figé, ou ce
                dossier ne s'écrit pas.
        """
        return await self._fils.faire(self._poser, self.nom, ESSAI)

    def _poser(self) -> bool:
        """Fait le travail de « voit_un_virus », en attendant le disque.

        Returns:
            Vrai.

        Raises:
            AntivirusMuetError: Comme « voit_un_virus ».
        """
        essai = self._dossier / f"essai-antivirus-{uuid4().hex}"
        try:
            self._dossier.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Un contenu sain d'abord : un dossier fermé à l'application passerait pour un blocage.
            essai.write_bytes(b"sain")
            _patienter(essai.read_bytes)
            if not _reste_lisible(essai, poser=True):
                return True
            tard = self._attendre(essai)
        except OSError as erreur:
            raise AntivirusMuetError(f"le faux virus ne s'écrit pas ({erreur})") from None
        finally:
            with contextlib.suppress(OSError):
                essai.unlink(missing_ok=True)
        raise AntivirusMuetError(
            _TROP_TARD if tard else _RIEN_NE_BLOQUE.format(dossier=self._dossier)
        )

    @staticmethod
    def _attendre(essai: Path) -> bool:
        """Regarde si l'antivirus finit par voir le faux virus.

        Args:
            essai: Le faux virus.

        Returns:
            Vrai s'il est bloqué au bout d'un moment.
        """
        for delai in REGARDS:
            time.sleep(delai)
            if not _reste_lisible(essai):
                return True
        return False

    async def chercher(self, contenu: BinaryIO) -> str | None:
        """Lit tout le contenu : s'il avait un virus, il ne se serait pas ouvert.

        Args:
            contenu: Le fichier ouvert.

        Returns:
            None. Le blocage est reconnu par « Controle.blocage ».
        """
        while await asyncio.to_thread(contenu.read, _MORCEAU):
            pass
        return None

    async def signale_ses_limites(self) -> bool:
        """Dit s'il signale un fichier qu'il ne lit pas en entier.

        Returns:
            Vrai : ses limites se règlent dans sa propre console, et Kora ne peut pas les voir.
        """
        return True


def _reste_lisible(essai: Path, *, poser: bool = False) -> bool:
    """Essaie d'ouvrir le faux virus.

    Args:
        essai: Le faux virus.
        poser: Vrai pour l'écrire d'abord. Certains antivirus le bloquent dès ce moment.

    Returns:
        Faux s'il est bloqué, effacé ou vidé.

    Raises:
        OSError: Une autre panne du disque.
    """
    try:
        if poser:
            _patienter(lambda: essai.write_bytes(FAUX_VIRUS))
        return _patienter(essai.read_bytes) == FAUX_VIRUS
    except OSError as erreur:
        if _est_un_blocage(erreur):
            return False
        raise


def _patienter[T](geste: Callable[[], T]) -> T:
    """Refait un geste tant que Windows dit le fichier tenu par un autre programme.

    « insister » recommencerait aussi après un blocage, et chaque essai ferait paraître une alerte.

    Args:
        geste: Le geste, sans argument.

    Returns:
        Ce que le geste rend.

    Raises:
        OSError: Une autre erreur, ou le fichier est toujours tenu après deux secondes.
    """
    for _ in range(20):
        try:
            return geste()
        except OSError as erreur:
            if getattr(erreur, "winerror", None) not in _WINDOWS_DIT_OCCUPE:
                raise
            time.sleep(0.1)
    return geste()


def _ouvrir_une_fois(fichier: Path) -> None:
    """Ouvre un fichier et le referme : l'antivirus qui le surveille le regarde à ce moment.

    Args:
        fichier: Le fichier.

    Raises:
        OSError: Il ne s'ouvre pas.
    """
    _patienter(lambda: fichier.open("rb").close())


def _est_un_blocage(erreur: OSError) -> bool:
    """Reconnaît l'erreur que donne un fichier bloqué ou effacé par un antivirus.

    Args:
        erreur: L'erreur, en ouvrant un fichier que l'application vient d'écrire.

    Returns:
        Vrai si c'en est une. Python ne connaît pas celle de Windows, et la dit « argument
        invalide ».
    """
    selon_windows = getattr(erreur, "winerror", None)
    if selon_windows in _WINDOWS_DIT_OCCUPE:
        return False
    return selon_windows in _WINDOWS_A_VU_UN_VIRUS or erreur.errno in (
        errno.EPERM,
        errno.EACCES,
        errno.ENOENT,
        errno.EINVAL,
    )


def trouver(adresse: str | None, *, surveille: Path | None = None) -> Moteur:
    """Choisit l'antivirus de ce serveur.

    Args:
        adresse: Porte de ClamAV, si elle est réglée. Elle l'emporte, même sous Windows.
        surveille: Dossier que surveille l'antivirus du serveur, si l'administrateur l'a choisi. Il
            l'emporte sur tout.

    Returns:
        L'antivirus. Il n'est pas encore interrogé.
    """
    if surveille is not None:
        return Systeme(surveille)
    return Windows() if sys.platform == "win32" and not adresse else ClamAV(adresse)


class Controle:
    """Le contrôle des fichiers reçus, selon le réglage de l'installation."""

    def __init__(self, moteur: Moteur, choix: Choix, *, developpement: bool = False) -> None:
        """Prépare le contrôle.

        Args:
            moteur: L'antivirus.
            choix: Le réglage de l'installation.
            developpement: Vrai sous « kora dev » : sans antivirus, un fichier est accepté, avec un
                avertissement dans le terminal.
        """
        self.moteur = moteur
        self.choix: Choix = choix
        self.developpement = developpement
        self.alerte = asyncio.Event()
        """Levée quand l'antivirus tombe en panne, ou en revient : la veille l'écrit aussitôt."""
        self.rythme, self.relance = CONFIANCE, RELANCE
        """Secondes entre deux essais de la veille, quand il marche et quand il ne répond pas."""
        self._confiance, self._retenu = CONFIANCE, RETENU
        if choix == "systeme":
            # Chacun de ses essais peut faire paraître une alerte chez son administrateur.
            self.rythme, self.relance = RYTHME_SYSTEME, RELANCE_SYSTEME
            self._confiance, self._retenu = CONFIANCE_SYSTEME, RETENU_SYSTEME
        self._essai = asyncio.Lock()
        self._cru_jusqu_a = 0.0
        self._panne: str = ""
        self._panne_jusqu_a = 0.0
        self._averti = False

    async def controler(self, fichier: Path) -> None:
        """Contrôle un fichier. Sans effet si l'administrateur a choisi « aucun ».

        Args:
            fichier: Le fichier reçu.

        Raises:
            VirusError: Il contient un virus.
            NonLuError: L'antivirus ne l'a pas lu en entier : il ne faut pas le garder.
            AntivirusMuetError: Il n'a pas pu être contrôlé : il ne faut pas le garder.
        """
        if self.choix == "aucun":
            return
        try:
            virus = await self._lire(fichier)
        except (AntivirusMuetError, NonLuError) as erreur:
            if isinstance(erreur, AntivirusMuetError):
                self._douter()
            if not self.developpement:
                raise
            if not self._averti:
                cause = erreur.cause if isinstance(erreur, NonLuError) else erreur
                journal.warning("✗ Fichiers acceptés sans antivirus, ici seulement : %s", cause)
                self._averti = True
            return
        if virus:
            raise VirusError(virus)

    def _douter(self) -> None:
        """Ne croit plus l'antivirus avant un nouvel essai, et réveille la veille."""
        self._cru_jusqu_a = 0.0
        self.alerte.set()

    @asynccontextmanager
    async def blocage(self, fichier: Path) -> AsyncGenerator[None]:
        """Reconnaît un antivirus qui passe avant nous, le temps d'un bloc.

        Celui de Windows, et celui que choisit « systeme », regardent tout fichier écrit. S'ils y
        voient un virus, ils empêchent de l'ouvrir ou l'effacent. Le second est essayé avant
        d'ouvrir le fichier : figé, il bloquerait aussi cette ouverture.

        Args:
            fichier: Le fichier reçu, que le bloc ouvre.

        Yields:
            Rien.

        Raises:
            VirusError: L'antivirus bloque ce fichier.
            AntivirusMuetError: Celui que choisit « systeme » ne protège pas, ou s'est figé.
            OSError: Une autre panne du disque.
        """
        du_serveur = self.choix == "systeme"
        if not (du_serveur or _SOUS_WINDOWS):
            yield
            return
        if du_serveur and not self.developpement:
            await self.eprouver()
        minuteur = asyncio.timeout(LIMITE if du_serveur else None)
        try:
            async with minuteur:
                await asyncio.to_thread(_ouvrir_une_fois, fichier)
                yield
        except OSError as erreur:
            if minuteur.expired():
                self._douter()
                raise AntivirusMuetError(
                    f"{self.moteur.nom} s'est figé : ce fichier ne s'ouvre pas"
                ) from None
            # Une erreur de lecture, après l'ouverture, ne dit pas de quel fichier elle parle.
            if erreur.filename in (None, fichier, str(fichier)) and _est_un_blocage(erreur):
                raise VirusError(self.moteur.nom) from None
            raise

    async def decrire(
        self, signatures: Path = SIGNATURES, *, essayer: bool = True
    ) -> dict[str, str]:
        """Dit où en est l'antivirus, après l'avoir essayé, pour un administrateur.

        Args:
            signatures: Dossier des signatures de ClamAV.
            essayer: Faux pour se contenter d'un essai réussi récent.

        Returns:
            « choix », et « le », le moment. Si l'antivirus est exigé, son « nom » aussi ;
            « signatures », la date des dernières reçues si elle se lit ; « panne » s'il ne
            contrôle rien, avec « limites » s'il lui manque seulement le réglage qui les fait dire.
        """
        dit: dict[str, str] = {"choix": self.choix, "le": datetime.now(UTC).isoformat()}
        if self.choix == "aucun":
            return dit
        dit["nom"] = self.moteur.nom
        if essayer:
            self._cru_jusqu_a = 0.0
        try:
            await self.eprouver()
        except AntivirusMuetError as erreur:
            dit["panne"] = str(erreur)
            if dit["panne"] == _LIMITES_MUETTES:
                dit["limites"] = "muettes"
        # Sur une autre machine, les signatures d'ici ne disent rien des siennes.
        ici = isinstance(self.moteur, ClamAV) and self.moteur.ici
        if ici and (le := await asyncio.to_thread(_dater, signatures)):
            dit["signatures"] = le.isoformat()
        return dit

    async def eprouver(self) -> None:
        """S'assure que l'antivirus voit le faux virus, si l'essai précédent est trop vieux.

        Raises:
            AntivirusMuetError: Il ne répond pas, ne le voit pas, ou ne dit pas ses limites.
        """
        # Un seul essai à la fois : dix fichiers ensemble feraient paraître dix alertes.
        async with self._essai:
            if time.monotonic() < self._cru_jusqu_a:
                return
            if time.monotonic() < self._panne_jusqu_a:
                raise AntivirusMuetError(self._panne)
            try:
                await self._essayer()
            except AntivirusMuetError as erreur:
                self._panne = str(erreur)
                self._panne_jusqu_a = time.monotonic() + self._retenu
                self.alerte.set()
                raise
            self._cru_jusqu_a = time.monotonic() + self._confiance
            if self._panne:
                self._panne, self._panne_jusqu_a = "", 0.0
                self.alerte.set()

    async def _essayer(self) -> None:
        """Fait l'essai de « eprouver ».

        Raises:
            AntivirusMuetError: Comme « eprouver ».
        """
        try:
            vu = await self.moteur.voit_un_virus()
        except NonLuError as erreur:
            # Quelques octets ne sont jamais trop : il va mal.
            raise AntivirusMuetError(erreur.cause) from None
        if not vu:
            raise AntivirusMuetError(
                f"{self.moteur.nom} ne reconnaît pas un faux virus : ses signatures manquent"
            )
        if not await self.moteur.signale_ses_limites():
            raise AntivirusMuetError(_LIMITES_MUETTES)

    async def _lire(self, fichier: Path) -> str | None:
        """Donne un fichier à l'antivirus, après s'être assuré qu'il marche.

        Args:
            fichier: Le fichier.

        Returns:
            Le nom du virus, ou None.

        Raises:
            NonLuError: Il ne l'a pas lu en entier.
            AntivirusMuetError: Il ne répond pas.
        """
        await self.eprouver()
        try:
            with await asyncio.to_thread(fichier.open, "rb") as contenu:
                return await self.moteur.chercher(contenu)
        except NonLuError:
            # S'il a coupé en route, il vient peut-être de s'arrêter.
            self._cru_jusqu_a = 0.0
            await self.eprouver()
            raise


class Veille:
    """Essaie l'antivirus de temps en temps, et écrit ce qu'il en est.

    Un administrateur l'apprend ainsi de « kora-wrapper doctor », avant que quelqu'un n'envoie un
    fichier. L'essai vient de l'application elle-même : un antivirus peut répondre à
    l'administrateur, et pas au compte du service.
    """

    def __init__(self, controle: Controle, donnees: Path | None) -> None:
        """Prépare la veille, sans encore la lancer.

        Args:
            controle: Le contrôle des fichiers reçus.
            donnees: Dossier de l'application, où écrire. None : il n'y a pas de veille.
        """
        self._controle = controle
        self._etat = donnees / ETAT if donnees else None
        self._tache: asyncio.Task[None] | None = None
        self._panne: str = ""

    async def demarrer(self) -> None:
        """Lance la veille, si l'application reçoit des fichiers. Sans effet en développement."""
        if self._etat is None or self._controle.developpement:
            return
        if not DECLARES:
            # Une version précédente en recevait peut-être.
            with contextlib.suppress(OSError):
                await asyncio.to_thread(self._etat.unlink, missing_ok=True)
            return
        if self._controle.choix == "aucun":
            journal.warning(
                "✗ Les fichiers reçus ne passent par aucun antivirus : « fichiers.antivirus » vaut "
                "« aucun »"
            )
        # Avant le premier essai, qui peut durer : l'état d'avant ne vaut plus.
        await self._noter(self._etat, {"choix": self._controle.choix, "essai": "en cours"})
        self._tache = asyncio.create_task(self._tourner(self._etat))

    async def arreter(self) -> None:
        """Arrête la veille."""
        if self._tache is None:
            return
        self._tache.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._tache

    async def _tourner(self, etat: Path) -> None:
        """Essaie, écrit, attend, et recommence.

        Args:
            etat: Le fichier à écrire.
        """
        reveillee = False
        while True:
            try:
                # Réveillée par un envoi, elle se contente de l'essai qu'il vient de faire.
                dit = await self._controle.decrire(essayer=not reveillee)
            except Exception as erreur:
                # Rien ne doit l'arrêter : plus personne ne saurait que l'antivirus manque.
                journal.exception("✗ L'antivirus ne s'essaie pas")
                dit = {"choix": self._controle.choix, "nom": self._controle.moteur.nom}
                dit |= {"panne": f"erreur imprévue ({erreur!r})"}
            panne = dit.get("panne", "")
            if panne and panne != self._panne:
                journal.error("✗ Aucun fichier n'est accepté, faute d'antivirus : %s", panne)
            elif self._panne and not panne:
                journal.warning("✓ L'antivirus répond de nouveau : les fichiers sont acceptés")
            self._panne = panne
            # Cet essai a pu la lever lui-même.
            self._controle.alerte.clear()
            await self._noter(etat, dit)
            try:
                async with asyncio.timeout(
                    self._controle.relance if panne else self._controle.rythme
                ):
                    reveillee = await self._controle.alerte.wait()
            except TimeoutError:
                reveillee = False

    async def _noter(self, etat: Path, dit: dict[str, str]) -> None:
        """Écrit l'état. Un disque plein n'arrête rien.

        Args:
            etat: Le fichier.
            dit: Ce qu'il doit dire. Le moment y est ajouté s'il manque.
        """
        try:
            await asyncio.to_thread(_ecrire, etat, {"le": datetime.now(UTC).isoformat()} | dit)
        except OSError as erreur:
            journal.warning("✗ L'état de l'antivirus ne s'écrit pas : %s", erreur)


def _ecrire(etat: Path, dit: dict[str, str]) -> None:
    """Remplace un état d'un seul geste : son lecteur ne le voit jamais à moitié écrit.

    Args:
        etat: Le fichier.
        dit: Ce qu'il doit dire.

    Raises:
        OSError: Le disque refuse.
    """
    provisoire = etat.with_suffix(".provisoire")
    provisoire.write_text(json.dumps(dit), encoding="utf-8")
    insister(lambda: provisoire.replace(etat))


def _dater(signatures: Path) -> datetime | None:
    """Dit quand ClamAV a reçu ses dernières signatures. Il ne le dit plus lui-même.

    Args:
        signatures: Leur dossier.

    Returns:
        Le moment, ou None si le dossier ne se lit pas.
    """
    try:
        recues = [fichier.stat().st_mtime for fichier in signatures.glob("daily.c[lv]d")]
    except OSError:
        return None
    return datetime.fromtimestamp(max(recues), UTC) if recues else None
