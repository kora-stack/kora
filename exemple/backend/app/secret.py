"""Secret de l'application : clés qu'elle en tire, et chiffrement.

L'application reçoit un seul secret, KORA_SECRET. Elle ne s'en sert jamais tel
quel : chaque usage a sa clé, et une clé découverte n'apprend rien des autres.

Example:
    Chiffrer une donnée d'un compte avant de la ranger dans la base::

        cle_des_notes = cle(reglages.secret, "notes")
        chiffre = chiffrer(cle_des_notes, b"texte", lie_a=compte.id.bytes)
"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_TAILLE_NONCE = 12
"""Octets tirés au hasard en tête de chaque donnée chiffrée, taille d'AES-GCM."""


class SecretIllisibleError(Exception):
    """Une donnée chiffrée ne se lit pas.

    Elle a été modifiée, déplacée, ou chiffrée quand KORA_SECRET était différent.
    """


def cle(secret: str, usage: str) -> bytes:
    """Tire du secret la clé réservée à un usage.

    Args:
        secret: Secret de l'application (Reglages.secret).
        usage: Nom de l'usage, comme « double authentification ». Le changer rend
            illisible ce qui est déjà chiffré.

    Returns:
        Une clé de 32 octets, toujours la même pour les mêmes arguments.
    """
    derivation = HKDF(algorithm=SHA256(), length=32, salt=None, info=usage.encode())
    return derivation.derive(secret.encode())


def chiffrer(cle: bytes, clair: bytes, *, lie_a: bytes) -> bytes:
    """Chiffre une donnée, en la liant à son propriétaire.

    Args:
        cle: Clé donnée par la fonction « cle ».
        clair: Donnée à protéger.
        lie_a: Identifiant du propriétaire. Copiée chez un autre, la donnée ne se
            lit plus.

    Returns:
        La donnée chiffrée, différente à chaque appel, à donner à « dechiffrer ».
    """
    nonce = os.urandom(_TAILLE_NONCE)
    return nonce + AESGCM(cle).encrypt(nonce, clair, lie_a)


def dechiffrer(cle: bytes, chiffre: bytes, *, lie_a: bytes) -> bytes:
    """Lit une donnée chiffrée par « chiffrer ».

    Args:
        cle: Clé qui l'a chiffrée.
        chiffre: Donnée chiffrée.
        lie_a: Identifiant de son propriétaire.

    Returns:
        La donnée d'origine.

    Raises:
        SecretIllisibleError: La clé ou le propriétaire n'est pas le bon, ou la
            donnée est abîmée.
    """
    nonce, corps = chiffre[:_TAILLE_NONCE], chiffre[_TAILLE_NONCE:]
    try:
        return AESGCM(cle).decrypt(nonce, corps, lie_a)
    # ValueError : une donnée trop courte pour contenir un nonce.
    except (InvalidTag, ValueError) as erreur:
        raise SecretIllisibleError("donnée chiffrée illisible") from erreur
