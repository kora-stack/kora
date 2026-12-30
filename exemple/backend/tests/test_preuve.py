"""Preuve des scénarios : ce que « kora report » écrit pour un client doit être vrai."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import preuve

SCENARIOS = """# language: fr
Fonctionnalité: Fiches d'une clinique

  Contexte:
    Étant donné une infirmière connectée
    Et qu'elle a une fiche

  Scénario: Ouvrir une fiche
    Quand elle ouvre la fiche
    Alors la fiche se lit

  Scénario: Effacer une fiche
    Quand elle efface la fiche
    Alors la fiche se lit

  Scénario: Imprimer une fiche
    Quand elle attend une imprimante
    Alors la fiche se lit

  @plus-tard
  Scénario: Signer une fiche
    Quand elle ouvre la fiche

  @connu
  Scénario: Classer une fiche
    Quand elle efface la fiche

  Scénario: Ranger une fiche
    Quand elle ouvre un classeur qui reste ouvert

  Plan du Scénario: Chercher par <critère>
    Quand elle cherche par <critère>

    Exemples:
      | critère |
      | ville   |
      | quartier |
"""

PHRASES = """from collections.abc import Iterator

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("fiches.feature")


@given("une infirmière connectée")
def connectee() -> None: ...


@given("elle a une fiche")
def a_une_fiche() -> None: ...


@when("elle ouvre la fiche")
def ouvre() -> None: ...


@when("elle efface la fiche")
def efface() -> None:
    raise ValueError("Awa Koné, jeton=SECRET")


@when("elle attend une imprimante")
def attend() -> None:
    pytest.skip("Awa Koné n'a pas d'imprimante")


@pytest.fixture
def classeur() -> Iterator[None]:
    yield
    raise ValueError("Awa Koné, jeton=SECRET")


@when("elle ouvre un classeur qui reste ouvert")
def ouvre_un_classeur(classeur: None) -> None: ...


@when(parsers.parse("elle cherche par {critere}"))
def cherche(critere: str) -> None: ...


@then("la fiche se lit")
def se_lit() -> None: ...


def test_sans_scenario() -> None: ...
"""

CONFTEST = """import pytest

pytest_plugins = ["tests.preuve"]


def pytest_collection_modifyitems(items):
    for test in items:
        if test.get_closest_marker("plus-tard"):
            test.add_marker(pytest.mark.skip(reason="Awa Koné"))
        if test.get_closest_marker("connu"):
            test.add_marker(pytest.mark.xfail(reason="Awa Koné"))
"""


@pytest.fixture
def projet(tmp_path: Path) -> Path:
    """Écrit un petit projet, dont les scénarios finissent de toutes les façons possibles.

    Args:
        tmp_path: Le reçoit.

    Returns:
        Son dossier.
    """
    dossier = tmp_path / "projet"
    (dossier / "tests").mkdir(parents=True)
    for nom, contenu in {
        "pyproject.toml": "[tool.pytest.ini_options]\n",
        "tests/__init__.py": "",
        "tests/preuve.py": Path(preuve.__file__).read_text("utf-8"),
        "tests/conftest.py": CONFTEST,
        "tests/fiches.feature": SCENARIOS,
        "tests/test_fiches.py": PHRASES,
    }.items():
        (dossier / nom).write_text(contenu, encoding="utf-8")
    return dossier


def lancer(projet: Path, *arguments: str) -> tuple[int, str]:
    """Lance les tests du petit projet, dans un autre processus.

    Args:
        projet: Son dossier.
        *arguments: Ce qui est demandé à pytest.

    Returns:
        Son code de sortie, et ce qu'il écrit.
    """
    # Le nom de l'ouvrier en cours ferait croire à pytest qu'il en est un.
    cachees = ("PYTEST_", "COV_")
    propre = {nom: valeur for nom, valeur in os.environ.items() if not nom.startswith(cachees)}
    fini = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *arguments],
        cwd=projet,
        env=propre | {"PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return fini.returncode, fini.stdout + fini.stderr


@pytest.mark.parametrize("ouvriers", [[], ["-n", "2"]], ids=["un-seul", "a-plusieurs"])
def test_chaque_scenario_dit_ce_qui_lui_est_arrive(projet: Path, ouvriers: list[str]) -> None:
    code, sortie = lancer(projet, *ouvriers, "--preuve=preuve.json")
    assert code == 1, sortie
    ecrit = (projet / "preuve.json").read_text("utf-8")
    # Le rapport part chez un client : rien de ce qu'un test a écrit n'y entre.
    assert "SECRET" not in ecrit
    assert "Awa" not in ecrit
    lus = json.loads(ecrit)
    assert {lu["scenario"]: lu["etat"] for lu in lus} == {
        "Ouvrir une fiche": "tenu",
        "Effacer une fiche": "pas_tenu",
        "Imprimer une fiche": "pas_joue",
        "Signer une fiche": "pas_joue",
        "Classer une fiche": "pas_joue",
        "Ranger une fiche": "pas_tenu",
        "Chercher par ville": "tenu",
        "Chercher par quartier": "tenu",
    }
    assert {lu["fonctionnalite"] for lu in lus} == {"Fiches d'une clinique"}
    # Les phrases que l'échec a empêché de jouer y sont aussi.
    efface = next(lu for lu in lus if lu["scenario"] == "Effacer une fiche")
    assert efface["etapes"] == [
        "Étant donné une infirmière connectée",
        "Et qu'elle a une fiche",
        "Quand elle efface la fiche",
        "Alors la fiche se lit",
    ]


def test_sans_l_option_rien_n_est_ecrit(projet: Path) -> None:
    lancer(projet)
    assert not list(projet.glob("*.json"))


def test_des_tests_sans_scenario_le_disent(projet: Path) -> None:
    code, sortie = lancer(projet, "--preuve=preuve.json", "-k", "sans_scenario")
    assert code == 0, sortie
    assert json.loads((projet / "preuve.json").read_text("utf-8")) == []
