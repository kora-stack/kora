"""Point d'entrée de l'application : « python -m app ».

C'est la commande que lancent le wrapper, en production, et « kora dev », en
développement. Elle lit les réglages dans l'environnement, puis choisit :

- en production, elle charge l'application une fois et la sert ;
- en développement (KORA_DEV=1), elle la relance à chaque changement du code.

Example:
    Lancer l'application de production à la main, pour un essai, une fois le
    front compilé::

        cd backend
        KORA_PORT=8080 KORA_SECRET=$(openssl rand -base64 32) .venv/bin/python -m app
"""

import copy
import logging
import os
import sys
from pathlib import Path
from typing import Any

import uvicorn
from uvicorn.config import LOGGING_CONFIG

from app.comptes.acces import AccesNonDitError
from app.droits.catalogue import DroitMalDeclareError
from app.front import FrontAbsentError
from app.journal import SansRecherche, SansReleves
from app.rechargement import Rechargement
from app.reglages import ReglageInvalideError, Reglages


def _journal_de_developpement() -> dict[str, Any]:
    """Prépare le réglage du journal d'uvicorn pour « kora dev ».

    uvicorn annonce sinon sa propre adresse, celle de l'API seule. Le développeur
    l'ouvrirait à la place de celle des pages, que « kora dev » affiche. Les
    demandes reçues et les avertissements restent affichés, sauf les lectures de l'état.

    Returns:
        Une copie du réglage d'origine d'uvicorn, sans ses messages d'information.
        L'original n'est pas modifié.
    """
    reglage = copy.deepcopy(LOGGING_CONFIG)
    reglage["loggers"]["uvicorn.error"]["level"] = "WARNING"
    reglage["filters"] = {"sans_releves": {"()": SansReleves}}
    reglage["loggers"]["uvicorn.access"]["filters"] = ["sans_releves"]
    return reglage


def _journal_de_production() -> dict[str, Any]:
    """Prépare le réglage du journal d'uvicorn une fois l'application installée.

    Returns:
        Une copie du réglage d'origine d'uvicorn, où une demande s'écrit sans ce que la
        personne cherchait.
    """
    reglage = copy.deepcopy(LOGGING_CONFIG)
    reglage["filters"] = {"sans_recherche": {"()": SansRecherche}}
    reglage["loggers"]["uvicorn.access"]["filters"] = ["sans_recherche"]
    return reglage


def _lancer_en_developpement(reglages: Reglages) -> None:
    """Lance l'application et la relance à chaque changement du code.

    La fonction ne rend la main qu'à l'arrêt demandé, par Ctrl+C par exemple.

    Args:
        reglages: Réglages lus dans l'environnement ; seuls l'hôte et le port
            servent ici. Le processus relancé relit les autres lui-même.
    """
    # Pour recharger, uvicorn veut le nom de l'application et non l'objet : il
    # la crée de nouveau dans un autre processus. Seul backend/app est surveillé.
    config = uvicorn.Config(
        "app.demarrage:application",
        factory=True,
        host=reglages.hote,
        port=reglages.port,
        reload=True,
        reload_dirs=[str(Path(__file__).parent)],
        server_header=False,
        log_config=_journal_de_developpement(),
    )
    # Le port est ouvert une fois pour toutes, et passe d'un lancement à l'autre.
    ecoute = config.bind_socket()
    Rechargement(config, target=uvicorn.Server(config).run, sockets=[ecoute]).run()


def principal() -> None:
    """Lance l'application selon les réglages de l'environnement.

    Elle ne rend la main qu'à l'arrêt de l'application.

    Raises:
        SystemExit: Un réglage manque ou ne convient pas, le front n'est pas compilé,
            une route ne dit pas qui peut s'en servir, ou un droit est mal déclaré. Le
            message, écrit dans le terminal, dit quoi faire.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        reglages = Reglages.lire(os.environ)
        if reglages.developpement:
            _lancer_en_developpement(reglages)
            return
        # Importé ici : en développement, ce processus ne charge pas l'application,
        # et une faute dans le code ne l'arrête pas.
        from app.principal import creer

        uvicorn.run(
            creer(reglages),
            host=reglages.hote,
            port=reglages.port,
            server_header=False,
            log_config=_journal_de_production(),
        )
    # Ces erreurs disent déjà quoi faire : leur message suffit, sans trace.
    except (
        ReglageInvalideError,
        FrontAbsentError,
        AccesNonDitError,
        DroitMalDeclareError,
    ) as erreur:
        sys.exit(f"✗ {erreur}")


if __name__ == "__main__":
    principal()
