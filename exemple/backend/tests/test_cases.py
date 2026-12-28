"""Lecture d'une case écrite par une personne : ce qui se comprend, et ce qui se refuse."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum

import pytest

from app.tableur.cases import CaseRefuseeError, choisir_la_lecture, est_vide, simplifier


class Salle(StrEnum):
    """Une salle de cinéma."""

    GRANDE = "grande_salle"
    ETE = "ete"


NOMS = {"grande_salle": "Grande salle", "ete": "Plein air d'été"}


def lire(genre: object, case: object) -> object:
    """Lit une case.

    Args:
        genre: Type du champ.
        case: Ce qui y est écrit.

    Returns:
        La valeur.
    """
    lecture = choisir_la_lecture({genre, type(None)}, NOMS)
    assert lecture is not None
    return lecture(case)


@pytest.mark.parametrize(
    ("genre", "case", "valeur"),
    [
        (str, "  Le Père Noël ", "Le Père Noël"),
        (str, 12.0, "12"),
        (str, 12.5, "12,5"),
        (str, 1e15, "1000000000000000"),
        (str, date(2026, 1, 5), "05/01/2026"),
        (str, datetime(2026, 1, 5, 20, 30), "05/01/2026 20:30"),  # noqa: DTZ001
        (str, time(20, 30), "20:30"),
        (str, time(20, 30, 15), "20:30:15"),
        (str, timedelta(hours=26), "26:00"),
        (str, timedelta(hours=1, minutes=5, seconds=9), "1:05:09"),
        (str, "Rue 12\nCocody", "Rue 12\nCocody"),
        (str, True, "Oui"),
        (int, 120.0, 120),
        (int, "1 250", 1250),
        (int, "1\u202f250", 1250),
        (int, "-3", -3),
        (Decimal, 1250.5, Decimal("1250.5")),
        (Decimal, 0.1 + 0.2, Decimal("0.3")),
        (Decimal, "1 250,50", Decimal("1250.50")),
        (Decimal, "1250.50", Decimal("1250.50")),
        (Decimal, "0,125", Decimal("0.125")),
        (Decimal, "-0.125", Decimal("-0.125")),
        (date, date(2026, 12, 31), date(2026, 12, 31)),
        (date, datetime(2026, 12, 31), date(2026, 12, 31)),  # noqa: DTZ001
        (date, "31/12/2026", date(2026, 12, 31)),
        (date, "3/4/2026", date(2026, 4, 3)),
        (date, "2026-12-31", date(2026, 12, 31)),
        (bool, "OUI", True),
        (bool, "non", False),
        (bool, True, True),
        (Salle, "Grande salle", Salle.GRANDE),
        (Salle, "plein air d’ete", Salle.ETE),
        (Salle, "grande_salle", Salle.GRANDE),
    ],
)
def test_lit_ce_qui_se_comprend(genre: object, case: object, valeur: object) -> None:
    lu = lire(genre, case)
    assert lu == valeur
    assert type(lu) is type(valeur)


@pytest.mark.parametrize(
    ("genre", "case", "raison"),
    [
        (int, 12.5, "nombre entier"),
        (int, "douze", "nombre entier"),
        (int, True, "nombre entier"),
        (int, float("inf"), "nombre entier"),
        (int, timedelta(hours=26), "nombre entier"),
        (Decimal, float("inf"), "sans unité"),
        (str, float("inf"), "trop grand"),
        (str, "Awa\0", "caractère invisible"),
        (Salle, "ete\0", "caractère invisible"),
        (Decimal, "1.250", "deux façons"),
        (Decimal, "1,250", "deux façons"),
        (Decimal, "1.250,50", "sans unité"),
        (Decimal, "3000 FCFA", "sans unité"),
        (Decimal, "NaN", "sans unité"),
        (date, 46000.0, "31/12/2026"),
        (date, "31/02/2026", "calendrier"),
        (date, "31/12/26", "31/12/2026"),
        (date, datetime(2026, 1, 5, 20, 30), "sans heure"),  # noqa: DTZ001
        (bool, "peut-être", "Oui ou Non"),
        (bool, 1.0, "Oui ou Non"),
        (Salle, "Petite", "Grande salle, Plein air d'été"),
    ],
)
def test_refuse_ce_qui_ne_se_comprend_pas(genre: object, case: object, raison: str) -> None:
    with pytest.raises(CaseRefuseeError, match=raison):
        lire(genre, case)


def test_deux_choix_qui_se_ressemblent_gardent_leur_nom_exact() -> None:
    lecture = choisir_la_lecture({Salle}, {"grande_salle": "Côté", "ete": "Cote"})
    assert lecture is not None
    assert lecture("Cote") is Salle.ETE
    with pytest.raises(CaseRefuseeError):
        lecture("COTE")


def test_un_type_qu_aucune_case_ne_remplit() -> None:
    assert choisir_la_lecture({bytes}, {}) is None


def test_un_titre_se_reconnait_malgre_ses_accents() -> None:
    assert simplifier(" Durée  de la SÉANCE * ") == simplifier("duree de la seance")


@pytest.mark.parametrize(("case", "vide"), [("", True), ("  ", True), (0.0, False), (False, False)])
def test_une_case_vide(case: object, *, vide: bool) -> None:
    assert est_vide(case) is vide
