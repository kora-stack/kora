"""Décrit l'application en JSON : « python -m outils.carte ».

« kora carte » lance cet outil et en fait une page, ou un texte. Il charge l'application sans la
servir : ce qu'il rend est ce qui tourne, pas une recherche de mots dans le code.

Si KORA_BASE donne l'adresse de la base, l'outil y lit quelles tables séparent les clients. Sans
elle, ou si elle ne répond pas, la carte dit qu'elle ne le sait pas.
"""

import contextlib
import json
import os
import sys

from app.diagnostic import expliquer
from app.reglages import RACINE


def principal() -> None:
    """Écrit la carte sur la sortie standard.

    Raises:
        SystemExit: L'application ne se charge pas. Le message dit pourquoi, et où.
    """
    try:
        # Le code du projet peut écrire en se chargeant : la réponse, elle, doit rester du JSON.
        with contextlib.redirect_stdout(sys.stderr):
            # Importé ici : une faute dans n'importe quel fichier est ainsi expliquée.
            from outils.description import decrire

            carte = decrire(RACINE, os.environ.get("KORA_BASE") or None)
    except Exception as erreur:
        titre = "✗ La carte ne se fait pas : l'application ne se charge pas"
        sys.exit("\n  ".join([titre, *expliquer(erreur, RACINE)]))
    print(json.dumps(carte, ensure_ascii=False))


if __name__ == "__main__":
    principal()
