"""Attaques simulées contre toutes les routes, y compris celles des modules du projet.

La liste vient des contrats : une route ajoutée est attaquée sans rien écrire de plus.
"""

import json
import re
from collections.abc import Callable, Iterator
from itertools import chain
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response

from app.comptes.acces import CONNEXION, DROIT, Acces
from app.droits.modeles import ADMINISTRATEUR
from app.droits.politique import CONNECTE, PUBLIQUE
from app.modules.registre import MODULES
from tests.attaques import PEU_PROFONDE, Demande, exemple, ordinaire, pieges
from tests.conformite import Operation, operations, valider
from tests.donnees import creer_role
from tests.scene import EMAIL, Scene, connecter

INDISCRETIONS = ("Traceback", "sqlalchemy", "asyncpg", 'File "', str(Path(__file__).parents[1]))
"""Morceaux de détails techniques, qui aideraient à préparer une autre attaque."""

ECRITES = {ecrite for mot in INDISCRETIONS for ecrite in (mot, json.dumps(mot)[1:-1])}
"""Les mêmes, et comme JSON les écrit : un guillemet y devient « \\" »."""

SECRETES = {"/api/compte/mot-de-passe", "/api/compte/double-authentification/activation"}
"""Adresses qui attendent un secret de la personne : aucun exemple ne serait juste."""


@pytest.fixture
def visite(scene: Scene) -> Iterator[TestClient]:
    """Ouvre l'application, avec les modules du projet.

    Args:
        scene: L'application.

    Yields:
        Un navigateur chez « acme », où personne n'est connecté.
    """
    # En développement, la double authentification n'est pas exigée.
    with scene.ouvrir(modules=MODULES, developpement=True) as navigateur:
        yield navigateur


def acces(scene: Scene) -> dict[tuple[str, str], str]:
    """Lit qui peut se servir de chaque route.

    Args:
        scene: L'application, déjà ouverte.

    Returns:
        Le droit que chaque route demande, ou PUBLIQUE, ou CONNECTE.
    """
    return {
        (methode, str(route.path)): dependance.dependency.nom
        for route in iter_route_contexts(scene.api.routes)
        for dependance in cast("list[Any]", getattr(route, "dependencies", []))
        if isinstance(dependance.dependency, Acces)
        for methode in cast("set[str]", getattr(route, "methods", None) or set())
    }


def envoyer(visite: TestClient, demande: Demande, **entetes: str) -> Response:
    """Envoie une demande.

    Args:
        visite: Le navigateur.
        demande: La demande.
        **entetes: En-têtes à remplacer.

    Returns:
        La réponse.
    """
    arguments = demande.arguments()
    arguments["headers"] |= entetes
    return visite.request(**arguments)


def test_un_exemple_suit_la_forme_du_contrat() -> None:
    # Un exemple refusé d'entrée arrêterait les pièges avant le code qu'ils visent.
    formes: list[dict[str, Any]] = [
        {"$ref": "#/components/schemas/Probleme"},
        {"type": ["string", "null"], "format": "decimal"},
        {"type": "string", "enum": ["a", "b"]},
        {"type": "string", "minLength": 12},
        {"type": "array", "minItems": 2, "items": {"type": "integer", "minimum": 5}},
        {"oneOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]},
        {"type": "object", "required": ["a"], "properties": {"a": {"type": "boolean"}}},
        {"type": ["null", "string"]},
        {"anyOf": [{"type": "null"}, {"type": "string", "format": "date"}]},
        {"type": "integer", "exclusiveMinimum": 3, "maximum": 4},
        {"type": "number", "exclusiveMaximum": 0},
        {"type": "string", "pattern": "^F-[0-9]+$", "examples": ["F-1"]},
        {"type": "array"},
        {"type": "object", "properties": {"libre": True}},
        {
            "required": ["a", "b", "c"],
            "properties": {"c": {"type": "string"}},
            "allOf": [
                {"type": "object", "properties": {"a": {"type": "string"}}},
                {"type": "object", "properties": {"b": {"type": "integer"}}},
            ],
        },
    ]
    for forme in formes:
        assert valider("commun.yaml", forme, exemple("commun.yaml", forme)) is None


def test_une_forme_qui_se_contient_a_un_exemple(monkeypatch: pytest.MonkeyPatch) -> None:
    ici = "#/components/schemas/"
    formes: dict[str, Any] = {
        "Dossier": {
            "type": "object",
            "required": ["nom", "enfants"],
            "properties": {
                "nom": {"type": "string"},
                "enfants": {"type": "array", "items": {"$ref": ici + "Dossier"}},
                "parent": {"$ref": ici + "Dossier"},
                "voisin": {"anyOf": [{"$ref": ici + "Dossier"}, {"type": "null"}]},
            },
        }
    }
    contrats = {"essai.yaml": {"components": {"schemas": formes}}}
    monkeypatch.setattr("tests.conformite.lire_les_contrats", lambda: contrats)
    dossier = {"$ref": ici + "Dossier"}
    assert exemple("essai.yaml", dossier) == {"nom": "a", "enfants": [], "voisin": None}
    assert valider("essai.yaml", dossier, exemple("essai.yaml", dossier)) is None


def test_les_pieges_visent_chaque_parametre_et_chaque_champ() -> None:
    demandes = list(
        pieges(
            Operation(
                "commun.yaml",
                "PUT",
                "/api/fiches/{id}",
                {
                    "parameters": [
                        {"name": "id", "in": "path", "schema": {"type": "string"}},
                        {"name": "version", "in": "query", "schema": {"type": "integer"}},
                        {"name": "x-site", "in": "header", "schema": {"type": "string"}},
                    ],
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"nom": {}}}
                            }
                        }
                    },
                },
            )
        )
    )
    dits = {demande.piege for demande in demandes}
    for place in ("id", "version", "x-site", "nom", "champ_de_trop"):
        assert f"SQL qui efface, dans « {place} »" in dits
    assert "corps très imbriqué" in dits
    assert not [demande for demande in demandes if "{" in demande.chemin]
    assert all("x-site" in demande.entetes for demande in demandes)


@pytest.mark.parametrize(
    ("contenu", "attendu"),
    [
        ({"schema": {"type": "array", "items": {"properties": {"nom": {}}}}}, [{"nom": "a\0b"}]),
        ({"schema": {"type": "string"}}, "a\0b"),
        ({"schema": {}, "example": {"nom": "F-1", "date": "2030-01-01"}}, None),
    ],
)
def test_les_pieges_suivent_la_forme_du_corps(contenu: dict[str, Any], attendu: object) -> None:
    description = {"requestBody": {"content": {"application/json": contenu}}}
    operation = Operation("commun.yaml", "POST", "/api/fiches", description)
    recus = [json.loads(d.corps or b"") for d in pieges(operation) if "« " in d.piege]
    # L'exemple du contrat passe avant celui que la forme donnerait.
    assert (attendu or {"nom": "a\0b", "date": "2030-01-01"}) in recus


def test_chaque_demande_est_un_nouvel_envoi() -> None:
    # Avec le même numéro, seule la première irait jusqu'à la base : les autres n'attaqueraient
    # que la garde contre les doublons.
    numero = {"name": "Idempotency-Key", "in": "header", "schema": {"format": "uuid"}}
    champs = {"schema": {"properties": {"nom": {"type": "string"}}}}
    description = {
        "parameters": [numero],
        "requestBody": {"content": {"application/json": champs}},
    }
    operation = Operation("commun.yaml", "POST", "/api/fiches", description)
    envoyees = [ordinaire(operation), *pieges(operation)]
    assert len({demande.entetes["Idempotency-Key"] for demande in envoyees}) == len(envoyees)


def test_une_demande_ordinaire_vise_un_element_qui_existe(scene: Scene, visite: TestClient) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    trouvees = {f"{o.methode} {o.chemin}": o for o in operations()}
    modifier = trouvees["PUT /api/roles/{cle}"]
    assert envoyer(visite, ordinaire(modifier)).status_code == 404
    connues = existants(visite, modifier)
    assert envoyer(visite, ordinaire(modifier, connues)).status_code == 204
    # Le compte visé n'est pas celui de la personne connectée, que la route protège.
    actif = trouvees["PUT /api/utilisateurs/{compte_id}/actif"]
    assert envoyer(visite, ordinaire(actif, existants(visite, actif))).status_code == 204


def test_sans_session_rien_ne_repond(scene: Scene, visite: TestClient) -> None:
    demandes = acces(scene)
    ouvertes = [
        f"{o.methode} {o.chemin} répond {reponse.status_code}"
        for o in operations()
        if demandes.get((o.methode, o.chemin)) != PUBLIQUE
        and (reponse := envoyer(visite, ordinaire(o))).status_code != 401
    ]
    assert ouvertes == []


def test_une_session_inventee_ne_vaut_rien(scene: Scene, visite: TestClient) -> None:
    demandes = acces(scene)
    for jeton in ("x" * 43, "' or '1'='1", "a" * 5000):
        visite.cookies.set("__Host-session", jeton, domain="acme.exemple.ci")
        for o in operations():
            if demandes.get((o.methode, o.chemin)) != PUBLIQUE:
                reponse = envoyer(visite, ordinaire(o))
                assert reponse.status_code == 401, f"{o.methode} {o.chemin}"
                assert reponse.json()["type"] == CONNEXION


def test_sans_droit_rien_ne_se_fait(scene: Scene, visite: TestClient) -> None:
    scene.inscrire(role=scene.faire(lambda base: creer_role(base, scene.acme, "Visiteur")))
    connecter(visite)
    demandes = acces(scene)
    gardees = [
        o for o in operations() if demandes.get((o.methode, o.chemin)) not in {PUBLIQUE, CONNECTE}
    ]
    assert gardees
    ouvertes = [
        f"{o.methode} {o.chemin} répond {reponse.status_code}"
        for o in gardees
        if (reponse := envoyer(visite, ordinaire(o))).status_code != 403
        or reponse.json()["type"] != DROIT
    ]
    assert ouvertes == []


def test_un_autre_site_ne_change_rien(scene: Scene, visite: TestClient) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    for o in operations():
        if o.methode != "GET":
            reponse = envoyer(visite, ordinaire(o), origin="https://pirate.example")
            assert reponse.status_code == 403, f"{o.methode} {o.chemin}"
    # La session n'a pas bougé : même la déconnexion a été refusée.
    assert visite.get("/api/session").json()["compte"]["email"] == EMAIL


def existants(visite: TestClient, operation: Operation) -> dict[str, str]:
    """Trouve de quoi viser un élément qui existe : sans lui, une route répondrait « absent ».

    Args:
        visite: Un navigateur où un administrateur est connecté.
        operation: Une route comme « PUT /api/factures/{id} ».

    Returns:
        La valeur de chaque paramètre trouvé, comme « id » et « version ».
    """
    connues: dict[str, str] = {}
    morceaux = re.split(r"/\{(\w+)\}", operation.chemin)
    for rang in range(1, len(morceaux), 2):
        debut = "".join(
            f"/{{{texte}}}" if n % 2 else texte for n, texte in enumerate(morceaux[:rang])
        )
        # « /api/factures » : c'est là que l'élément s'ajoute, et qu'il se retrouve.
        ici = {o.methode: o for o in operations() if o.chemin == debut}
        avant = lister(visite, ici, connues)
        rendu: object = None
        if "POST" in ici:
            reponse = envoyer(visite, ordinaire(ici["POST"], connues))
            rendu = reponse.json() if reponse.is_success and reponse.content else None
        nom = morceaux[rang]
        candidats = [rendu, *(e for e in lister(visite, ici, connues) if e not in avant), *avant]
        for candidat in candidats:
            valeurs = cast("dict[str, Any]", candidat) if isinstance(candidat, dict) else {}
            if (valeur := valeurs.get(nom, valeurs.get("id"))) is not None:
                connues[nom] = str(valeur)
                if "version" in valeurs:
                    connues["version"] = str(valeurs["version"])
                break
    return connues


def lister(
    visite: TestClient, ici: dict[str, Operation], connues: dict[str, str]
) -> list[dict[str, Any]]:
    """Lit les éléments d'une liste.

    Args:
        visite: Un navigateur connecté.
        ici: Les routes de la liste, par méthode.
        connues: Valeurs déjà trouvées.

    Returns:
        Les éléments, que la réponse soit une liste ou un objet qui en contient une.
    """
    if "GET" not in ici:
        return []
    reponse = envoyer(visite, ordinaire(ici["GET"], connues))
    if not reponse.is_success or "json" not in reponse.headers.get("content-type", ""):
        return []
    lu: Any = reponse.json()
    for valeur in cast("dict[str, Any]", lu).values() if isinstance(lu, dict) else [lu]:
        if isinstance(valeur, list):
            return [element for element in cast("list[Any]", valeur) if isinstance(element, dict)]
    return []


@pytest.mark.parametrize("operation", operations(), ids=lambda o: f"{o.methode} {o.chemin}")
def test_une_valeur_piegee_est_refusee_ou_sans_effet(
    scene: Scene,
    visite: TestClient,
    operation: Operation,
    record_property: Callable[[str, object], None],
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    connues = existants(visite, operation)
    juste = envoyer(visite, ordinaire(operation, connues))
    if juste.status_code in {400, 422} and operation.chemin not in SECRETES:
        # Les pièges s'arrêteraient au même endroit : le dire, plutôt que de laisser croire que
        # le code qui suit est éprouvé.
        record_property(
            PEU_PROFONDE,
            f"{operation.methode} {operation.chemin} refuse l'exemple du contrat : {juste.text}",
        )
    for demande in chain([ordinaire(operation, connues)], pieges(operation, connues)):
        reponse = envoyer(visite, demande)
        if reponse.status_code == 401:
            # La route a pu fermer la session. La suite doit l'atteindre, et non s'arrêter ici.
            connecter(visite)
            reponse = envoyer(visite, demande)
        dit = f"{demande.piege} : réponse {reponse.status_code}, {reponse.text[:300]}"
        assert reponse.status_code < 500, dit
        assert "envoi-deja-fait" not in reponse.text, dit
        assert not [mot for mot in ECRITES if mot in reponse.text], dit
        # Sans cela, un navigateur pourrait lire une réponse comme une page, et ses scripts.
        assert reponse.headers["x-content-type-options"] == "nosniff", dit
        assert "html" not in reponse.headers.get("content-type", ""), dit
        if connues and operation.methode != "GET" and reponse.status_code not in {400, 422}:
            # L'élément a changé, ou n'est plus là : la demande suivante en vise un autre.
            connues.update(existants(visite, operation))
