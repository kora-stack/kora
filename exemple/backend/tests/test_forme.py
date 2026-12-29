"""Ce que les types des contrats refusent de convertir."""

from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated

import pytest
from pydantic import Field, NaiveDatetime, ValidationError

from app.forme import Forme


class Saisie(Forme):
    """Un champ de chaque genre, écrit comme « kora gen » l'écrit."""

    somme: Decimal = Decimal(0)
    remise: Decimal | None = None
    jour: date | None = None
    ouvre: time | None = None
    seance: NaiveDatetime | None = None
    nombre: Annotated[int | None, Field(ge=0)] = None
    rang: Annotated[int, Field(ge=0)] | None = None
    oui: bool = False
    texte: str = ""


@pytest.mark.parametrize(
    ("champ", "valeurs"),
    [
        (
            "somme",
            [1250.0000000000000001, 12, True, "1_000.50", "\u0661\u0662", "1e3", " 1", "+1", ""],
        ),
        ("remise", [1.5, "1,5", ".5", "5."]),
        ("jour", [0, "1735689600", "20260131", "2026-01-31T00:00:00", ""]),
        ("ouvre", [870, "870", "1430", "8:05", "14:30:15", "14:30Z", "14:30+01:00", "24:00", ""]),
        (
            "seance",
            [
                0,
                "2026-03-12",
                "2026-03-12 20:30",
                "2026-03-12T20:30Z",
                "2026-03-12T20:30:15",
                "2026-02-30T20:30",
                datetime(2026, 3, 12, 20, 30, tzinfo=UTC),
            ],
        ),
        ("nombre", [True, "12", "1_000"]),
        ("rang", [False, "12"]),
        ("oui", [1, 0, "yes", "true", "oui"]),
    ],
)
def test_une_autre_ecriture_est_refusee(champ: str, valeurs: list[object]) -> None:
    for valeur in valeurs:
        with pytest.raises(ValidationError) as refus:
            Saisie.model_validate({champ: valeur})
        assert [erreur["loc"] for erreur in refus.value.errors()] == [(champ,)], valeur


@pytest.mark.parametrize(
    ("champ", "recue", "gardee"),
    [
        ("somme", "-1250.50", Decimal("-1250.50")),
        ("somme", Decimal("1.5"), Decimal("1.5")),
        ("remise", None, None),
        ("jour", "2026-01-31", date(2026, 1, 31)),
        ("jour", date(2026, 1, 31), date(2026, 1, 31)),
        ("ouvre", "14:30", time(14, 30)),
        ("ouvre", "14:30:00", time(14, 30)),
        ("ouvre", time(14, 30), time(14, 30)),
        ("seance", "2026-03-12T20:30", datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        ("seance", "2026-03-12T20:30:00", datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        ("seance", datetime(2026, 3, 12, 20, 30), datetime(2026, 3, 12, 20, 30)),  # noqa: DTZ001
        ("nombre", 12, 12),
        ("rang", None, None),
        ("oui", True, True),
        ("texte", "yes", "yes"),
    ],
)
def test_l_ecriture_du_contrat_passe(champ: str, recue: object, gardee: object) -> None:
    assert getattr(Saisie.model_validate({champ: recue}), champ) == gardee


def test_une_heure_se_rend_comme_elle_s_ecrit() -> None:
    # Sans les secondes : ce que l'API rend, elle le reprend tel quel, et la page aussi.
    recue = {"ouvre": "08:05", "seance": "2026-03-12T20:30"}
    rendue = Saisie.model_validate(recue).model_dump(mode="json")
    assert {nom: rendue[nom] for nom in recue} == recue
    assert Saisie().model_dump(mode="json")["seance"] is None
    # Le code Python garde ses propres valeurs.
    assert Saisie.model_validate(recue).model_dump()["ouvre"] == time(8, 5)
