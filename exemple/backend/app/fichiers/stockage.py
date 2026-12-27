"""Rangement des fichiers dans un stockage S3, comme SeaweedFS ou Garage.

L'application n'emploie que trois demandes : ranger, lire et effacer. Le navigateur ne parle jamais
au stockage : les droits de l'application s'appliquent, et le stockage reste fermé au réseau.
"""

import asyncio
import contextlib
import hashlib
import hmac
import logging
import re
import ssl
from collections.abc import AsyncGenerator, Callable, Collection, Mapping
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException, HTTPResponse, HTTPSConnection
from pathlib import Path
from threading import Thread
from typing import IO, override
from urllib.parse import urlsplit
from uuid import UUID

from starlette.responses import Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from app.fichiers.rangement import Attente, RangementIndisponibleError, RangementRefuseError
from app.reglages import AccesAuStockage

journal = logging.getLogger("app")

_MORCEAU = 262_144
_JOINDRE = 5
"""Secondes pour ouvrir une connexion."""
_REPONDRE = 10
"""Secondes de silence permises pendant une lecture ou un effacement."""
_ECRIRE = 40
"""Les mêmes, pour un envoi : la première écriture de SeaweedFS prend 14 s après un arrêt brutal."""
_ENSEMBLE = 16
"""Demandes en cours à la fois."""

_ENVOI = (200, 204)
_LECTURE = (200, 206, 416)

_VIDE = hashlib.sha256().hexdigest()
_UNE_PLAGE = re.compile(r"bytes=(\d+-\d*|-\d+)", re.ASCII)
_NOM_DE_L_ERREUR = re.compile(rb"<Code>(\w{1,60})</Code>", re.ASCII)


def signer(
    acces: AccesAuStockage,
    methode: str,
    chemin: str,
    entetes: Mapping[str, str],
    somme: str,
    instant: datetime,
) -> dict[str, str]:
    """Signe une demande S3 (« Signature Version 4 »).

    Le secret ne part pas : le stockage refait le calcul avec le sien, et compare.

    Args:
        acces: Le stockage, avec sa clé.
        methode: Méthode HTTP, comme « GET ».
        chemin: Adresse demandée, déjà encodée et sans « ? ».
        entetes: En-têtes à signer, en minuscules. « host » en fait partie.
        somme: SHA-256 du contenu envoyé, en hexadécimal.
        instant: L'heure, en UTC. Le stockage refuse plus d'un quart d'heure d'écart.

    Returns:
        Les en-têtes, avec ceux de la signature.
    """
    heure = instant.strftime("%Y%m%dT%H%M%SZ")
    signes = {**entetes, "x-amz-content-sha256": somme, "x-amz-date": heure}
    noms = ";".join(sorted(signes))
    lignes = [f"{nom}:{signes[nom]}" for nom in sorted(signes)]
    # La ligne vide du début est celle des paramètres : aucune demande n'en a.
    demande = "\n".join([methode, chemin, "", *lignes, "", noms, somme])
    portee = f"{heure[:8]}/{acces.region}/s3/aws4_request"
    texte = "\n".join(
        ["AWS4-HMAC-SHA256", heure, portee, hashlib.sha256(demande.encode()).hexdigest()]
    )
    cle = f"AWS4{acces.secret}".encode()
    for partie in portee.split("/"):
        cle = hmac.digest(cle, partie.encode(), "sha256")
    signature = hmac.digest(cle, texte.encode(), "sha256").hex()
    return signes | {
        "authorization": f"AWS4-HMAC-SHA256 Credential={acces.cle}/{portee}, "
        f"SignedHeaders={noms}, Signature={signature}"
    }


def decouper(adresse: str) -> tuple[bool, str, int, str]:
    """Découpe l'adresse d'un stockage.

    Args:
        adresse: L'adresse, déjà contrôlée par « AccesAuStockage.lire ».

    Returns:
        Vrai si l'échange est chiffré, la machine, le port, et l'en-tête « Host ». Celui-ci ne dit
        pas un port habituel : le stockage l'ignore, et refuserait la signature.
    """
    lue = urlsplit(adresse)
    chiffre, hote = lue.scheme == "https", lue.hostname or ""
    habituel = 443 if chiffre else 80
    port = lue.port or habituel
    nom = f"[{hote}]" if ":" in hote else hote
    return chiffre, hote, port, nom if port == habituel else f"{nom}:{port}"


class _Transmise(StreamingResponse):
    """Une réponse qui passe un fichier du stockage au navigateur, puis raccroche."""

    def __init__(
        self,
        contenu: AsyncGenerator[bytes],
        code: int,
        entetes: Mapping[str, str],
        raccrocher: Callable[[], None],
    ) -> None:
        """Prépare la réponse.

        Args:
            contenu: Les morceaux du fichier.
            code: Code HTTP, 200 ou 206.
            entetes: Ses en-têtes.
            raccrocher: Ferme la connexion au stockage.
        """
        super().__init__(contenu, code, entetes)
        self._raccrocher = raccrocher

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Envoie la réponse. La connexion se ferme même si la personne part au milieu.

        Args:
            scope: La demande.
            receive: De quoi lire la suite de la demande.
            send: De quoi répondre.
        """
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._raccrocher()


class Stockage:
    """Rangement dans un stockage S3. Chaque demande ouvre sa connexion, et la ferme."""

    def __init__(self, acces: AccesAuStockage) -> None:
        """Prépare le rangement, sans rien demander au stockage.

        Args:
            acces: Où il est, et la clé de l'application.
        """
        self._acces = acces
        self._chiffre, self._hote, self._port, self._nom = decouper(acces.adresse)
        self._seau = urlsplit(acces.adresse).path
        self._places = asyncio.Semaphore(_ENSEMBLE)

    async def ranger(self, client: UUID, id: UUID, source: Path) -> None:
        """Voir « Rangement.ranger ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            source: Le fichier reçu et contrôlé. Il reste si le stockage n'en veut pas.
        """
        await self._a_part(lambda: self._envoyer(self._chemin(client, id), source))
        await asyncio.to_thread(Attente.oublier, source)

    async def rendre(
        self, client: UUID, id: UUID, entetes: Mapping[str, str], plage: str | None = None
    ) -> Response | None:
        """Voir « Rangement.rendre ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            entetes: En-têtes de la réponse, dont son type.
            plage: Partie demandée par le navigateur.

        Returns:
            La réponse, ou None s'il n'est plus là.

        Raises:
            RangementIndisponibleError: Le stockage ne répond pas, ou refuse.
        """
        demandee = {"range": plage} if plage and _UNE_PLAGE.fullmatch(plage) else {}
        connexion, reponse = await self._a_part(
            lambda: self._demander("GET", self._chemin(client, id), demandee, attendus=_LECTURE)
        )

        def fermer() -> None:
            """Ferme la connexion, une fois finie la lecture en cours : donc sans l'attendre."""
            Thread(target=_fermer, args=(connexion, reponse), daemon=True).start()

        if reponse.status in (404, 416):
            fermer()
            return None if reponse.status == 404 else Response(status_code=416)
        bornes = reponse.getheader("content-range", "")
        if reponse.status == 206 and not bornes:
            fermer()
            raise RangementIndisponibleError("ne dit pas quelle partie du fichier il rend")
        # Le stockage peut couper : sans la taille, une moitié de facture passerait pour entière.
        if reponse.length is None:
            fermer()
            raise RangementIndisponibleError("ne dit pas la taille du fichier")
        rendus = {
            **entetes,
            "content-length": str(reponse.length),
            "accept-ranges": "bytes",
            # Un fichier rangé ne change jamais : son identifiant suffit à le reconnaître.
            "etag": f'"{id}"',
        }
        if reponse.status == 206:
            rendus["content-range"] = bornes
        return _Transmise(self._lire(reponse, reponse.length), reponse.status, rendus, fermer)

    async def copier(self, client: UUID, id: UUID, vers: Path) -> bool:
        """Voir « Rangement.copier ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
            vers: Où écrire la copie.

        Returns:
            Faux s'il n'est plus là.

        Raises:
            RangementIndisponibleError: Le stockage ne répond pas, refuse, ou coupe au milieu.
        """
        connexion, reponse = await self._a_part(
            lambda: self._demander("GET", self._chemin(client, id), {}, attendus=_LECTURE)
        )
        try:
            if reponse.status == 404:
                return False
            if reponse.length is None:
                raise RangementIndisponibleError("ne dit pas la taille du fichier")
            with await asyncio.to_thread(vers.open, "wb") as copie:
                async for morceau in self._lire(reponse, reponse.length):
                    await asyncio.to_thread(copie.write, morceau)
            return True
        finally:
            # Dans un fil : fermer attendrait la fin d'une lecture en cours.
            Thread(target=_fermer, args=(connexion, reponse), daemon=True).start()

    async def effacer(self, client: UUID, id: UUID) -> None:
        """Voir « Rangement.effacer ».

        Args:
            client: Client à qui il est.
            id: Son identifiant.
        """
        await self._a_part(lambda: self._supprimer(self._chemin(client, id)))

    async def essayer(self) -> None:
        """Écrit puis efface un petit fichier : répondre ne prouve pas qu'il sait écrire.

        Raises:
            RangementIndisponibleError: Il ne le peut pas ; le message dit pourquoi.
        """
        # Toujours le même nom : un essai interrompu ne laisse pas un fichier de plus.
        chemin = f"{self._seau}/essai/kora"
        await self._a_part(lambda: self._envoyer(chemin, b"kora"))
        await self._a_part(lambda: self._supprimer(chemin))

    def _chemin(self, client: UUID, id: UUID) -> str:
        """Donne l'adresse d'un fichier dans le stockage, la même que sur le disque.

        Args:
            client: Client à qui il est.
            id: Son identifiant.

        Returns:
            « /seau/client/deux lettres/identifiant ».
        """
        return f"{self._seau}/{client}/{id.hex[-2:]}/{id}"

    async def _a_part[T](self, travail: Callable[[], T]) -> T:
        """Fait un travail qui attend le stockage, hors de la boucle de l'application.

        Chaque travail a son propre fil, que Python n'attend pas pour s'arrêter : un stockage muet
        retiendrait sinon l'arrêt de l'application pendant quarante secondes. Ceux dont se sert le
        reste de l'application restent libres.

        Args:
            travail: Le travail.

        Returns:
            Ce qu'il rend.
        """
        boucle = asyncio.get_running_loop()
        fini: asyncio.Future[T] = boucle.create_future()

        def rendre(poser: Callable[[], None]) -> None:
            """Donne le résultat à qui l'attend, s'il attend encore.

            Args:
                poser: Pose le résultat.
            """

            def dedans() -> None:
                """Le pose, dans la boucle de l'application."""
                if not fini.done():
                    poser()

            # L'application s'est peut-être arrêtée entre-temps.
            with contextlib.suppress(RuntimeError):
                boucle.call_soon_threadsafe(dedans)

        def faire() -> None:
            """Fait le travail, dans le fil."""
            try:
                rendu = travail()
            except Exception as erreur:
                echec = erreur
                rendre(lambda: fini.set_exception(echec))
            else:
                rendre(lambda: fini.set_result(rendu))

        async with self._places:
            Thread(target=faire, name="stockage", daemon=True).start()
            return await fini

    async def _lire(self, reponse: HTTPResponse, reste: int) -> AsyncGenerator[bytes]:
        """Lit un fichier par morceaux : la mémoire ne grossit pas avec lui.

        Args:
            reponse: La réponse du stockage.
            reste: Octets attendus.

        Yields:
            Les morceaux.

        Raises:
            RangementIndisponibleError: Le stockage s'est arrêté au milieu. Le navigateur voit
                alors un envoi coupé, et non un fichier plus court.
        """
        while reste:
            try:
                morceau = await self._a_part(lambda: reponse.read(_MORCEAU))
            except (OSError, HTTPException) as erreur:
                raise RangementIndisponibleError("a coupé au milieu du fichier") from erreur
            if not morceau:
                raise RangementIndisponibleError("a coupé au milieu du fichier")
            reste -= len(morceau)
            yield morceau

    def _envoyer(self, chemin: str, source: Path | bytes) -> None:
        """Écrit un fichier dans le stockage, et attend qu'il dise l'avoir gardé.

        Args:
            chemin: Son adresse.
            source: Le fichier, ou son contenu.

        Raises:
            RangementIndisponibleError: Le stockage ne répond pas, ou refuse.
        """
        if isinstance(source, bytes):
            somme, taille = hashlib.sha256(source).hexdigest(), len(source)
            _fermer(*self._demander("PUT", chemin, {}, source, somme, taille))
            return
        with source.open("rb") as contenu:
            somme = hashlib.file_digest(contenu, "sha256").hexdigest()
            taille = contenu.tell()
            contenu.seek(0)
            _fermer(*self._demander("PUT", chemin, {}, contenu, somme, taille))

    def _supprimer(self, chemin: str) -> None:
        """Efface un fichier du stockage, présent ou non.

        Args:
            chemin: Son adresse.
        """
        _fermer(*self._demander("DELETE", chemin, {}))

    def _demander(
        self,
        methode: str,
        chemin: str,
        entetes: Mapping[str, str],
        contenu: IO[bytes] | bytes | None = None,
        somme: str = _VIDE,
        taille: int = 0,
        attendus: Collection[int] = _ENVOI,
    ) -> tuple[HTTPConnection, HTTPResponse]:
        """Fait une demande signée, et lit le début de la réponse.

        Args:
            methode: Méthode HTTP.
            chemin: Adresse demandée.
            entetes: En-têtes de plus, en minuscules.
            contenu: Ce qui est envoyé, ou None.
            somme: Son SHA-256.
            taille: Ses octets.
            attendus: Codes de réponse à accepter.

        Returns:
            La connexion et la réponse, à fermer. Son code est l'un d'« attendus », ou 404 si le
            stockage dit lui-même que ce fichier n'existe pas.

        Raises:
            RangementIndisponibleError: Le stockage ne répond pas.
            RangementRefuseError: Il répond, mais refuse.
        """
        genre = HTTPSConnection if self._chiffre else HTTPConnection
        connexion = genre(self._hote, self._port, timeout=_JOINDRE, blocksize=_MORCEAU)
        try:
            connexion.connect()
        except (OSError, ValueError) as erreur:
            connexion.close()
            raise RangementIndisponibleError(f"ne répond pas ({erreur})") from erreur
        connexion.sock.settimeout(_REPONDRE if contenu is None else _ECRIRE)
        # « close » : le stockage ferme après sa réponse, rien ne reste ouvert pour rien.
        envoyes = {"host": self._nom, **entetes}
        signes = signer(self._acces, methode, chemin, envoyes, somme, datetime.now(UTC))
        signes |= {"connection": "close", "content-length": str(taille)}
        parti = False
        try:
            try:
                connexion.request(methode, chemin, contenu, signes)
                parti = True
            except (ConnectionError, ssl.SSLError) as erreur:
                # Il a pu refuser sans tout lire : sa réponse, si elle est là, dit pourquoi.
                journal.debug("Envoi au stockage coupé : %s", erreur)
            reponse = connexion.getresponse()
        except ValueError:
            connexion.close()
            # Le message d'origine contiendrait la clé et la signature.
            raise RangementIndisponibleError(
                "ne peut pas être joint : sa clé contient un caractère inattendu"
            ) from None
        except (OSError, HTTPException) as erreur:
            connexion.close()
            # Pas parti en entier, il n'a pas pu être gardé : sa taille est annoncée au début.
            raise RangementIndisponibleError(
                f"a coupé sans répondre ({erreur!r})", incertain=parti
            ) from erreur
        if reponse.status in attendus:
            return connexion, reponse
        try:
            debut = reponse.read(4096)
        except OSError, HTTPException:
            debut = b""
        nom = trouve[1].decode() if (trouve := _NOM_DE_L_ERREUR.search(debut)) else ""
        # Sans ce nom, le 404 peut venir d'un intermédiaire : le fichier est peut-être là.
        if reponse.status == 404 and nom == "NoSuchKey":
            return connexion, reponse
        _fermer(connexion, reponse)
        # Au-delà de 500, un intermédiaire a pu se lasser pendant que le stockage écrivait.
        raise RangementRefuseError(
            f"refuse : {reponse.status} {nom}".rstrip(), incertain=parti and reponse.status >= 500
        )


def _fermer(connexion: HTTPConnection, reponse: HTTPResponse) -> None:
    """Ferme une connexion au stockage, et sa réponse.

    Args:
        connexion: La connexion.
        reponse: Sa réponse, lue en entier ou non.
    """
    reponse.close()
    connexion.close()


async def annoncer(stockage: Stockage) -> None:
    """Essaie le stockage au démarrage, et dit au journal ce qu'il en est.

    L'application démarre de toute façon : sans stockage, seuls les fichiers manquent.

    Args:
        stockage: Le stockage.
    """
    try:
        await stockage.essayer()
    except RangementIndisponibleError as panne:
        journal.error("✗ Stockage des fichiers : il %s", panne)
    else:
        journal.info("✓ Stockage des fichiers prêt")
