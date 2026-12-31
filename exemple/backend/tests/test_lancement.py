"""Lancement réel de « python -m app », dans un processus à part."""

import contextlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import Mock
from urllib.error import URLError
from urllib.request import urlopen

import pytest

from app.__main__ import principal
from app.droits.catalogue import DroitMalDeclareError
from app.reglages import Reglages
from tests.donnees import SECRET, Adresses

BACKEND = Path(__file__).parents[1]
# Délai large : sous Windows, démarrer prend vingt secondes sur un serveur
# chargé. Un test qui passe n'attend jamais aussi longtemps.
DELAI = 60.0


class Application:
    """« python -m app », lancé dans une copie du projet.

    Elle a sa propre console sous Windows. « start_new_session » n'y fait rien : ces groupes
    n'existent que sous Linux et macOS. Or uvicorn, pour recharger, y envoie Ctrl+C à toute la
    console. Les tests, « kora » et le terminal le recevraient aussi, et s'arrêteraient.

    Attributes:
        port: Port libre donné à l'application.
        sortie: Tout ce que l'application a écrit jusqu'ici.
        processus: Le processus lancé.
    """

    def __init__(self, projet: Path, **variables: str) -> None:
        """Lance l'application, sans attendre qu'elle réponde.

        Args:
            projet: Copie du projet, donnée par le montage « projet ».
            **variables: Variables d'environnement à ajouter, comme KORA_DEV="1".
        """
        # Le système donne un port libre.
        with socket.create_server(("127.0.0.1", 0)) as ecoute:
            self.port: int = ecoute.getsockname()[1]
        self.sortie = ""
        self.processus = subprocess.Popen(
            [sys.executable, "-m", "app"],
            cwd=projet / "backend",
            env={
                # Un stockage réglé pour « kora dev », dans ce terminal, ne vaut pas ici.
                **{nom: v for nom, v in os.environ.items() if not nom.startswith("KORA_STOCKAGE")},
                "KORA_PORT": str(self.port),
                # « kora test » donne une base aux autres tests ; ici, elle se demande.
                "KORA_BASE": "",
                "KORA_SECRET": SECRET,
                "PYTHONUNBUFFERED": "1",
                # Pour qu'un blocage dise où il a lieu : voir « arreter ».
                "PYTHONFAULTHANDLER": "1",
                **variables,
            },
            # Un groupe à part, pour atteindre aussi le processus de l'application.
            start_new_session=True,
            # Et une console à part, sous Windows : voir la classe.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        # La sortie est lue en continu : un tube plein bloquerait l'application.
        self._lecture = threading.Thread(target=self._lire, daemon=True)
        self._lecture.start()

    def _lire(self) -> None:
        """Recopie la sortie du processus au fil de l'eau, jusqu'à sa fin."""
        assert self.processus.stdout is not None
        for ligne in self.processus.stdout:
            self.sortie += ligne

    def attendre(self, condition: Callable[[], bool]) -> None:
        """Attend qu'une condition soit vraie.

        Args:
            condition: Fonction appelée vingt fois par seconde.

        Raises:
            AssertionError: Le délai est dépassé. Le message montre ce que
                l'application a écrit.
        """
        limite = time.monotonic() + DELAI
        while not condition():
            assert time.monotonic() < limite, f"délai dépassé ; sortie :\n{self.sortie}"
            time.sleep(0.05)

    def repond(self) -> bool:
        """Demande son état à l'application.

        Returns:
            Vrai si l'API répond avec le code 200.
        """
        try:
            with urlopen(f"http://127.0.0.1:{self.port}/api/etat", timeout=2) as r:
                return r.status == 200
        except URLError, OSError:
            return False

    def arreter(self) -> int:
        """Arrête l'application et attend sa fin.

        Returns:
            Son code de sortie.

        Raises:
            AssertionError: L'application ne s'arrête pas. Elle est tuée, et le
                message montre la ligne où chacun de ses processus était bloqué.
        """
        self._demander_l_arret()
        try:
            code = self.processus.wait(DELAI)
        except subprocess.TimeoutExpired:
            self._tuer()
            self._lecture.join(DELAI)
            raise AssertionError(f"l'application ne s'arrête pas :\n{self.sortie}") from None
        self._lecture.join(DELAI)
        assert self.processus.stdout is not None
        self.processus.stdout.close()
        return code

    def _demander_l_arret(self) -> None:
        """Arrête l'application, avec le processus que le rechargement a lancé.

        Sous Windows, « terminate » n'arrête que le premier processus. L'autre garderait le
        tube de la sortie ouvert, et le test attendrait sa fin pour toujours.
        « kora dev », lui, arrête tout le groupe.
        """
        if sys.platform != "win32":
            self.processus.terminate()
        elif self.processus.poll() is None:
            taskkill = Path(os.environ["SYSTEMROOT"], "System32", "taskkill.exe")
            subprocess.run(  # noqa: S603
                [taskkill, "/T", "/F", "/PID", str(self.processus.pid)],
                check=False,
                capture_output=True,
            )

    def _tuer(self) -> None:
        """Tue tous les processus de l'application, qui écrivent où ils en étaient."""
        if sys.platform == "win32":
            self.processus.kill()
        else:
            # Python écrit la pile de chaque fil en recevant ce signal. L'un après
            # l'autre, sinon les textes se mêlent.
            self.processus.send_signal(signal.SIGABRT)
            self.processus.wait(DELAI)
            time.sleep(0.5)
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.processus.pid, signal.SIGABRT)
        self.processus.wait(DELAI)


@pytest.fixture
def projet(tmp_path: Path) -> Path:
    """Copie l'application dans un dossier dont le nom porte espace et accent.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier du projet, avec un front compilé réduit à deux pages.
    """
    racine = tmp_path / "projet d'été"
    shutil.copytree(
        BACKEND / "app", racine / "backend" / "app", ignore=shutil.ignore_patterns("__pycache__")
    )
    sortie = racine / "frontend" / "out"
    sortie.mkdir(parents=True)
    (sortie / "index.html").write_text("accueil", encoding="utf-8")
    (sortie / "404.html").write_text("introuvable", encoding="utf-8")
    return racine


@pytest.fixture
def lancer(projet: Path) -> Iterator[Callable[..., Application]]:
    """Donne de quoi lancer l'application, et arrête tout à la fin du test.

    Args:
        projet: Copie du projet.

    Yields:
        Une fonction qui lance l'application avec les variables données.
    """
    lancees: list[Application] = []

    def lancement(**variables: str) -> Application:
        """Lance l'application et la retient, pour l'arrêter à la fin du test.

        Args:
            **variables: Variables d'environnement à ajouter.

        Returns:
            L'application lancée.
        """
        lancees.append(Application(projet, **variables))
        return lancees[-1]

    yield lancement
    for application in lancees:
        application.arreter()


def test_sert_l_api_et_les_pages(lancer: Callable[..., Application]) -> None:
    application = lancer()

    application.attendre(application.repond)

    with urlopen(f"http://127.0.0.1:{application.port}/", timeout=5) as reponse:
        assert reponse.read() == b"accueil"


def test_le_journal_ne_garde_pas_ce_que_l_on_cherche(lancer: Callable[..., Application]) -> None:
    application = lancer()
    application.attendre(application.repond)
    with urlopen(f"http://127.0.0.1:{application.port}/api/etat?recherche=koffi", timeout=5):
        pass
    application.arreter()

    assert '"GET /api/etat HTTP/1.1" 200' in application.sortie
    assert "koffi" not in application.sortie


def test_les_releves_de_la_page_de_bienvenue_ne_remplissent_pas_le_terminal(
    lancer: Callable[..., Application],
) -> None:
    application = lancer(KORA_DEV="1")
    application.attendre(application.repond)
    for adresse in ("/api/etat", "/api/etat?essai=1"):
        with urlopen(f"http://127.0.0.1:{application.port}{adresse}", timeout=5):
            pass
    application.arreter()

    assert '"GET /api/etat?essai=1 HTTP/1.1" 200' in application.sortie
    assert '"GET /api/etat HTTP/1.1"' not in application.sortie


def test_refuse_de_demarrer_sans_front(projet: Path, lancer: Callable[..., Application]) -> None:
    shutil.rmtree(projet / "frontend")
    application = lancer()

    assert application.processus.wait(DELAI) == 1
    application.attendre(lambda: "kora pnpm --dir frontend build" in application.sortie)
    assert "Traceback" not in application.sortie


def test_refuse_de_demarrer_sans_secret(lancer: Callable[..., Application]) -> None:
    application = lancer(KORA_SECRET="")

    assert application.processus.wait(DELAI) == 1
    application.attendre(lambda: "KORA_SECRET" in application.sortie)
    assert "Traceback" not in application.sortie


def test_refuse_de_demarrer_si_les_clients_ne_sont_pas_separes(
    base_a_jour: Adresses, lancer: Callable[..., Application]
) -> None:
    # Le compte propriétaire peut retirer la séparation : l'application n'en veut pas.
    application = lancer(KORA_BASE=base_a_jour.proprietaire)

    assert application.processus.wait(DELAI) != 0
    application.attendre(lambda: "refuse de démarrer" in application.sortie)
    assert "possède des tables" in application.sortie
    assert "Traceback" not in application.sortie


def test_explique_une_faute_au_demarrage_puis_repart_une_fois_corrigee(
    projet: Path, lancer: Callable[..., Application]
) -> None:
    fichier = projet / "backend" / "app" / "systeme.py"
    juste = fichier.read_text(encoding="utf-8")
    fichier.write_text(juste + "\ndef casse(:\n", encoding="utf-8")
    ligne = juste.count("\n") + 2

    application = lancer(KORA_DEV="1")

    application.attendre(lambda: "repart toute seule" in application.sortie)
    assert "✗ L'application ne démarre pas" in application.sortie
    assert f"backend/app/systeme.py:{ligne}" in application.sortie
    assert "Traceback" not in application.sortie

    fichier.write_text(juste, encoding="utf-8")
    application.attendre(application.repond)
    assert "✓ API chargée" in application.sortie
    # L'adresse de l'API n'est pas celle qu'il faut ouvrir : elle tromperait.
    assert "http://" not in application.sortie


def test_un_droit_mal_declare_se_dit_sans_trace(
    monkeypatch: pytest.MonkeyPatch, front: Path
) -> None:
    def creer(_: Reglages) -> None:
        """Échoue comme un module qui déclare mal un droit.

        Args:
            _: Réglages de l'application.

        Raises:
            DroitMalDeclareError: Toujours.
        """
        raise DroitMalDeclareError("Le droit « lire » se nomme module.action.")

    monkeypatch.setattr("app.principal.creer", creer)
    reglages = Reglages(hote="127.0.0.1", port=1, secret=SECRET, front=front)
    monkeypatch.setattr("app.__main__.Reglages.lire", Mock(return_value=reglages))
    with pytest.raises(SystemExit, match="✗ Le droit « lire »"):
        principal()
