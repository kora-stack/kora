"""La place que l'application donne à chaque client, écrite pour l'administrateur du serveur.

Lui seul sait la règle qu'elle suit vraiment : un réglage changé sans la redémarrer n'agit pas
encore. « kora-wrapper tenant place », « status » et « doctor » lisent donc ce fichier.
"""

import asyncio
import json
import logging
from pathlib import Path

from app.secours.fichiers import insister

journal = logging.getLogger("app")

ETAT = "place.json"
"""Nom du fichier, dans le dossier de l'application. « internal/joints », dans Kora, le lit."""


async def noter(donnees: Path, limite: int | None) -> None:
    """Écrit la limite que suit l'application, à son démarrage. Un échec ne l'arrête pas.

    Args:
        donnees: Dossier de l'application.
        limite: Octets de fichiers qu'un client peut garder s'il n'a pas sa propre limite, ou None.
    """
    try:
        await asyncio.to_thread(_ecrire, donnees / ETAT, limite or 0)
    except OSError as erreur:
        journal.warning("✗ La place de chaque client ne s'écrit pas : %s", erreur)


def _ecrire(etat: Path, octets: int) -> None:
    """Remplace le fichier d'un seul geste : son lecteur ne le voit jamais à moitié écrit.

    Args:
        etat: Le fichier.
        octets: La limite. 0 : il n'y en a pas.

    Raises:
        OSError: Le disque refuse.
    """
    etat.parent.mkdir(parents=True, exist_ok=True)
    provisoire = etat.with_suffix(".provisoire")
    provisoire.write_text(json.dumps({"par_client": octets}), encoding="utf-8")
    insister(lambda: provisoire.replace(etat))
