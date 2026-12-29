"""Comparaison des réponses aux contrats."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.testclient import TestClient

from app.contrats.commun import Probleme
from app.erreurs import repondre
from tests import conformite
from tests.donnees import navigateur

CONTRAT = """openapi: 3.1.0
info: { title: Essai, version: 0.1.0 }
paths:
  /api/fiches/{id}:
    get:
      operationId: lireFiche
      responses:
        200:
          description: La fiche.
          content: { application/json: { schema: { $ref: "#/components/schemas/Fiche" } } }
        default: { $ref: "./commun.yaml#/components/responses/Erreur" }
    delete:
      operationId: supprimerFiche
      responses:
        "204": { description: C'est fait. }
  /api/fiches/total:
    get:
      operationId: compterFiches
      responses:
        "200":
          description: Le total.
          content: { application/json: { schema: { type: integer } } }
  /api/fiches/page/{numero}:
    parameters: [{ name: numero, in: path, required: true, schema: { type: integer } }]
    get:
      operationId: imprimerFiches
      responses:
        2XX:
          description: Une image, un tableau, ou ce que l'on veut.
          content: { image/*: {}, text/csv; charset=utf-8: {}, application/json: {} }
components:
  schemas:
    Fiche:
      type: object
      required: [montant, ouverte]
      additionalProperties: false
      properties:
        montant: { type: string, format: decimal }
        ouverte: { type: string, format: date-time }
        ouvre: { type: string, format: time-local }
        seance: { type: string, format: date-time-local }
        voisine: { $ref: "#/components/schemas/Fiche" }
"""

COMMUN = """paths: {}
components:
  responses:
    Erreur:
      description: Erreur.
      content: { application/problem+json: { schema: { $ref: "#/components/schemas/Probleme" } } }
  schemas:
    Probleme: { type: object, required: [detail], properties: { detail: { type: string } } }
"""

BONNE = {"montant": "12.50", "ouverte": "2026-01-31T08:00:00Z"}


@pytest.fixture
def contrats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remplace les contrats du projet par deux contrats d'essai.

    Args:
        tmp_path: Dossier temporaire du test.
        monkeypatch: Outil de pytest, qui remet tout à la fin.

    Yields:
        Rien : les contrats sont lus à la demande, et oubliés à la fin.
    """
    (tmp_path / "fiches.yaml").write_text(CONTRAT, encoding="utf-8")
    (tmp_path / "commun.yaml").write_text(COMMUN, encoding="utf-8")
    monkeypatch.setattr(conformite, "CONTRATS", tmp_path)
    _oublier()
    yield
    _oublier()


def _oublier() -> None:
    """Oublie les contrats déjà lus."""
    for lecture in (conformite.lire_les_contrats, conformite.operations, conformite.registre):
        lecture.cache_clear()


def devant(reponse: Response, module: str = "app.essai") -> TestClient:
    """Ouvre un navigateur devant une application qui répond toujours la même chose.

    Args:
        reponse: Sa réponse.
        module: Fichier Python où ses routes sont censées être.

    Returns:
        Le navigateur.
    """

    def route() -> Response:
        """Répond toujours la même chose.

        Returns:
            La réponse.
        """
        return reponse

    # Seules les routes de l'application sont comparées.
    route.__module__ = module
    api = FastAPI()
    for chemin in ("/api/fiches/{id}", "/api/fiches/total", "/api/ailleurs", "/api/fiches/page/1"):
        api.add_api_route(chemin, route, methods=["GET", "DELETE"])
    return navigateur(api)


@pytest.mark.usefixtures("contrats")
def test_une_reponse_promise_passe() -> None:
    assert devant(JSONResponse(BONNE | {"voisine": BONNE})).get("/api/fiches/1").is_success
    locales = {"ouvre": "08:00", "seance": "2026-01-31T08:00"}
    assert devant(JSONResponse(BONNE | locales)).get("/api/fiches/1").is_success
    assert devant(Response(status_code=204)).delete("/api/fiches/1").is_success
    refus = Probleme(type="about:blank", title="Absent", status=404, detail="Plus là.")
    assert devant(repondre(refus)).get("/api/fiches/1").status_code == 404
    # Une adresse fixe passe avant celle qui prend n'importe quel mot.
    assert devant(JSONResponse(3)).get("/api/fiches/total").json() == 3
    # Aucun contrat ne parle de celle-ci.
    assert devant(PlainTextResponse("ok")).get("/api/ailleurs").text == "ok"


@pytest.mark.usefixtures("contrats")
@pytest.mark.parametrize(
    ("reponse", "ecart"),
    [
        (JSONResponse(BONNE | {"secret": 1}), "'secret' was unexpected"),
        (JSONResponse({"montant": "12.50"}), "'ouverte' is a required property"),
        (JSONResponse(BONNE | {"montant": 12.5}), r"à « \$.montant » : 12.5 is not of type"),
        (JSONResponse(BONNE | {"montant": "douze"}), "is not a 'decimal'"),
        (JSONResponse(BONNE | {"montant": "NaN"}), "is not a 'decimal'"),
        (JSONResponse(BONNE | {"ouverte": "2026-01-31T08:00:00"}), "is not a 'date-time'"),
        (JSONResponse(BONNE | {"ouvre": "08:00:00"}), "is not a 'time-local'"),
        (JSONResponse(BONNE | {"ouvre": "25:00"}), "is not a 'time-local'"),
        (JSONResponse(BONNE | {"seance": "2026-01-31 08:00"}), "is not a 'date-time-local'"),
        (JSONResponse(BONNE | {"seance": "2026-02-30T08:00"}), "is not a 'date-time-local'"),
        (JSONResponse(BONNE | {"voisine": {}}), r"à « \$.voisine »"),
        (JSONResponse(BONNE, status_code=202), "les réponses prévues sont 200, default"),
        (PlainTextResponse("Erreur", status_code=500), "son type est « text/plain »"),
        (JSONResponse({}, status_code=500), "son type est « application/json »"),
    ],
)
def test_une_reponse_imprevue_fait_echouer_le_test(reponse: Response, ecart: str) -> None:
    with pytest.raises(AssertionError, match=ecart) as echec:
        devant(reponse).get("/api/fiches/1")
    assert "GET /api/fiches/{id} répond" in str(echec.value)
    assert "contrats/fiches.yaml" in str(echec.value)


@pytest.mark.usefixtures("contrats")
def test_une_reponse_vide_reste_vide() -> None:
    with pytest.raises(AssertionError, match="les réponses prévues sont 204"):
        devant(JSONResponse(BONNE)).delete("/api/fiches/1")


@pytest.mark.usefixtures("contrats")
@pytest.mark.parametrize("genre", ["image/png", "text/csv; charset=utf-8", "application/json"])
def test_un_contrat_peut_rester_large(genre: str) -> None:
    fichier = Response(b"{}", status_code=206, media_type=genre)
    assert devant(fichier).get("/api/fiches/page/1").status_code == 206
    imprimer = next(o for o in conformite.operations() if o.chemin.endswith("{numero}"))
    assert [parametre["name"] for parametre in imprimer.description["parameters"]] == ["numero"]


@pytest.mark.usefixtures("contrats")
def test_la_route_d_un_test_n_est_pas_comparee() -> None:
    # Un module du projet peut porter le nom qu'un test du socle donne à sa propre route.
    ouverte = devant(JSONResponse("awa"), module="tests.test_secours")
    assert ouverte.get("/api/fiches/1").json() == "awa"
