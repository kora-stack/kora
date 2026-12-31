"""Recherche d'un navigateur sur le poste, sans en ouvrir un."""

import json
from pathlib import Path
from types import TracebackType
from typing import Any, Self, cast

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
        profils: Leurs profils, dans le même ordre.
        notes: Ce que chaque profil disait au départ.
        fermes: Combien ont été refermés.
    """

    def __init__(self, erreurs: dict[str | None, str]) -> None:
        """Prépare le poste.

        Args:
            erreurs: Ce que répond chaque navigateur qui ne s'ouvre pas.
        """
        self.chromium = self
        self.browser = "ouvert"
        self.essayes: list[str | None] = []
        self.profils: list[Path] = []
        self.notes: list[Any] = []
        self.fermes = 0
        self._erreurs = erreurs

    def launch_persistent_context(
        self, user_data_dir: str, *, channel: str | None, args: object
    ) -> Self:
        """Joue l'ouverture d'un navigateur.

        Args:
            user_data_dir: Son profil.
            channel: Le navigateur.
            args: Ses réglages, sans effet ici.

        Returns:
            De quoi le reconnaître, et le refermer.

        Raises:
            Error: Il ne s'ouvre pas.
        """
        del args
        self.essayes.append(channel)
        self.profils.append(Path(user_data_dir))
        self.notes.append(json.loads((self.profils[-1] / "Local State").read_text("utf-8")))
        if channel in self._erreurs:
            raise Error(self._erreurs[channel])
        return self

    def __enter__(self) -> Self:
        """Donne le navigateur ouvert.

        Returns:
            Ce poste.
        """
        return self

    def __exit__(
        self,
        genre: type[BaseException] | None,
        erreur: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Le referme, tant que son profil est là.

        Args:
            genre: Sorte de l'erreur qui a arrêté le bloc.
            erreur: Cette erreur.
            trace: D'où elle vient.
        """
        assert self.profils[-1].is_dir()
        self.fermes += 1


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
    with ouvrir(cast("Playwright", poste)) as (trouve, _):
        assert trouve == nom
        assert poste.profils[-1].is_dir()
    assert len(poste.essayes) == essais
    assert poste.fermes == 1
    # Un profil neuf à chaque fois, et rien n'en reste sur le poste.
    assert len(set(poste.profils)) == essais
    assert not any(profil.exists() for profil in poste.profils)


def test_le_navigateur_n_essaie_pas_le_mot_de_passe_de_windows() -> None:
    poste = Poste({None: MANQUE, "chrome": AILLEURS})
    with ouvrir(cast("Playwright", poste)):
        pass
    # Sans cette note, chaque ouverture compte pour un mot de passe faux : au dixième, Windows
    # verrouille le compte de la personne. La date, lointaine, dit que la réponse vaut encore.
    note = {"os_password_blank": False, "os_password_last_changed": "15746918400000000"}
    assert poste.notes == [{"password_manager": note}] * 3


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
    with pytest.raises(NavigateurAbsentError, match=raison) as levee, ouvrir(poste):
        pass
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
    assert not any(profil.exists() for profil in poste.profils)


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
