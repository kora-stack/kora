"""Prochaine fois d'un travail régulier, à l'heure du lieu."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import horloge as heure
from app.travaux.rythme import Jour, Mois, Rythme, Semaine
from tests.donnees import Horloge

ABIDJAN = ZoneInfo("Africa/Abidjan")
PARIS = ZoneInfo("Europe/Paris")


def le(jour: str) -> datetime:
    """Écrit un moment plus court.

    Args:
        jour: Le moment, à l'heure universelle, comme « 2026-03-28 07:00 ».

    Returns:
        Le même, avec son fuseau.
    """
    return datetime.fromisoformat(jour).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("rythme", "apres", "attendu"),
    [
        (Jour(7), "2026-03-02 06:59", "2026-03-02 07:00"),
        # À l'heure juste, c'est fait : la suivante est demain, pas tout de suite encore.
        (Jour(7), "2026-03-02 07:00", "2026-03-03 07:00"),
        (Jour(23, 59), "2026-12-31 23:59", "2027-01-01 23:59"),
        # Le 2 mars 2026 est un lundi.
        (Semaine(jour=1, heure=8), "2026-03-02 07:00", "2026-03-02 08:00"),
        (Semaine(jour=1, heure=8), "2026-03-02 08:00", "2026-03-09 08:00"),
        (Semaine(jour=7, heure=8), "2026-03-02 08:00", "2026-03-08 08:00"),
        (Mois(jour=5, heure=8), "2026-03-02 08:00", "2026-03-05 08:00"),
        (Mois(jour=1, heure=8), "2026-12-02 08:00", "2027-01-01 08:00"),
        # Le dernier jour, même en février.
        (Mois(jour=31, heure=18), "2026-02-02 08:00", "2026-02-28 18:00"),
        (Mois(jour=31, heure=18), "2026-02-28 18:00", "2026-03-31 18:00"),
    ],
)
def test_la_prochaine_fois(rythme: Rythme, apres: str, attendu: str) -> None:
    assert rythme.suivant(le(apres), ABIDJAN) == le(attendu)


def test_sept_heures_restent_sept_heures_apres_le_changement_d_heure() -> None:
    # À Paris, l'heure d'été commence le 29 mars 2026.
    assert Jour(7).suivant(le("2026-03-27 12:00"), PARIS) == le("2026-03-28 06:00")
    assert Jour(7).suivant(le("2026-03-28 12:00"), PARIS) == le("2026-03-29 05:00")
    # 2 h 30 n'existe pas ce jour-là : le travail se fait quand même, une fois.
    sautee = Jour(2, 30).suivant(le("2026-03-28 12:00"), PARIS)
    assert sautee == le("2026-03-29 01:30")
    assert Jour(2, 30).suivant(sautee, PARIS) == le("2026-03-30 00:30")


def test_une_heure_vecue_deux_fois_ne_donne_qu_un_travail() -> None:
    # Le 25 octobre 2026, Paris passe deux fois par 2 h 30.
    premiere = Jour(2, 30).suivant(le("2026-10-24 12:00"), PARIS)
    assert Jour(2, 30).suivant(premiere, PARIS) == le("2026-10-26 01:30")


def test_le_jour_est_celui_du_lieu() -> None:
    # Lundi 2 mars à 23 heures à Londres : déjà mardi à Tokyo.
    tokyo = ZoneInfo("Asia/Tokyo")
    assert Semaine(jour=2, heure=9).suivant(le("2026-03-02 23:00"), tokyo) == le("2026-03-03 00:00")


def test_refuse_ce_qui_n_existe_pas() -> None:
    for faux in (
        lambda: Jour(24),
        lambda: Jour(7, 60),
        lambda: Semaine(jour=0, heure=7),
        lambda: Semaine(jour=8, heure=7),
        lambda: Mois(jour=32, heure=7),
        lambda: Mois(jour=1, heure=-1),
    ):
        with pytest.raises(ValueError, match=r"must be|jour va de"):
            faux()


def test_aujourd_hui_est_le_jour_du_lieu(horloge: Horloge, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heure, "_lieu", ABIDJAN)
    horloge.avancer(timedelta(hours=15, minutes=15))
    assert heure.aujourd_hui() == date(2026, 1, 5)
    # 23 h 15 à Abidjan : déjà demain à Paris.
    heure.regler_le_lieu(PARIS)
    assert heure.aujourd_hui() == date(2026, 1, 6)


def test_un_moment_est_a_l_heure_du_lieu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heure, "_lieu", PARIS)
    assert heure.moment(date(2026, 1, 5), 8) == le("2026-01-05 07:00")
    assert heure.moment(date(2026, 7, 6), 8, 30) == le("2026-07-06 06:30")
    assert heure.moment(date(2026, 1, 5), 8).utcoffset() == timedelta(0)


def test_une_heure_du_lieu_designe_un_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(heure, "_lieu", PARIS)
    seance = datetime(2026, 3, 12, 20, 30)  # noqa: DTZ001
    assert heure.depuis_le_lieu(seance) == le("2026-03-12 19:30")
    assert heure.depuis_le_lieu(seance).utcoffset() == timedelta(0)
    assert heure.existe_au_lieu(seance)
    # Le 29 mars 2026, Paris passe de 2 h à 3 h : 2 h 30 n'existe pas.
    assert not heure.existe_au_lieu(datetime(2026, 3, 29, 2, 30))  # noqa: DTZ001
    assert heure.existe_au_lieu(datetime(2026, 3, 29, 3))  # noqa: DTZ001
    # Le 25 octobre, 2 h 30 arrive deux fois : c'est la première.
    double = datetime(2026, 10, 25, 2, 30)  # noqa: DTZ001
    assert heure.existe_au_lieu(double)
    assert heure.depuis_le_lieu(double) == le("2026-10-25 00:30")
    # Un rappel « deux heures avant » compte de vraies heures, même si l'horloge a sauté.
    matin = datetime(2026, 3, 29, 4)  # noqa: DTZ001
    rappel = heure.depuis_le_lieu(matin) - timedelta(hours=2)
    assert heure.au_lieu(rappel).strftime("%H:%M") == "01:00"
    # Une date très ancienne se contrôle aussi.
    assert heure.existe_au_lieu(datetime(1, 1, 1))  # noqa: DTZ001
    monkeypatch.setattr(heure, "_lieu", ABIDJAN)
    assert heure.existe_au_lieu(datetime(2026, 3, 29, 2, 30))  # noqa: DTZ001
