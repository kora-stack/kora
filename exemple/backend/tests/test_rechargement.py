"""Surveillance du code par « kora dev »."""

import signal
import threading
from pathlib import Path

import pytest
from uvicorn import Config
from uvicorn.supervisors.basereload import BaseReload

from app.rechargement import Rechargement


@pytest.fixture
def code(tmp_path: Path) -> Path:
    """Écrit un dossier de code qui contient un seul fichier.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier.
    """
    (tmp_path / "module.py").write_text("a = 1\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def rechargement(code: Path) -> Rechargement:
    """Prépare la surveillance de ce dossier, sans attente entre deux contrôles.

    Args:
        code: Dossier à surveiller.

    Returns:
        La surveillance, qui n'a encore rien lancé.
    """
    config = Config("app", reload=True, reload_dirs=[str(code)], reload_delay=0)
    return Rechargement(config, target=lambda _: None, sockets=[])


def ne_rien_lancer(_: BaseReload) -> None:
    """Remplace le lancement du vrai processus, sans rien faire.

    Args:
        _: La surveillance qui aurait lancé le processus.
    """


def pendant(monkeypatch: pytest.MonkeyPatch, etape: str, code: Path) -> None:
    """Enregistre un fichier pendant que le processus de l'application se lance.

    Args:
        monkeypatch: Montage de pytest, qui rétablit la méthode après le test.
        etape: Méthode d'uvicorn à remplacer, « startup » ou « restart ».
        code: Dossier du fichier à modifier.
    """

    def enregistrer(_: BaseReload) -> None:
        """Modifie le fichier, à la place du lancement du processus.

        Args:
            _: La surveillance qui aurait lancé le processus.
        """
        (code / "module.py").write_text("a = 2  # corrigé\n", encoding="utf-8")

    monkeypatch.setattr(BaseReload, etape, enregistrer)


@pytest.mark.parametrize("etape", ["startup", "restart"])
def test_voit_un_enregistrement_fait_pendant_le_lancement(
    rechargement: Rechargement, code: Path, monkeypatch: pytest.MonkeyPatch, etape: str
) -> None:
    pendant(monkeypatch, etape, code)

    getattr(rechargement, etape)()

    assert rechargement.should_restart() == [code / "module.py"]


def test_voit_un_fichier_ajoute_puis_retire(
    rechargement: Rechargement, code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(BaseReload, "restart", ne_rien_lancer)
    rechargement.restart()
    assert rechargement.should_restart() is None

    (code / "nouveau.py").touch()
    assert rechargement.should_restart() == [code / "nouveau.py"]

    rechargement.restart()
    (code / "nouveau.py").unlink()
    assert rechargement.should_restart() == [code / "nouveau.py"]


class VerrouPris(threading.Event):
    """Événement dont le verrou est pris : le régler bloquerait pour toujours."""

    def set(self) -> None:
        """Signale le blocage au lieu de le subir.

        Raises:
            AssertionError: À chaque appel.
        """
        raise AssertionError("un gestionnaire de signal attend un verrou")


@pytest.mark.parametrize("recu", [signal.SIGINT, signal.SIGTERM])
def test_un_signal_arrete_sans_prendre_de_verrou(
    rechargement: Rechargement, recu: signal.Signals
) -> None:
    rechargement.should_exit = VerrouPris()

    rechargement.signal_handler(recu, None)

    with pytest.raises(StopIteration):
        rechargement.should_restart()


def test_un_signal_ecourte_l_attente(rechargement: Rechargement) -> None:
    rechargement.config.reload_delay = 60
    minuteur = threading.Timer(0.1, rechargement.signal_handler, (signal.SIGTERM, None))
    minuteur.start()

    with pytest.raises(StopIteration):
        rechargement.pause()

    minuteur.join()


def test_ne_recharge_pas_pour_un_autre_genre_de_fichier(
    rechargement: Rechargement, code: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(BaseReload, "restart", ne_rien_lancer)
    rechargement.restart()

    (code / "notes.txt").touch()

    assert rechargement.should_restart() is None
