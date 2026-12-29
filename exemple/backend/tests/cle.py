"""Un faux appareil, qui crée des clés d'accès et signe comme un vrai téléphone."""

import base64
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ec import (
    ECDSA,
    SECP256R1,
    EllipticCurvePrivateKey,
    generate_private_key,
)
from cryptography.hazmat.primitives.hashes import SHA256
from fastapi.testclient import TestClient
from fido2 import cbor
from fido2.cose import ES256
from httpx2 import Response

ADRESSE = "https://acme.exemple.ci"
"""Page où se trouve la personne, chez le client « acme » des tests."""

_PRESENTE, _VERIFIEE, _AVEC_CLE = 0x01, 0x04, 0x40


def en_texte(octets: bytes) -> str:
    """Écrit des octets comme l'API les attend.

    Args:
        octets: Les octets.

    Returns:
        Du base64url, sans « = ».
    """
    return base64.urlsafe_b64encode(octets).decode().rstrip("=")


@dataclass
class FausseCle:
    """Une clé dans un appareil, avec de quoi se tromper exprès.

    Attributes:
        numero: Numéro de la clé.
        verifiee: Faux si l'appareil signe sans vérifier la personne.
        avance: Ce que le compteur gagne à chaque signature. Zéro pour une clé partagée.
        compteur: Le compteur.
        personne: Numéro du compte, reçu à la création.
        client: Ce qui change dans ce que le navigateur signe, comme {"crossOrigin": True}.
        secret: Moitié secrète, qui ne sort jamais d'un vrai appareil.
    """

    numero: bytes = b"une cle de test"
    verifiee: bool = True
    avance: int = 1
    compteur: int = 0
    personne: str | None = None
    client: dict[str, object] = field(default_factory=dict[str, object])
    secret: EllipticCurvePrivateKey = field(
        default_factory=lambda: generate_private_key(SECP256R1())
    )

    def creer(
        self, a_creer: dict[str, Any], nom: str = "Téléphone", adresse: str = ADRESSE
    ) -> dict[str, Any]:
        """Répond à « preparerCleDAcces ».

        Args:
            a_creer: Ce que l'API a donné.
            nom: Nom de la clé.
            adresse: Adresse de la page.

        Returns:
            La demande à envoyer à « ajouterCleDAcces ».
        """
        self.personne = a_creer["personne"]
        publique = cbor.encode(ES256.from_cryptography_key(self.secret.public_key()))
        cle = bytes(16) + len(self.numero).to_bytes(2) + self.numero + publique
        appareil = self._appareil(a_creer["domaine"], _AVEC_CLE) + cle
        attestation: dict[str, Any] = {"fmt": "none", "attStmt": {}, "authData": appareil}
        return {
            "nom": nom,
            "client": en_texte(self._client("webauthn.create", a_creer["defi"], adresse)),
            "attestation": en_texte(cbor.encode(attestation)),
        }

    def signer(self, a_signer: dict[str, Any], adresse: str = ADRESSE) -> dict[str, Any]:
        """Répond à « demanderUnDefi ».

        Args:
            a_signer: Ce que l'API a donné.
            adresse: Adresse de la page.

        Returns:
            La demande à envoyer à « seConnecterAvecUneCle ».
        """
        self.compteur += self.avance
        appareil = self._appareil(a_signer["domaine"])
        client = self._client("webauthn.get", a_signer["defi"], adresse)
        signature = self.secret.sign(appareil + hashlib.sha256(client).digest(), ECDSA(SHA256()))
        return {
            "cle": en_texte(self.numero),
            "client": en_texte(client),
            "appareil": en_texte(appareil),
            "signature": en_texte(signature),
            "personne": self.personne,
        }

    def _appareil(self, domaine: str, drapeaux: int = 0) -> bytes:
        """Écrit ce que l'appareil dit de lui-même.

        Args:
            domaine: Nom du serveur.
            drapeaux: Ce qui s'ajoute à la présence et à la vérification de la personne.

        Returns:
            Les octets de la norme.
        """
        drapeaux |= _PRESENTE | (_VERIFIEE if self.verifiee else 0)
        empreinte = hashlib.sha256(domaine.encode()).digest()
        return empreinte + bytes([drapeaux]) + self.compteur.to_bytes(4)

    def _client(self, sorte: str, defi: str, adresse: str) -> bytes:
        """Écrit ce que le navigateur signe.

        Args:
            sorte: « webauthn.create » ou « webauthn.get ».
            defi: Le défi reçu.
            adresse: Adresse de la page.

        Returns:
            Le texte, en octets.
        """
        lu = {"type": sorte, "challenge": defi, "origin": adresse, "crossOrigin": False}
        return json.dumps(lu | self.client).encode()


def ajouter_une_cle(visite: TestClient, cle: FausseCle | None = None) -> tuple[FausseCle, str]:
    """Ajoute une clé à la personne connectée.

    Args:
        visite: Son navigateur.
        cle: La clé, ou None pour en fabriquer une.

    Returns:
        La clé, et son identifiant dans l'API.
    """
    cle = cle or FausseCle()
    reponse = visite.post(
        "/api/compte/cles", json=cle.creer(visite.post("/api/compte/cles/defi").json())
    )
    assert reponse.status_code == 200, reponse.text
    return cle, reponse.json()["id"]


def entrer(visite: TestClient, cle: FausseCle) -> Response:
    """Se connecte avec une clé.

    Args:
        visite: Le navigateur.
        cle: La clé.

    Returns:
        La réponse.
    """
    return visite.post("/api/session/cle", json=cle.signer(visite.get("/api/session/cle").json()))
