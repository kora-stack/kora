"""Faux serveur d'e-mails : il reçoit tout, et ne livre rien.

Il parle assez de SMTP pour « smtplib », et peut refuser ce qu'un vrai serveur refuse.
"""

import base64
import socketserver
import ssl
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


@dataclass(slots=True)
class FausseBoite:
    """Ce que le faux serveur a vu, et ce qu'il doit refuser.

    Attributes:
        port: Port où il écoute, sur cette machine.
        accueil: Sa première phrase.
        recus: Messages acceptés.
        entrees: Comptes et secrets donnés, tels quels.
        refus: Réponse à donner à la place de la bonne, par ordre SMTP : {"RCPT": "550 inconnu"}.
        chiffre: Autorité à qui se fier si le serveur propose « STARTTLS », sinon None.
        chiffrees: Nombre de connexions passées en chiffré.
        entree: Façons d'entrer qu'il annonce. Vide : il ne demande pas de compte.
        lenteur: Secondes avant de dire qu'il a pris un message.
        ordres: Tous les ordres reçus.
    """

    port: int = 0
    accueil: str = "220 essai"
    recus: list[EmailMessage] = field(default_factory=list[EmailMessage])
    entrees: list[str] = field(default_factory=list[str])
    refus: dict[str, str] = field(default_factory=dict[str, str])
    chiffre: ssl.SSLContext | None = None
    chiffrees: int = 0
    entree: str = "AUTH PLAIN XOAUTH2"
    lenteur: float = 0
    ordres: list[str] = field(default_factory=list[str])


@contextmanager
def fausse_boite(dossier: Path | None = None, *, d_emblee: bool = False) -> Generator[FausseBoite]:
    """Lance le faux serveur.

    Args:
        dossier: Où ranger son certificat. None : il ne propose pas de chiffrer.
        d_emblee: Vrai pour chiffrer dès le premier octet, comme sur le port 465.

    Yields:
        Ce qu'il voit.
    """
    boite = FausseBoite()
    certificat = _certifier(dossier) if dossier else None
    if certificat:
        boite.chiffre = ssl.create_default_context(cafile=str(certificat))

    class Conversation(socketserver.StreamRequestHandler):
        """Répond à un « smtplib »."""

        def handle(self) -> None:
            """Suit la conversation, ordre par ordre."""
            if d_emblee and not self._chiffrer():
                return
            self._dire(boite.accueil)
            while ligne := self.rfile.readline():
                texte = ligne.decode().strip()
                ordre = texte.partition(" ")[0].upper()
                boite.ordres.append(ordre)
                if ordre in boite.refus:
                    self._dire(boite.refus[ordre])
                elif not self._suivre(ordre, texte):
                    return

        def _dire(self, *lignes: str) -> None:
            """Répond.

            Args:
                *lignes: Les lignes de la réponse.
            """
            self.wfile.write("".join(f"{ligne}\r\n" for ligne in lignes).encode())

        def _chiffrer(self) -> bool:
            """Passe la connexion en chiffré.

            Returns:
                Faux si le client n'accepte pas le certificat.
            """
            assert certificat is not None
            contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            contexte.load_cert_chain(certificat)
            try:
                self.connection = contexte.wrap_socket(self.connection, server_side=True)
            except ssl.SSLError:
                return False
            self.rfile = self.connection.makefile("rb")
            self.wfile = self.connection.makefile("wb", 0)
            boite.chiffrees += 1
            return True

        def _suivre(self, ordre: str, texte: str) -> bool:
            """Fait ce qu'un ordre demande.

            Args:
                ordre: L'ordre, en majuscules.
                texte: Toute la ligne.

            Returns:
                Faux si la conversation est finie.
            """
            match ordre:
                case "EHLO":
                    chiffrer = ["250-STARTTLS"] if certificat and not d_emblee else []
                    entrer = [f"250-{boite.entree}"] if boite.entree else []
                    self._dire("250-essai", *chiffrer, *entrer, "250 SMTPUTF8")
                case "STARTTLS" if certificat:
                    self._dire("220 allez")
                    return self._chiffrer()
                case "AUTH":
                    boite.entrees.append(base64.b64decode(texte.split()[-1]).decode())
                    self._dire("235 entrez")
                case "DATA":
                    self._dire("354 allez")
                    corps = b""
                    while (ligne := self.rfile.readline()) != b".\r\n":
                        corps += ligne
                    boite.recus.append(message_from_bytes(corps, policy=default))
                    time.sleep(boite.lenteur)
                    self._dire("250 reçu")
                case "QUIT":
                    self._dire("221 au revoir")
                    return False
                case _:
                    self._dire("250 oui")
            return True

        def finish(self) -> None:
            """Ferme aussi la connexion chiffrée."""
            super().finish()
            self.connection.close()

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Conversation) as serveur:
        boite.port = serveur.server_address[1]
        fil = threading.Thread(target=serveur.serve_forever, kwargs={"poll_interval": 0.02})
        fil.start()
        try:
            yield boite
        finally:
            serveur.shutdown()
            fil.join()


def _certifier(dossier: Path) -> Path:
    """Fait un certificat pour « localhost », valable une heure.

    Args:
        dossier: Où l'écrire.

    Returns:
        Le fichier, avec sa clé.
    """
    cle = ec.generate_private_key(ec.SECP256R1())
    nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    debut = datetime.now(UTC) - timedelta(minutes=5)
    certificat = (
        x509.CertificateBuilder()
        .subject_name(nom)
        .issuer_name(nom)
        .public_key(cle.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(debut)
        .not_valid_after(debut + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(cle, hashes.SHA256())
    )
    fichier = dossier / "boite.pem"
    fichier.write_bytes(
        certificat.public_bytes(serialization.Encoding.PEM)
        + cle.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return fichier
