"""Faux ClamAV : il parle comme le vrai, sur une porte de cette machine, sans rien installer."""

import socketserver
import struct
from collections.abc import Generator
from contextlib import contextmanager
from threading import Thread
from typing import override

from app.fichiers.antivirus import FAUX_VIRUS, archives_d_essai

VIRUS = b"%PDF-1.7 virus d'essai"
"""Contenu que le faux ClamAV arrête."""

TROP_PLEIN = b"%PDF-1.7 trop de choses"
"""Contenu qu'il ne lit pas en entier."""

_LIMITE = b"Heuristics.Limits.Exceeded.MaxRecursion"


class FauxClamAV(socketserver.ThreadingTCPServer):
    """Le service. Ses attributs disent comment il se porte.

    Attributes:
        aveugle: Il répond, mais n'a pas de signatures.
        limite: Octets au-delà desquels il coupe sans lire la suite.
        discret: Il répond « aucun virus » de ce qu'il n'a pas lu en entier, comme à l'installation.
        coupe: Il coupe au lieu de dire que c'est trop grand.
        recus: Ce qu'il a lu, dans l'ordre, sans les archives d'essai.
    """

    daemon_threads = True

    def __init__(self) -> None:
        """Ouvre une porte libre de cette machine."""
        super().__init__(("127.0.0.1", 0), _Demande)
        self.aveugle = False
        self.discret = False
        self.coupe = False
        self.limite = 1_000_000
        self.recus: list[bytes] = []

    @property
    def adresse(self) -> str:
        """Rend sa porte.

        Returns:
            « machine:port ».
        """
        return f"127.0.0.1:{self.server_address[1]}"


class _Demande(socketserver.StreamRequestHandler):
    """Une demande faite au faux ClamAV."""

    @override
    def handle(self) -> None:
        """Lit la commande, puis répond."""
        service = self.server
        assert isinstance(service, FauxClamAV)
        commande = b""
        while not commande.endswith(b"\0"):
            commande += self.rfile.read(1)
        assert commande == b"zINSTREAM\0"
        contenu = b""
        while taille := struct.unpack(">I", self.rfile.read(4))[0]:
            contenu += self.rfile.read(taille)
            if len(contenu) > service.limite:
                if service.coupe:
                    # Fermer sans avoir tout lu fait couper la connexion par le système.
                    return
                self.wfile.write(b"INSTREAM size limit exceeded. ERROR\0")
                return
        gigogne, profonde = archives_d_essai()
        noms = {FAUX_VIRUS: b"Eicar-Test-Signature", VIRUS: b"Essai.Virus", TROP_PLEIN: _LIMITE}
        if contenu in (gigogne, profonde):
            noms = {} if service.discret else {gigogne: _LIMITE, profonde: b"Eicar-Test-Signature"}
        else:
            service.recus.append(contenu)
        nom = noms.get(contenu)
        vu = nom and not service.aveugle
        self.wfile.write(b"stream: " + (b"%b FOUND" % nom if vu else b"OK") + b"\0")


@contextmanager
def faux_clamav() -> Generator[FauxClamAV]:
    """Lance le faux ClamAV le temps d'un bloc.

    Yields:
        Le service.
    """
    with FauxClamAV() as service:
        Thread(target=service.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        yield service
        service.shutdown()
