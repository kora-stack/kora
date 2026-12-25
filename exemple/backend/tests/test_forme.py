"""Ce que les types des contrats refusent de convertir."""

from datetime import date
from decimal import Decimal
from typing import Annotated

import pytest
from pydantic import Field, ValidationError

from app.forme import Forme


class Saisie(Forme):
    """Un champ de chaque genre, écrit comme « kora gen » l'écrit."""

    somme: Decimal = Decimal(0)
    remise: Decimal | None = None
    jour: date | None = None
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
        ("nombre", 12, 12),
        ("rang", None, None),
        ("oui", True, True),
        ("texte", "yes", "yes"),
    ],
)
def test_l_ecriture_du_contrat_passe(champ: str, recue: object, gardee: object) -> None:
    assert getattr(Saisie.model_validate({champ: recue}), champ) == gardee
