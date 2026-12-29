"""Lecture d'une case écrite par une personne : ce qui se comprend, et ce qui se refuse."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum

import pytest
from pydantic import NaiveDatetime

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
        (time, time(14, 30), time(14, 30)),
        (time, time(14, 29, 59, 942000), time(14, 30)),
        (time, timedelta(hours=14, minutes=30), time(14, 30)),
        (time, "14:30", time(14, 30)),
        (time, "14h30", time(14, 30)),
        (time, "8 h", time(8)),
        (time, "14\u00a0h\u00a030", time(14, 30)),
        (NaiveDatetime, datetime(2026, 3, 12, 20, 30), datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        (NaiveDatetime, "12/03/2026 20:30", datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        (NaiveDatetime, "12/03/2026 à 20 h 30", datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        (NaiveDatetime, "12/03/2026 à 0 h 00", datetime(2026, 3, 12)),  # noqa: DTZ001
        (NaiveDatetime, "2026-03-12T20:30", datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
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
    ("case", "valeur"),
    [
        ("12,125", "12.125"),
        ("-0,125", "-0.125"),
        ("0.125", "0.125"),
        ("1 250,5", "1250.5"),
        (12.125, "12.125"),
    ],
)
def test_un_nombre_se_lit_comme_a_la_page(case: object, valeur: str) -> None:
    lire_le_poids = choisir_la_lecture({Decimal}, {}, 3)
    assert lire_le_poids
    assert lire_le_poids(case) == Decimal(valeur)


def test_le_point_d_un_nombre_reste_ambigu() -> None:
    lire_le_poids = choisir_la_lecture({Decimal}, {}, 3)
    assert lire_le_poids
    for ecrit, raison in (("1.250", "1250, ou 1,25"), ("12 kg", "sans unité")):
        with pytest.raises(CaseRefuseeError, match=raison):
            lire_le_poids(ecrit)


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
        (time, "25:00", "n'existe pas"),
        (time, "midi", "14:30"),
        (time, 0.5, "14:30"),
        (time, time(14, 30, 15), "sans les secondes"),
        (time, timedelta(hours=30), "14:30"),
        (time, datetime(2026, 1, 5, 20, 30), "sans date"),  # noqa: DTZ001
        (NaiveDatetime, date(2026, 3, 12), "heure manque"),
        (NaiveDatetime, "12/03/2026", "heure manque"),
        (NaiveDatetime, "31/02/2026 20:30", "calendrier"),
        (NaiveDatetime, "12/03/2026 25:00", "n'existe pas"),
        (NaiveDatetime, "demain", "31/12/2026 20:30"),
        (NaiveDatetime, datetime(2026, 3, 12, 20, 30, 15), "sans les secondes"),  # noqa: DTZ001
        (NaiveDatetime, datetime.max, "sans les secondes"),  # noqa: DTZ901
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


@pytest.mark.parametrize(
    ("case", "attendus"),
    [
        ("Grande salle", [Salle.GRANDE]),
        ("plein air d'ete ; Grande salle", [Salle.ETE, Salle.GRANDE]),
        ("Grande salle\nPlein air d'été,", [Salle.GRANDE, Salle.ETE]),
    ],
)
def test_plusieurs_choix_tiennent_dans_une_case(case: str, attendus: list[Salle]) -> None:
    lecture = choisir_la_lecture({list[Salle], type(None)}, NOMS)
    assert lecture is not None
    assert lecture(case) == attendus


def test_plusieurs_choix_disent_lequel_n_existe_pas() -> None:
    lecture = choisir_la_lecture({list[Salle]}, NOMS)
    assert lecture is not None
    with pytest.raises(
        CaseRefuseeError, match=r"« Petite » n'est pas dans la liste\..*Une virgule"
    ):
        lecture("Grande salle, Petite")


def test_deux_choix_qu_excel_prend_pour_un_nombre() -> None:
    lecture = choisir_la_lecture({list[Salle]}, {"grande_salle": "1", "ete": "10"})
    assert lecture is not None
    assert lecture(10.0) == [Salle.ETE]
    assert lecture("1 ; 10") == [Salle.GRANDE, Salle.ETE]
    # « 1,10 » tapé dans Excel en français : le fichier ne garde que 1,1.
    with pytest.raises(CaseRefuseeError, match=r"a lu un nombre.*« 1 ; 10 »"):
        lecture(1.1)


def test_un_type_qu_aucune_case_ne_remplit() -> None:
    assert choisir_la_lecture({bytes}, {}) is None


def test_un_titre_se_reconnait_malgre_ses_accents() -> None:
    assert simplifier(" Durée  de la SÉANCE * ") == simplifier("duree de la seance")
    assert simplifier("L’ŒUF") == simplifier("l'oeuf")


@pytest.mark.parametrize(("case", "vide"), [("", True), ("  ", True), (0.0, False), (False, False)])
def test_une_case_vide(case: object, *, vide: bool) -> None:
    assert est_vide(case) is vide
