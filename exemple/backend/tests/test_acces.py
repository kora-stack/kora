"""Chaque route dit qui peut s'en servir."""

import pytest
from fastapi import APIRouter, FastAPI

from app.comptes.acces import AccesNonDitError, connecte, droit, publique, verifier
from app.droits.catalogue import Droit, declarer
from app.principal import assembler, creer, creer_api
from app.reglages import Reglages
from tests.donnees import SECRET


async def lire_factures() -> str:
    """Répond à une route d'exemple.

    Returns:
        Un texte.
    """
    return "factures"


def test_les_routes_de_l_application_le_disent_toutes() -> None:
    verifier(creer_api(Reglages(hote="127.0.0.1", port=1, secret=SECRET)))


@pytest.mark.parametrize(
    "dependances",
    [[], [publique(), connecte()], [connecte(), droit("comptes.gerer")]],
    ids=["aucun", "deux", "deux aussi"],
)
def test_un_oubli_empeche_de_demarrer(api: FastAPI, dependances: list[object]) -> None:
    routeur = APIRouter(prefix="/api")
    routeur.add_api_route("/factures", lire_factures, dependencies=dependances)  # pyright: ignore[reportArgumentType]
    api.include_router(routeur)

    with pytest.raises(AccesNonDitError) as refus:
        assembler(api, Reglages(hote="127.0.0.1", port=1, secret=SECRET, developpement=True))

    message = str(refus.value)
    assert "GET /api/factures (backend/tests/test_acces.py:" in message
    for acces in ('droit("module.action")', "connecte()", "publique()"):
        assert f"dependencies=[{acces}]" in message


def test_un_droit_que_personne_ne_declare_empeche_de_demarrer(api: FastAPI) -> None:
    api.add_api_route("/api/factures", lire_factures, dependencies=[droit("factures.lire")])

    with pytest.raises(AccesNonDitError) as refus:
        verifier(api)
    message = str(refus.value)
    assert "GET /api/factures (backend/tests/test_acces.py:" in message
    assert "« factures.lire »" in message
    assert 'Droit("factures.lire", ' in message

    declarer(api, "Factures", [Droit("factures.lire", "Voir les factures")])
    verifier(api)


def test_un_acces_peut_se_donner_a_tout_un_routeur(api: FastAPI) -> None:
    routeur = APIRouter()
    routeur.add_api_route("/api/factures", lire_factures)
    api.include_router(routeur, dependencies=[connecte()])

    verifier(api)


def test_l_application_livree_demarre() -> None:
    assert creer(Reglages(hote="127.0.0.1", port=1, secret=SECRET, developpement=True))
