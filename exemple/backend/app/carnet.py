"""Carnet de l'application : ce qui a raté, pour la console de diagnostic du serveur.

Une ordonnance ne s'imprime pas, et la personne lit « Référence à donner au support : K7F3M2QX ».
Ce module écrit sous cette référence ce qu'il faut pour trouver la faute : la page, la version, le
genre de l'erreur et les lignes de code traversées. « kora-wrapper diagnostic » et la page
d'administration les lisent, et réunissent les erreurs semblables.

Il n'écrit jamais ce qui pourrait nommer quelqu'un : ni le message d'une erreur, qui cite souvent
une saisie, ni l'adresse exacte, ni une valeur envoyée à la base. Le message reste au journal du
serveur. Qui ajoute une clé à une note doit tenir cette règle : tests/test_carnet.py la contrôle.

Le mode détaillé, que l'administrateur du serveur allume pour une demi-heure, note chaque demande,
même rapide. L'application ne fait qu'en lire l'heure de fin : elle ne peut pas l'allumer. Avec
« kora dev », chaque demande est notée : « kora carte » les montre au développeur.

L'application passe avant ses notes. « noter » n'attend jamais le disque, et ne lève rien.
"""

import contextlib
import errno
import json
import logging
import os
import queue
import threading
import time
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Literal

from app import horloge

DOSSIER = "diagnostic"
"""Nom du dossier, dans celui de l'application. « internal/incidents », dans Kora, le lit."""

JOURS = 7
"""Jours gardés, sans compter celui qui commence. Un jour où rien n'est écrit ne compte pas."""

PAR_JOUR = 20_000_000
"""Octets de notes par jour. Au-delà, elles sont seulement comptées."""

PAR_DETAIL = 15_000_000
"""La même chose pour le mode détaillé. Le reste est pour les erreurs."""

DETAIL = "diagnostic-detail.json"
"""Fichier qui dit jusqu'à quand le mode détaillé est allumé, à côté du dossier des notes. Le même
nom est dans « internal/incidents », dans Kora, qui l'écrit."""

DETAIL_MAX = timedelta(hours=4)
"""Durée du mode détaillé, au plus. Un fichier qui en demande davantage n'allume rien."""

REGARD = 2
"""Secondes entre deux lectures de ce fichier."""

EN_ATTENTE = 1000
"""Notes qui attendent le disque. Au-delà, elles sont seulement comptées."""

TOUR = 60
"""Secondes entre deux regards sur le jour qu'il est, et entre deux comptes des notes perdues."""

PATIENCE = 2
"""Secondes laissées aux dernières notes quand l'application s'arrête."""

journal = logging.getLogger("app")

type Note = Mapping[str, object]
"""Une note. Ses noms sont ceux d'OpenTelemetry quand il en a un, comme « http.route »."""


class Carnet:
    """Écrit les notes, une par ligne, dans un fichier par jour.

    Un fil à part écrit : un disque lent ou plein ne retient aucune demande.

    Attributes:
        dossier: Où il écrit. None : il ne garde rien.

    Example:
        Noter une demande ratée::

            carnet.noter({"sorte": "demande", "reference": "K7F3M2QX", "http.route": "/api/etat"})
    """

    def __init__(
        self,
        dossier: Path | None,
        version: str = "",
        *,
        par_jour: int = PAR_JOUR,
        par_detail: int = PAR_DETAIL,
        toujours: bool = False,
    ) -> None:
        """Prépare le carnet, sans rien écrire.

        Args:
            dossier: Où écrire. Il est créé à la première note.
            version: Version de l'application, écrite dans chaque note.
            par_jour: Octets de notes par jour.
            par_detail: Octets au-delà desquels le mode détaillé n'écrit plus rien ce jour-là.
            toujours: Vrai pour noter chaque demande, sans que personne l'allume. Avec « kora dev »
                seulement : « kora carte » montre alors le chemin de chacune. Un fichier plein
                est vidé, et ne garde que la suite.
        """
        self.dossier = dossier
        self._version = version
        self._par_jour, self._par_detail = par_jour, par_detail
        self._toujours = toujours
        self._detail_jusqu_a: datetime | None = None
        self._file: queue.Queue[Note | Literal["tour", "fin"]] = queue.Queue(EN_ATTENTE)
        self._fil: threading.Thread | None = None
        self._verrou = threading.Lock()
        self._perdues: Counter[str] = Counter()
        self._annonces: set[str] = set()
        self._en_panne = False

    def demarrer(self) -> None:
        """Commence à écrire, et note la version qui démarre."""
        self.veiller()

    def veiller(self) -> None:
        """Note la version de l'application si ce jour ne l'a pas encore, et le compte des perdues.

        Le carnet le fait de lui-même chaque minute. Sans une ligne par jour, rien ne dirait que
        la version d'avant tournait sans telle erreur, et toute erreur aurait l'air nouvelle.
        """
        if self.dossier is None:
            return
        self._lancer()
        # File pleine : la prochaine minute s'en charge.
        with contextlib.suppress(queue.Full):
            self._file.put_nowait("tour")

    def arreter(self) -> None:
        """Écrit ce qui attend, puis s'arrête. Un disque qui ne répond plus n'est pas attendu."""
        with self._verrou:
            fil, self._fil = self._fil, None
        if fil is None:
            return
        with contextlib.suppress(queue.Full):
            self._file.put("fin", timeout=PATIENCE)
        fil.join(PATIENCE)

    def vider(self) -> None:
        """Attend que tout soit écrit. Pour les tests : l'application n'attend jamais."""
        if self._fil is not None:
            self._file.join()

    def noter(self, note: Note) -> None:
        """Ajoute une note. Elle rend la main aussitôt.

        Args:
            note: Ce qui s'est passé, avec « sorte ». L'heure et la version s'y ajoutent. Aucune
                valeur ne doit venir d'un visiteur ni citer une donnée : voir la tête de ce module.
        """
        if self.dossier is None:
            return
        self._lancer()
        heure = horloge.maintenant().isoformat(timespec="milliseconds")
        try:
            self._file.put_nowait({"heure": heure, "service.version": self._version, **note})
        except queue.Full:
            self._perdre(heure)

    @property
    def detaille(self) -> bool:
        """Dit si le mode détaillé est allumé. Le disque n'est pas lu : c'est le fil qui le fait.

        Returns:
            Vrai jusqu'à l'heure écrite par l'administrateur, même si le fil est bloqué, et toujours
            avec « kora dev ».
        """
        if self._toujours:
            return True
        fin = self._detail_jusqu_a
        maintenant = horloge.maintenant()
        return fin is not None and maintenant < fin <= maintenant + DETAIL_MAX

    def detailler(self, note: Note) -> None:
        """Ajoute une note du mode détaillé. Elle ne prend jamais la place d'une erreur.

        Args:
            note: La demande, comme pour « noter ».
        """
        if self._file.qsize() < EN_ATTENTE // 2:
            self.noter({**note, "detail": True})

    def _regarder(self) -> None:
        """Lit jusqu'à quand le mode détaillé est allumé. Un fichier absent ou faux l'éteint."""
        assert self.dossier is not None  # noqa: S101
        fin = None
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            with (self.dossier.parent / DETAIL).open("rb") as fichier:
                fin = datetime.fromisoformat(json.loads(fichier.read(1000))["jusqu_a"])
            if fin.tzinfo is None:
                fin = None
        self._detail_jusqu_a = fin

    def _lancer(self) -> None:
        """Lance le fil qui écrit, s'il ne tourne pas."""
        with self._verrou:
            if self._fil is None or not self._fil.is_alive():
                # « daemon » : un disque bloqué n'empêche pas l'application de s'arrêter.
                self._fil = threading.Thread(target=self._tourner, name="carnet", daemon=True)
                self._fil.start()

    def _tourner(self) -> None:
        """Écrit les notes à mesure, et veille sur le jour qu'il est."""
        prochain, regard = time.monotonic() + TOUR, 0.0
        while True:
            if time.monotonic() >= regard:
                self._regarder()
                regard = time.monotonic() + REGARD
            recu: Note | Literal["tour", "fin", "rien"] = "rien"
            attendu = False
            with contextlib.suppress(queue.Empty):
                recu = self._file.get(timeout=max(min(prochain, regard) - time.monotonic(), 0))
                attendu = True
            if recu == "rien" and time.monotonic() >= prochain:
                recu = "tour"
            if isinstance(recu, Mapping):
                self._garder(recu)
            if recu == "fin" or time.monotonic() >= prochain:
                self._compter()
                prochain = time.monotonic() + TOUR
            if recu == "tour":
                self._regarder()
                self._annoncer(horloge.maintenant().isoformat(timespec="milliseconds"))
            if attendu:
                self._file.task_done()
            if recu == "fin":
                return

    def _garder(self, note: Note) -> None:
        """Écrit une note, ou la compte si elle ne peut pas l'être.

        Args:
            note: La note, avec son heure.
        """
        heure = str(note["heure"])
        en_detail = "detail" in note
        gardee = False
        try:
            self._annoncer(heure)
            gardee = self._ecrire(note, self._par_detail if en_detail else self._par_jour)
        except Exception:
            # Une note mal faite, par exemple. Le fil doit survivre : lui seul écrit les suivantes.
            journal.exception("✗ Une note de diagnostic n'a pas pu être écrite")
        # Le mode détaillé s'arrête quand il a pris sa place : rien d'attendu n'est perdu.
        if not gardee and not en_detail:
            self._perdre(heure)

    def _annoncer(self, heure: str) -> None:
        """Note la version de l'application, une fois par jour, et retire les plus vieux jours.

        Args:
            heure: Un moment du jour à annoncer.
        """
        jour = heure[:10]
        if jour in self._annonces:
            return
        note = {"heure": heure, "service.version": self._version, "sorte": "version"}
        if self._ecrire(note):
            self._annonces.add(jour)
            self._nettoyer()

    def _perdre(self, heure: str) -> None:
        """Compte une note qui ne sera pas écrite.

        Args:
            heure: La sienne.
        """
        with self._verrou:
            self._perdues[heure[:10]] += 1

    def _compter(self) -> None:
        """Écrit combien de notes ont été perdues, chaque compte dans le fichier de son jour."""
        with self._verrou:
            perdues, self._perdues = self._perdues, Counter()
        for jour, nombre in perdues.items():
            # Midi : seul le jour compte.
            note = {
                "heure": f"{jour}T12:00:00.000+00:00",
                "service.version": self._version,
                "sorte": "perdues",
                "nombre": nombre,
            }
            if not self._ecrire(note):
                with self._verrou:
                    self._perdues[jour] += nombre

    def _ecrire(self, note: Note, place: int | None = None) -> bool:
        """Écrit une ligne à la fin du fichier de son jour.

        Args:
            note: La note.
            place: Octets que ce fichier peut avoir, ou None sans limite. Au-delà, la note n'est
                pas écrite ; avec « toujours », le fichier est vidé et repart d'elle.

        Returns:
            Faux si elle n'est pas écrite.
        """
        assert self.dossier is not None  # noqa: S101
        # Le retour à la ligne d'abord : une ligne coupée par une panne de courant ne gâche pas la
        # suivante. Le JSON n'a que des lettres sans accent : un nom de fichier illisible passe.
        ligne = b"\n" + json.dumps(note, separators=(",", ":")).encode("ascii")
        try:
            self.dossier.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _ouvrir(self.dossier / f"notes-{str(note['heure'])[:10]}.jsonl") as sortie:
                if place is not None and sortie.tell() + len(ligne) > place:
                    if not self._toujours:
                        return False
                    # Avec « kora dev », ces notes ne servent qu'à montrer les dernières demandes :
                    # s'arrêter éteindrait la carte en pleine journée de travail.
                    sortie.truncate(0)
                _ajouter(sortie, ligne)
        except OSError as erreur:
            if not self._en_panne:
                journal.warning("✗ Les notes de diagnostic ne s'écrivent pas : %s", erreur)
            self._en_panne = True
            return False
        self._en_panne = False
        return True

    def _nettoyer(self) -> None:
        """Garde les jours les plus récents, et retire les autres.

        Elle compte les fichiers sans regarder l'heure : une horloge partie dix ans en avance
        effacerait tout.
        """
        assert self.dossier is not None  # noqa: S101
        with contextlib.suppress(OSError):
            for ancien in sorted(self.dossier.glob("notes-*.jsonl"))[: -JOURS - 1]:
                # Sous Windows, un fichier que quelqu'un lit reste jusqu'au prochain jour.
                with contextlib.suppress(OSError):
                    ancien.unlink()


def _ouvrir(chemin: Path) -> BinaryIO:
    """Ouvre un fichier pour écrire à la fin. Seul le compte de l'application peut le lire.

    Args:
        chemin: Le fichier, créé s'il manque.

    Returns:
        Le fichier ouvert.
    """
    return open(chemin, "ab", buffering=0, opener=lambda c, d: os.open(c, d, 0o600))


def _ajouter(sortie: BinaryIO, ligne: bytes) -> None:
    """Écrit une ligne entière.

    Args:
        sortie: Le fichier ouvert.
        ligne: La ligne.

    Raises:
        OSError: Elle n'est pas écrite, ou seulement son début : un disque presque plein le prend
            sans rien refuser.
    """
    if sortie.write(ligne) < len(ligne):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
