"""Faux stockage S3 : il répond comme SeaweedFS et Garage, sur une porte de cette machine."""

import hashlib
import re
import socket
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import override

from app.fichiers.stockage import signer
from app.reglages import AccesAuStockage


class FauxStockage(ThreadingHTTPServer):
    """Le service. Ses attributs disent ce qu'il garde et comment il se porte.

    Attributes:
        gardes: Ce qu'il garde, par adresse.
        demandes: Les demandes reçues, comme « PUT /kora/… », dans l'ordre.
        panne: Code et nom de l'erreur qu'il répond à tout, ou None s'il va bien.
        muet: Il coupe sans répondre, après avoir tout reçu.
        coupe: Il annonce tout le fichier, et n'en envoie que la moitié.
        presse: Il refuse un envoi sans le lire.
        discret: Il ne dit pas la taille de ce qu'il rend.
    """

    daemon_threads = True

    def __init__(self) -> None:
        """Ouvre une porte libre de cette machine."""
        super().__init__(("127.0.0.1", 0), _Demande)
        self.gardes: dict[str, bytes] = {}
        self.demandes: list[str] = []
        self.panne: tuple[int, str] | None = None
        self.muet = False
        self.coupe = False
        self.presse = False
        self.discret = False

    @property
    def acces(self) -> AccesAuStockage:
        """Rend de quoi le joindre.

        Returns:
            Son adresse, avec une clé qu'il accepte.
        """
        port = self.server_address[1]
        return AccesAuStockage(f"http://127.0.0.1:{port}/kora", "CLE", "secret-d-essai")


class _Demande(BaseHTTPRequestHandler):
    """Une demande faite au faux stockage."""

    protocol_version = "HTTP/1.1"

    @property
    def _service(self) -> FauxStockage:
        """Rend le stockage qui a reçu la demande.

        Returns:
            Le service.
        """
        assert isinstance(self.server, FauxStockage)
        return self.server

    @override
    def log_message(self, format: str, *args: object) -> None:
        """Se tait : les tests lisent « demandes ».

        Args:
            format: Texte à compléter, inutile ici.
            *args: De quoi le compléter, inutiles ici.
        """

    def _recevoir(self) -> bytes | None:
        """Lit la demande et contrôle sa signature, comme le ferait le vrai : avec ce qu'il reçoit.

        Returns:
            Le contenu, ou None si une erreur est déjà répondue.
        """
        if self._service.presse:
            self.close_connection = True
            self._refuser(403, "AccessDenied")
            self.wfile.flush()
            # Fermer sans avoir tout lu couperait la connexion avant que la réponse n'arrive.
            self.connection.shutdown(socket.SHUT_WR)
            return None
        contenu = self.rfile.read(int(self.headers.get("content-length", "0")))
        self._service.demandes.append(f"{self.command} {self.path}")
        if self._service.muet:
            self.close_connection = True
            return None
        if self._service.panne:
            self._refuser(*self._service.panne)
        elif "Credential=CLE/" not in self.headers.get("authorization", ""):
            self._refuser(403, "InvalidAccessKeyId")
        elif self.headers["x-amz-content-sha256"] != hashlib.sha256(contenu).hexdigest():
            self._refuser(400, "XAmzContentSHA256Mismatch")
        elif not self._signee():
            self._refuser(403, "SignatureDoesNotMatch")
        else:
            return contenu
        return None

    def _signee(self) -> bool:
        """Refait la signature avec les en-têtes reçus.

        Returns:
            Vrai si c'est la même.
        """
        recue = self.headers["authorization"]
        noms = recue.partition("SignedHeaders=")[2].partition(",")[0].split(";")
        signes = {nom: self.headers[nom] for nom in noms if not nom.startswith("x-amz-")}
        instant = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(
            tzinfo=UTC
        )
        somme = self.headers["x-amz-content-sha256"]
        refaite = signer(self._service.acces, self.command, self.path, signes, somme, instant)
        return refaite["authorization"] == recue

    def _refuser(self, code: int, nom: str) -> None:
        """Répond une erreur, comme S3.

        Args:
            code: Code HTTP.
            nom: Nom de l'erreur.
        """
        self._repondre(code, f"<Error><Code>{nom}</Code></Error>".encode())

    def _repondre(self, code: int, contenu: bytes = b"", plage: str = "") -> None:
        """Répond.

        Args:
            code: Code HTTP.
            contenu: Le contenu.
            plage: En-tête « Content-Range », s'il en faut un.
        """
        self.send_response(code)
        if self._service.discret:
            self.close_connection = True
        else:
            self.send_header("content-length", str(len(contenu)))
        self.send_header("content-type", "text/html")
        if plage:
            self.send_header("content-range", plage)
        self.end_headers()
        if self._service.coupe:
            contenu = contenu[: len(contenu) // 2]
            self.close_connection = True
        self.wfile.write(contenu)

    def do_PUT(self) -> None:
        """Garde un fichier."""
        if (contenu := self._recevoir()) is not None:
            self._service.gardes[self.path] = contenu
            self._repondre(200)

    def do_DELETE(self) -> None:
        """Efface un fichier, présent ou non."""
        if self._recevoir() is not None:
            self._service.gardes.pop(self.path, None)
            self._repondre(204)

    def do_GET(self) -> None:
        """Rend un fichier, ou une partie."""
        if self._recevoir() is None:
            return
        contenu = self._service.gardes.get(self.path)
        if contenu is None:
            self._refuser(404, "NoSuchKey")
            return
        plage = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("range", ""))
        if plage is None:
            self._repondre(200, contenu)
            return
        total = len(contenu)
        debut = int(plage[1]) if plage[1] else max(total - int(plage[2]), 0)
        fin = min(int(plage[2]), total - 1) if plage[1] and plage[2] else total - 1
        if debut >= total:
            self._refuser(416, "InvalidRange")
        else:
            self._repondre(206, contenu[debut : fin + 1], f"bytes {debut}-{fin}/{total}")


@contextmanager
def faux_stockage() -> Generator[FauxStockage]:
    """Lance le faux stockage le temps d'un bloc.

    Yields:
        Le service.
    """
    with FauxStockage() as service:
        Thread(target=service.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        yield service
        service.shutdown()
