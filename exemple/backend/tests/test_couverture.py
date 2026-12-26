"""Seuils de couverture : pour toute l'application, et pour chaque module."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import couverture

PETIT = "tests/test_saisie.py"
"""Des tests rapides, sans base, loin de couvrir 70 % de l'application."""


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ([PETIT], 0),
        (["-o", f"testpaths={PETIT}", "-k", "somme"], 0),
        # Aucun parcours dans ce fichier : c'est ce qui est dit, et non un manque.
        (["-o", f"testpaths={PETIT}", "--navigateur"], 4),
        # Rien n'est choisi : ce sont tous les tests du projet.
        (["-o", f"testpaths={PETIT}"], 1),
        (["-o", f"testpaths={PETIT}", "--maxfail", "1"], 1),
    ],
)
def test_le_seuil_ne_vaut_que_pour_tous_les_tests(
    tmp_path: Path, arguments: list[str], code: int
) -> None:
    code_lu, sortie = lancer(Path(__file__).parents[1], tmp_path, *arguments)
    assert code_lu == code, sortie
    assert ("Required test coverage of 70% not reached" in sortie) == (code == 1)


def lancer(projet: Path, travail: Path, *arguments: str) -> tuple[int, str]:
    """Lance pytest dans un autre processus.

    Args:
        projet: Dossier où le lancer.
        travail: Reçoit les mesures : celles des tests en cours restent intactes.
        *arguments: Ce qui lui est demandé.

    Returns:
        Son code de sortie et ce qu'il écrit.
    """
    fini = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *arguments],
        cwd=projet,
        env=os.environ | {"COVERAGE_FILE": str(travail / "mesures"), "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return fini.returncode, fini.stdout


@pytest.fixture
def projet(tmp_path: Path) -> Path:
    """Écrit un projet couvert à plus de 70 %, dont un module sur deux n'a pas de test.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Son dossier.
    """
    dossier = tmp_path / "projet d'été"
    fonctions = "\n".join(f"def f{n}() -> int:\n    return {n}\n" for n in range(30))
    for chemin, contenu in {
        "pyproject.toml": """[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
addopts = "--cov=app --cov-fail-under=70"
""",
        "app/__init__.py": "",
        "app/modules/__init__.py": "",
        "app/modules/factures/__init__.py": fonctions,
        "app/modules/oublie/__init__.py": "def f() -> int:\n    a = 1\n    return a\n",
        "app/modules/vide/lisez-moi.txt": "",
        "tests/__init__.py": "",
        "tests/couverture.py": Path(couverture.__file__).read_text("utf-8"),
        "tests/conftest.py": """from tests.couverture import surveiller

def pytest_configure(config):
    surveiller(config)
""",
        "tests/test_factures.py": """from app.modules import factures, oublie

def test_factures():
    for n in range(30):
        assert getattr(factures, f"f{n}")() == n
""",
    }.items():
        (dossier / chemin).parent.mkdir(parents=True, exist_ok=True)
        (dossier / chemin).write_text(contenu, encoding="utf-8")
    return dossier


def test_un_module_sans_test_est_nomme(projet: Path, tmp_path: Path) -> None:
    code, sortie = lancer(projet, tmp_path)
    assert code == 1, sortie
    assert "Required test coverage of 70% reached" in sortie
    assert "Le module « oublie » n'est couvert qu'à 33 % par les tests ; il en faut 70 %" in sortie
    assert "« factures »" not in sortie
    assert "« vide »" not in sortie


@pytest.mark.parametrize(
    "arguments", [["-k", "factures"], ["tests/test_factures.py"], ["--no-cov"], ["--collect-only"]]
)
def test_sans_tous_les_tests_aucun_module_n_est_juge(
    projet: Path, tmp_path: Path, arguments: list[str]
) -> None:
    code, sortie = lancer(projet, tmp_path, *arguments)
    assert code == 0, sortie
    assert "n'est couvert qu'à" not in sortie


def test_un_module_teste_passe(projet: Path, tmp_path: Path) -> None:
    (projet / "tests" / "test_oublie.py").write_text(
        "from app.modules import oublie\n\ndef test_oublie():\n    assert oublie.f() == 1\n",
        encoding="utf-8",
    )
    code, sortie = lancer(projet, tmp_path)
    assert code == 0, sortie
