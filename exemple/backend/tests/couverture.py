"""Seuil de couverture : 70 % pour toute l'application, et pour chaque module.

Sans le second, un module sans aucun test passerait, noyé dans le reste. Le seuil est
celui de « --cov-fail-under », dans pyproject.toml.
"""

import io
from collections.abc import Generator
from pathlib import Path
from typing import Any, cast

import pytest
from coverage import Coverage
from coverage.exceptions import NoDataError

MODULES = Path("app", "modules")
"""Dossier des modules, depuis backend/."""


def est_partiel(config: pytest.Config) -> bool:
    """Dit si une partie des tests seulement est lancée.

    Args:
        config: Ce qui a été demandé à pytest.

    Returns:
        Vrai si un fichier, un mot (-k), une marque (-m), les derniers échecs (--lf) ou les
        parcours (--navigateur) ont été demandés. Faux pour « kora test » seul, ou avec
        « -- --maxfail=1 ».
    """
    choisis = [config.getoption(nom, None) for nom in ("keyword", "markexpr", "lf", "navigateur")]
    return any(choisis) or config.args_source is pytest.Config.ArgsSource.ARGS


def surveiller(config: pytest.Config) -> None:
    """Règle les seuils avant les tests. À appeler dans « pytest_configure ».

    Les seuils portent sur tous les tests : « kora test -- -k factures » échouerait
    toujours, même quand tous ses tests passent. Ils sont alors retirés.

    Args:
        config: Ce qui a été demandé à pytest.
    """
    mesure = cast("Any", config.pluginmanager.getplugin("_cov"))
    if mesure is None:
        return
    if est_partiel(config):
        mesure.options.cov_fail_under = 0
    else:
        config.pluginmanager.register(SeuilParModule(mesure))


def peu_couverts(mesures: Coverage, modules: Path, seuil: float) -> dict[str, int]:
    """Cherche les modules que les tests ne couvrent pas assez.

    Args:
        mesures: Ce que les tests ont exécuté.
        modules: Dossier des modules.
        seuil: Part à atteindre, en pour cent.

    Returns:
        La part couverte de chaque module sous le seuil, arrondie vers le bas, par nom.
    """
    trouves: dict[str, int] = {}
    for dossier in sorted(modules.iterdir()):
        if not dossier.is_dir():
            continue
        try:
            part = mesures.report(
                include=[f"{dossier.resolve()}/*"], ignore_errors=True, file=io.StringIO()
            )
        except NoDataError:
            # Un dossier sans code, comme __pycache__.
            continue
        if part < seuil:
            trouves[dossier.name] = int(part)
    return trouves


class SeuilParModule:
    """Fait échouer les tests quand un module est trop peu couvert, et le nomme."""

    def __init__(self, mesure: Any) -> None:  # noqa: ANN401
        """Prépare le contrôle.

        Args:
            mesure: Le plugin pytest-cov, qui n'est pas typé.
        """
        self._mesure = mesure
        self._manques: dict[str, int] = {}

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtestloop(self, session: pytest.Session) -> Generator[None, object, object]:
        """Compte après pytest-cov, une fois ses mesures réunies.

        Args:
            session: Les tests lancés.

        Yields:
            Rien : pytest y lance les tests.

        Returns:
            Ce que pytest attend, sans changement.
        """
        resultat = yield
        # Sans total, rien n'a été mesuré : « --no-cov », ou une mesure impossible.
        if self._mesure.cov_total is not None and not session.config.option.collectonly:
            self._manques = peu_couverts(
                self._mesure.cov_controller.cov,
                session.config.rootpath / MODULES,
                self._mesure.options.cov_fail_under or 0,
            )
            session.testsfailed += len(self._manques)
        return resultat

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        """Nomme les modules trop peu couverts, à la fin.

        Args:
            terminalreporter: Où écrire.
        """
        for nom, part in self._manques.items():
            terminalreporter.write_line(
                f"Le module « {nom} » n'est couvert qu'à {part} % par les tests ; "
                f"il en faut {self._mesure.options.cov_fail_under:g} %. "
                f"Ajoutez des tests dans tests/modules/{nom}/.",
                red=True,
                bold=True,
            )
