"""Les réglages des fichiers que suit l'application, écrits pour l'administrateur du serveur.

Elle seule sait ce qu'elle suit vraiment : un réglage changé sans la redémarrer n'agit pas encore.
« kora-wrapper tenant place », « status » et « doctor » lisent donc ce fichier, et « kora-wrapper
stockage » y contrôle que les fichiers vont bien là où il les attend.
"""

import asyncio
import json
import logging
from pathlib import Path

from app.secours.fichiers import insister

journal = logging.getLogger("app")

ETAT = "place.json"
"""Nom du fichier, dans le dossier de l'application. « internal/joints », dans Kora, le lit."""


async def noter(donnees: Path, limite: int | None, stockage: str | None = None) -> None:
    """Écrit ce que suit l'application, à son démarrage. Un échec ne l'arrête pas.

    Args:
        donnees: Dossier de l'application.
        limite: Octets de fichiers qu'un client peut garder s'il n'a pas sa propre limite, ou None.
        stockage: Adresse du stockage où vont les fichiers, ou None s'ils restent sur le disque.
    """
    suivi = {"par_client": limite or 0, "rangement": stockage or "disque"}
    try:
        await asyncio.to_thread(_ecrire, donnees / ETAT, json.dumps(suivi))
    except OSError as erreur:
        journal.warning("✗ Les réglages suivis pour les fichiers ne s'écrivent pas : %s", erreur)


def _ecrire(etat: Path, texte: str) -> None:
    """Remplace le fichier d'un seul geste : son lecteur ne le voit jamais à moitié écrit.

    Args:
        etat: Le fichier.
        texte: Son nouveau contenu.

    Raises:
        OSError: Le disque refuse.
    """
    etat.parent.mkdir(parents=True, exist_ok=True)
    provisoire = etat.with_suffix(".provisoire")
    provisoire.write_text(texte, encoding="utf-8")
    insister(lambda: provisoire.replace(etat))
