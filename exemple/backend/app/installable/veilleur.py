"""Programme qu'un navigateur garde pour montrer « Pas de connexion » : un « service worker ».

C'est ce qu'il y a de plus dur à rattraper dans une application : le navigateur le garde des
semaines. Celui-ci ne range donc rien, et son adresse ne change jamais, pour pouvoir le remplacer ou
le retirer chez tout le monde.
"""

import json
from functools import cache
from pathlib import Path

from app.securite import empreintes_des_scripts

ADRESSE = "/api/installable/veilleur.js"
"""Adresse du programme. Ne la changez pas : ceux qui l'ont déjà ne recevraient plus rien."""

EN_TETES = {
    # Il est sous /api/, et veille sur toute l'application.
    "service-worker-allowed": "/",
    # Ce qu'il a le droit de faire : demander des pages à son serveur.
    "content-security-policy": "default-src 'none'; connect-src 'self'",
}
"""En-têtes de sa réponse."""

_ICI = Path(__file__).parent


@cache
def programme(*, installable: bool) -> str:
    """Écrit le programme.

    Args:
        installable: Faux si le développeur a éteint la fonction.

    Returns:
        Le veilleur, avec sa page, ou un programme qui retire celui déjà posé.
    """
    if not installable:
        return (_ICI / "retrait.js").read_text(encoding="utf-8")
    page = (_ICI / "sans-connexion.html").read_text(encoding="utf-8")
    protection = "; ".join(
        [
            "default-src 'none'",
            f"script-src {' '.join(empreintes_des_scripts(page))}",
            "style-src 'unsafe-inline'",
            "connect-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        ]
    )
    code = (_ICI / "veilleur.js").read_text(encoding="utf-8")
    return code.replace('"__PAGE__"', json.dumps(page)).replace(
        '"__PROTECTION__"', json.dumps(protection)
    )
