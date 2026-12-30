"""Preuve des scénarios : ce que chacun a donné, dans un fichier que « kora report » lit.

pytest-bdd sait déjà en écrire un, avec « --cucumberjson ». Il ne convient pas à une preuve : il
reste vide quand les tests se lancent à plusieurs, et il oublie les phrases qu'un échec a empêché
de jouer, si bien qu'un scénario arrêté en route y paraît juste.
"""

import json
from pathlib import Path
from typing import Literal, TypedDict, cast

import pytest
from pytest_bdd.scenario import scenario_wrapper_template_registry
from pytest_bdd.utils import registry_get_safe

type Etat = Literal["tenu", "pas_tenu", "pas_joue"]
"""« pas_joue » : sauté, ou connu pour échouer. Il n'a rien prouvé."""

PROPRIETE = "kora-scenario"
"""Nom sous lequel un scénario voyage avec le compte rendu de son test."""


class Scenario(TypedDict):
    """Un scénario, et ce qu'il a donné."""

    fonctionnalite: str
    scenario: str
    etapes: list[str]
    etat: Etat


def pytest_addoption(parser: pytest.Parser) -> None:
    """Ajoute l'option qui écrit la preuve.

    Args:
        parser: Les options de pytest.
    """
    parser.addoption(
        "--preuve",
        metavar="FICHIER",
        help="Écrit dans ce fichier JSON ce que chaque scénario a donné.",
    )


def pytest_configure(config: pytest.Config) -> None:
    """Suit les scénarios, si la preuve est demandée.

    Args:
        config: Ce qui a été demandé à pytest.
    """
    if fichier := cast("str | None", config.getoption("--preuve")):
        config.pluginmanager.register(Preuve(Path(fichier)))


def lire(test: pytest.Item) -> Scenario | None:
    """Donne le scénario que joue un test.

    Args:
        test: Le test.

    Returns:
        Le scénario, pas encore joué, avec les valeurs de son exemple s'il en a. Rien pour un
        test écrit en Python.
    """
    # pytest-bdd n'a pas d'autre façon de le dire avant que le test commence.
    fonction = getattr(test, "obj", None)
    modele = registry_get_safe(scenario_wrapper_template_registry, fonction)
    if modele is None:
        return None
    valeurs = getattr(getattr(test, "callspec", None), "params", {})
    joue = modele.render(valeurs.get("_pytest_bdd_example", {}))
    return Scenario(
        fonctionnalite=modele.feature.name or "",
        scenario=joue.name,
        etapes=[_phrase(etape.keyword, etape.name) for etape in joue.steps],
        etat="pas_joue",
    )


def _phrase(mot: str, suite: str) -> str:
    """Écrit une étape comme dans le fichier des scénarios.

    Args:
        mot: Le mot du début : « Quand », « Étant donné qu' ».
        suite: Le reste de la phrase.

    Returns:
        La phrase, sans espace après une apostrophe : « Étant donné qu'Awa est membre ».
    """
    return f"{mot.capitalize()}{'' if mot.endswith("'") else ' '}{suite}"


class Preuve:
    """Retient ce que chaque scénario a donné, puis l'écrit.

    Avec plusieurs ouvriers, chacun joint le scénario au compte rendu de son test. Celui qui les
    a lancés reçoit tous les comptes rendus, et lui seul écrit.
    """

    def __init__(self, fichier: Path) -> None:
        """Prépare la preuve.

        Args:
            fichier: Reçoit le JSON.
        """
        self._fichier = fichier
        self._scenarios: dict[str, Scenario] = {}

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        """Joint son scénario à un test : pytest le recopie dans chacun de ses comptes rendus.

        Args:
            item: Le test.
        """
        if scenario := lire(item):
            item.user_properties.append((PROPRIETE, scenario))

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Retient ce qu'un scénario a donné.

        Args:
            report: Le compte rendu de la préparation du test, du test, ou de son rangement.
        """
        joint = dict(report.user_properties).get(PROPRIETE)
        if joint is None:
            return
        # Un ouvrier qui s'arrête net ne rend rien de plus : le scénario reste « pas_joue ».
        retenu = self._scenarios.setdefault(report.nodeid, cast("Scenario", joint))
        if report.failed:
            retenu["etat"] = "pas_tenu"
        elif report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            retenu["etat"] = "tenu"

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        """Écrit la preuve.

        Args:
            session: Les tests lancés.
        """
        if not hasattr(session.config, "workerinput"):
            contenu = json.dumps(list(self._scenarios.values()), ensure_ascii=False)
            self._fichier.write_text(contenu, encoding="utf-8")
