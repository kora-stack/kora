"""Recherche d'un navigateur sur le poste, sans en ouvrir un."""

from typing import Any, cast

import pytest
from playwright.sync_api import Error, Playwright

from outils import navigateur
from outils.navigateur import ABSENT, EN_PANNE, NavigateurAbsentError, ouvrir
from tests import navigateur as gestes

MANQUE = "Executable doesn't exist at /x\n╔═══╗\n║ Playwright was just installed ║\n╚═══╝"
AILLEURS = "Chromium distribution 'chrome' is not found at /opt/google/chrome/chrome"
PANNE = "╔═══╗\n║ Host system is missing dependencies to run browsers. ║\n║ sudo install ║\n╚═══╝"


class Poste:
    """Joue Playwright sur un poste où certains navigateurs s'ouvrent.

    Attributes:
        essayes: Les navigateurs demandés, dans l'ordre.
    """

    def __init__(self, erreurs: dict[str | None, str]) -> None:
        """Prépare le poste.

        Args:
            erreurs: Ce que répond chaque navigateur qui ne s'ouvre pas.
        """
        self.chromium = self
        self.essayes: list[str | None] = []
        self._erreurs = erreurs

    def launch(self, *, channel: str | None, args: object) -> str:
        """Joue l'ouverture d'un navigateur.

        Args:
            channel: Le navigateur.
            args: Ses réglages, sans effet ici.

        Returns:
            De quoi reconnaître celui qui s'est ouvert.

        Raises:
            Error: Il ne s'ouvre pas.
        """
        del args
        self.essayes.append(channel)
        if channel in self._erreurs:
            raise Error(self._erreurs[channel])
        return f"ouvert : {channel}"


@pytest.mark.parametrize(
    ("erreurs", "nom", "essais"),
    [
        ({}, "Chromium", 1),
        ({None: MANQUE}, "Google Chrome", 2),
        ({None: PANNE, "chrome": AILLEURS}, "Microsoft Edge", 3),
    ],
)
def test_le_premier_qui_s_ouvre_est_pris(
    erreurs: dict[str | None, str], nom: str, essais: int
) -> None:
    poste = Poste(erreurs)
    assert ouvrir(cast("Playwright", poste))[0] == nom
    assert len(poste.essayes) == essais


@pytest.mark.parametrize(
    ("erreurs", "code", "raison"),
    [
        ({None: MANQUE, "chrome": AILLEURS, "msedge": AILLEURS}, ABSENT, "aucun navigateur"),
        # Télécharger le navigateur prévu suffit, même si celui du poste est en panne.
        ({None: MANQUE, "chrome": PANNE, "msedge": AILLEURS}, ABSENT, "Google Chrome ne s'ouvre"),
        (
            {None: PANNE, "chrome": AILLEURS, "msedge": "autre"},
            EN_PANNE,
            r"^Chromium ne s'ouvre pas : Host system is missing .* browsers\. sudo install$",
        ),
    ],
)
def test_sans_navigateur_la_raison_est_dite(
    erreurs: dict[str | None, str],
    code: int,
    raison: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    poste: Any = Poste(erreurs)
    with pytest.raises(NavigateurAbsentError, match=raison) as levee:
        ouvrir(poste)
    assert levee.value.code == code

    class Lancement:
        """Joue « sync_playwright »."""

        def __enter__(self) -> Any:  # noqa: ANN401
            """Donne le poste.

            Returns:
                Le poste du test.
            """
            return poste

        def __exit__(self, *fin: object) -> None:
            """Ne fait rien.

            Args:
                *fin: Ce qui a arrêté le bloc.
            """

    monkeypatch.setattr(navigateur, "sync_playwright", Lancement)
    assert navigateur.principal() == code
    assert capsys.readouterr().out.strip() == str(levee.value)


@pytest.mark.parametrize(
    ("valeur", "nombre", "unite"),
    [
        ("12,5 kg", "12,5", "kg"),
        ("1\u202f250\u00a0km/h", "1\u202f250", "km/h"),
        ("-18 °C", "-18", "°C"),
        ("12,5", "12,5", ""),
        ("Awa Koné", "Awa Koné", ""),
        ("31/01/2026", "31/01/2026", ""),
    ],
)
def test_une_unite_se_separe_de_son_nombre(valeur: str, nombre: str, unite: str) -> None:
    assert gestes._separer_l_unite(valeur) == (nombre, unite)  # pyright: ignore[reportPrivateUsage]
