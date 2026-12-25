"""Surveillance du code par « kora dev » : tout changement relance l'application.

uvicorn sait le faire, mais avec trois défauts :

- il relève les dates des fichiers après avoir relancé l'application. Un
  fichier enregistré pendant ce temps passe inaperçu, et l'ancien code continue
  de tourner sans que rien ne le dise ;
- il ne remarque pas un fichier ajouté. Créer le module qui manquait ne
  relançait donc rien ;
- un signal d'arrêt reçu à un instant précis le bloque pour toujours : le
  gestionnaire du signal attend un verrou que tient le code qu'il interrompt.

Ici, le relevé vient d'abord et compte tous les fichiers, et l'arrêt passe par
un simple booléen. Ce module ne sert
qu'en développement.
"""

import sys
import time
from collections.abc import Callable
from pathlib import Path
from socket import socket
from types import FrameType

from uvicorn import Config
from uvicorn.supervisors.basereload import BaseReload

# Temps le plus long, en secondes, avant de voir un arrêt demandé.
PAS_D_ATTENTE = 0.05


class Rechargement(BaseReload):
    """Relance l'application quand un fichier Python change, arrive ou disparaît.

    La classe complète celle d'uvicorn, qui lance et arrête le processus de
    l'application. Elle ne décide que du moment où le relancer.

    Attributes:
        reloader_name: Nom écrit par uvicorn dans « … detected changes in … ».

    Example:
        Servir une application en la rechargeant::

            config = uvicorn.Config("app.demarrage:application", factory=True,
                                    reload=True, reload_dirs=["app"])
            serveur = uvicorn.Server(config)
            Rechargement(config, serveur.run, [config.bind_socket()]).run()
    """

    def __init__(
        self,
        config: Config,
        target: Callable[[list[socket] | None], None],
        sockets: list[socket],
    ) -> None:
        """Prépare la surveillance ; rien n'est lancé avant « run ».

        Args:
            config: Réglage d'uvicorn. « reload_dirs » donne les dossiers à surveiller
                et « reload_delay » le temps entre deux contrôles, en secondes.
            target: Fonction exécutée dans le processus de l'application.
            sockets: Ports déjà ouverts, transmis à chaque nouveau processus : ils
                restent ouverts pendant un rechargement.
        """
        super().__init__(config, target, sockets)
        # Le nom qu'uvicorn écrit dans « … detected changes in … ».
        self.reloader_name = "kora dev"
        self._releve: dict[Path, int] = {}
        self._arret_demande = False

    def signal_handler(self, sig: int, frame: FrameType | None) -> None:
        """Retient qu'un arrêt est demandé ; la boucle le voit à la pause suivante.

        Python appelle cette méthode quand le processus reçoit Ctrl+C ou SIGTERM,
        au milieu de n'importe quelle ligne. Elle ne prend donc aucun verrou.

        Args:
            sig: Numéro du signal reçu.
            frame: Code interrompu, qui ne sert pas ici.
        """
        if sys.platform == "win32" and self.is_restarting:
            # Sous Windows, relancer l'application envoie Ctrl+C à ce processus
            # aussi : celui-là n'est pas une demande d'arrêt.
            self.is_restarting = False
            return
        self._arret_demande = True

    def pause(self) -> None:
        """Attend le temps entre deux contrôles, ou jusqu'à une demande d'arrêt.

        Raises:
            StopIteration: L'arrêt est demandé ; la boucle d'uvicorn se termine.
        """
        fin = time.monotonic() + self.config.reload_delay
        while not self._arret_demande and (reste := fin - time.monotonic()) > 0:
            time.sleep(min(reste, PAS_D_ATTENTE))
        if self._arret_demande:
            raise StopIteration

    def startup(self) -> None:
        """Relève les fichiers, puis lance l'application une première fois.

        uvicorn appelle cette méthode au début de « run ».
        """
        self._releve = self._relever()
        super().startup()

    def restart(self) -> None:
        """Relève les fichiers, puis remplace le processus de l'application.

        uvicorn appelle cette méthode quand « should_restart » rend des fichiers.
        """
        # Avant de relancer : ce qui change ensuite sera vu au contrôle suivant.
        self._releve = self._relever()
        super().restart()

    def should_restart(self) -> list[Path] | None:
        """Attend un instant, puis cherche ce qui a changé depuis le dernier lancement.

        uvicorn appelle cette méthode en boucle.

        Returns:
            Les fichiers modifiés, ajoutés ou retirés, triés. None si rien n'a changé.

        Raises:
            StopIteration: L'arrêt a été demandé pendant l'attente ; la boucle
                d'uvicorn se termine.
        """
        self.pause()
        avant, maintenant = self._releve, self._relever()
        changes = [
            fichier
            for fichier in sorted(avant.keys() | maintenant.keys())
            if avant.get(fichier) != maintenant.get(fichier)
        ]
        return changes or None

    def _relever(self) -> dict[Path, int]:
        """Relève la date de modification de chaque fichier Python surveillé.

        Returns:
            La date de chaque fichier, en nanosecondes. Un fichier absent n'y figure
            pas : comparer deux relevés montre donc aussi les ajouts et les retraits.
        """
        dates: dict[Path, int] = {}
        for dossier in self.config.reload_dirs:
            for fichier in dossier.rglob("*.py"):
                try:
                    dates[fichier] = fichier.stat().st_mtime_ns
                except FileNotFoundError:
                    # Retiré entre la liste et la lecture : il compte comme absent.
                    continue
        return dates
