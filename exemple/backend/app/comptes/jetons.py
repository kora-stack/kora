"""Jetons : secrets confiés à un navigateur ou mis dans un lien.

Seule leur empreinte va dans la base. Un jeton a 256 bits de hasard : une
empreinte simple suffit, personne ne peut les essayer tous. Un mot de passe, lui,
passe par « motdepasse ».
"""

import hashlib
import secrets


def nouveau() -> tuple[str, bytes]:
    """Tire un jeton.

    Returns:
        Le jeton, de 43 caractères sans danger dans une adresse, à donner une seule
        fois ; et son empreinte, à garder.
    """
    jeton = secrets.token_urlsafe(32)
    return jeton, empreinte(jeton)


def empreinte(jeton: str) -> bytes:
    """Calcule l'empreinte d'un jeton, pour le chercher dans la base.

    Args:
        jeton: Jeton reçu, quel que soit son contenu.

    Returns:
        32 octets, dont le jeton ne se retrouve pas.
    """
    return hashlib.sha256(jeton.encode()).digest()
