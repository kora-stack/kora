"""Chargement de l'application par « kora dev », avec des erreurs expliquées.

En développement, deux processus tournent : le premier surveille les fichiers,
le second exécute l'application et il est remplacé à chaque changement. Ce
module est le point d'entrée du second. Il n'est pas utilisé en production.
"""

import logging
import os
import sys
import traceback

from starlette.types import ASGIApp

from app.diagnostic import expliquer
from app.reglages import RACINE, Reglages


def application() -> ASGIApp:
    """Crée l'application, ou explique pourquoi elle ne se charge pas.

    uvicorn appelle cette fonction à chaque lancement du processus : au départ,
    puis après chaque changement du code. Elle n'est pas à appeler ailleurs.

    Une faute dans le code (syntaxe, import, nom inconnu) est montrée en quelques
    lignes, avec le fichier et la ligne en cause. Le processus s'arrête alors ;
    corriger le fichier suffit à en relancer un.

    Returns:
        L'application prête à recevoir des demandes.

    Raises:
        SystemExit: Le code ne se charge pas. L'explication est déjà affichée.
        ReglageInvalideError: Un réglage manque dans l'environnement.
    """
    # uvicorn charge l'application dans un autre processus, où rien n'est réglé.
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    reglages = Reglages.lire(os.environ)
    try:
        # Importé ici et non en tête : une faute dans n'importe quel fichier de
        # l'application est ainsi attrapée, puis expliquée.
        from app.principal import creer

        prete = creer(reglages)
    except Exception as erreur:
        lignes = ["✗ L'application ne démarre pas", *expliquer(erreur, RACINE)]
        if not reglages.trace:
            lignes.append("Trace complète : kora dev --trace")
        lignes.append("Corrigez le fichier : l'application repart toute seule.")
        # Directement, d'un seul bloc : les lignes des autres processus ne s'y mêlent pas.
        sys.stderr.write("\n  ".join(lignes) + "\n")
        if reglages.trace:
            traceback.print_exception(erreur)
        # Sans relancer l'erreur, sinon uvicorn en écrirait toute la trace.
        sys.exit(1)
    logging.getLogger("app").info("✓ API chargée")
    return prete
