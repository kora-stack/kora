"""Ce qui permet à une page de recevoir ce qui change, sans le redemander.

Le wrapper de Kora garde une connexion avec chaque page ouverte, et y envoie ce qui se passe sur
un « canal ». Il ne connaît ni les comptes, ni les droits. Cette application décide donc qui peut
suivre quoi : elle donne à la page un jeton signé, que le wrapper contrôle seul.

La clé de signature vient du wrapper, qui en tire une nouvelle à chaque démarrage. Sans elle, comme
sous « kora dev », il n'y a pas de canal.
"""

import base64
import hashlib
import hmac
import json
from datetime import timedelta

from app import horloge

ALERTES = "alertes"
"""Canal des alertes du serveur. Son nom est écrit aussi dans le wrapper."""

VALIDITE = timedelta(minutes=10)
"""Durée d'un jeton. Un droit retiré cesse de servir au bout de ce temps, au plus tard."""


def _en_texte(contenu: bytes) -> str:
    """Écrit des octets en base64, comme dans une adresse, sans les « = » de la fin.

    Args:
        contenu: Les octets.

    Returns:
        Le texte.
    """
    return base64.urlsafe_b64encode(contenu).rstrip(b"=").decode()


def signer(cle: bytes, canal: str, client: str, *, plusieurs: bool) -> str:
    """Permet à une page de suivre un canal, pendant « VALIDITE ».

    À n'appeler que depuis une route qui a contrôlé le droit de la personne.

    Args:
        cle: Clé donnée par le wrapper.
        canal: Canal à ouvrir, comme « ALERTES ».
        client: Identifiant du client de la personne, comme « dupont ».
        plusieurs: Vrai si l'application sert plusieurs clients.

    Returns:
        Le jeton, que la page montre au wrapper.
    """
    fin = int((horloge.maintenant() + VALIDITE).timestamp())
    clair = {"canal": canal, "client": client, "plusieurs": plusieurs, "fin": fin}
    contenu = _en_texte(json.dumps(clair).encode())
    sceau = hmac.new(cle, f"kora-direct\n{contenu}".encode(), hashlib.sha256).digest()
    return f"{contenu}.{_en_texte(sceau)}"
