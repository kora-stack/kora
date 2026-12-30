"""Attaques simulées contre toutes les routes, y compris celles des modules du projet.

La liste vient des contrats : une route ajoutée est attaquée sans rien écrire de plus.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from itertools import chain, pairwise
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI, Request
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app.comptes.acces import CONNEXION, DROIT, Acces
from app.droits.modeles import ADMINISTRATEUR
from app.droits.politique import CONNECTE, PUBLIQUE
from app.modules.registre import MODULES
from tests.attaques import (
    CORBEILLE,
    FICHIERS,
    LIEN,
    PEU_PROFONDE,
    VALEURS,
    envoyer,
    exemple,
    existants,
    ordinaire,
    pieges,
)
from tests.conformite import Operation, operations, valider
from tests.donnees import creer_role
from tests.fichiers import JPEG
from tests.scene import EMAIL, Scene, connecter

INDISCRETIONS = ("Traceback", "sqlalchemy", "asyncpg", 'File "', str(Path(__file__).parents[1]))
"""Morceaux de détails techniques, qui aideraient à préparer une autre attaque."""

ECRITES = {ecrite for mot in INDISCRETIONS for ecrite in (mot, json.dumps(mot)[1:-1])}
"""Les mêmes, et comme JSON les écrit : un guillemet y devient « \\" »."""

SECRETES = {
    "/api/compte/cles",
    "/api/compte/double-authentification/activation",
    "/api/compte/mot-de-passe",
}
"""Adresses qui attendent un secret de la personne, ou la réponse de son appareil à un défi neuf :
aucun exemple ne serait juste. Leurs propres tests les éprouvent."""


@pytest.fixture
def visite(scene: Scene, tmp_path: Path) -> Iterator[TestClient]:
    """Ouvre l'application, avec les modules du projet.

    Args:
        scene: L'application.
        tmp_path: Reçoit ses fichiers. L'application livrée a toujours un dossier pour eux, même
            sans module.

    Yields:
        Un navigateur chez « acme », où personne n'est connecté.
    """
    donnees = tmp_path / "donnees"
    # En développement, la double authentification n'est pas exigée.
    with scene.ouvrir(modules=MODULES, developpement=True, donnees=donnees) as navigateur:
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
        {"type": "string", "format": "time-local"},
        {"type": "string", "format": "date-time-local"},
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


@pytest.mark.parametrize(
    "forme",
    [
        {"type": "string", "minLength": 6, "maxLength": 200},
        {"type": ["string", "null"], "maxLength": 200},
        {"type": ["integer", "null"], "minimum": -5, "maximum": 9007199254740991},
        {"type": "integer"},
        {"type": "string", "format": "date"},
        {"type": "string", "format": "date-time-local"},
        {"type": ["string", "null"], "format": "decimal"},
    ],
)
def test_un_champ_unique_a_chaque_fois_un_autre_exemple(forme: dict[str, Any]) -> None:
    exemples = [exemple("commun.yaml", forme | {"x-unique": True}) for _ in range(20)]
    assert len(set(exemples)) == len(exemples)
    for valeur in exemples:
        assert valider("commun.yaml", forme, valeur) is None


@pytest.mark.parametrize(
    ("genre", "bornes"),
    [
        ({"type": "integer"}, {"x-minimum": "1900", "x-maximum": "2100"}),
        ({"type": ["integer", "null"]}, {"x-maximum": "-10"}),
        ({"type": "integer"}, {"x-minimum": "0", "x-maximum": "99"}),
        ({"type": "string", "format": "decimal"}, {"x-minimum": "36.5", "x-maximum": "46.5"}),
        ({"type": ["string", "null"], "format": "decimal"}, {"x-minimum": "20"}),
    ],
)
def test_un_exemple_reste_entre_les_bornes_du_contrat(
    genre: dict[str, Any], bornes: dict[str, str]
) -> None:
    """Une borne est une note : seul le code du module la contrôle, et il refuserait l'exemple."""
    seuls = [exemple("commun.yaml", genre | bornes)]
    uniques = [exemple("commun.yaml", genre | bornes | {"x-unique": True}) for _ in range(60)]
    assert len(set(uniques)) == len(uniques)
    for valeur in seuls + uniques:
        assert valider("commun.yaml", genre, valeur) is None
        assert Decimal(bornes.get("x-minimum", "-Infinity")) <= Decimal(valeur)
        assert Decimal(valeur) <= Decimal(bornes.get("x-maximum", "Infinity"))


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


def test_chaque_champ_d_une_ligne_est_attaque() -> None:
    # Les billets d'une réservation. Sans lien vers un vrai film, tout serait refusé pour lui, et le
    # code qui lit la place ne verrait aucun piège.
    billet = {
        "properties": {
            "place": {"type": "string"},
            "film": {"type": "string", "format": "uuid", LIEN: "/api/films"},
        }
    }
    forme = {
        "properties": {"numero": {"type": "string"}, "billets": {"type": "array", "items": billet}}
    }
    description = {"requestBody": {"content": {"application/json": {"schema": forme}}}}
    operation = Operation("commun.yaml", "POST", "/api/reservations", description)
    film = "0192f0c1-0000-7000-8000-000000000001"
    demandes = {
        demande.piege: json.loads(demande.corps or b"")
        for demande in pieges(operation, {f"{LIEN} /api/films": film})
        if "« " in demande.piege
    }
    recu = demandes["SQL qui efface, dans « billets.0.place »"]
    assert recu["billets"][0]["place"] == VALEURS["SQL qui efface"]
    assert recu["billets"][0]["film"] == film
    assert "SQL qui efface, dans « billets.0.film »" in demandes
    assert "SQL qui efface, dans « billets.0.champ_de_trop »" in demandes
    # La liste entière reste piégée elle aussi, et les autres champs avec de vrais billets.
    assert demandes["SQL qui efface, dans « billets »"]["billets"] == VALEURS["SQL qui efface"]
    assert demandes["SQL qui efface, dans « numero »"]["billets"][0]["film"] == film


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


def test_un_lien_vers_soi_meme_ne_tourne_pas_sans_fin(monkeypatch: pytest.MonkeyPatch) -> None:
    # Écrit à la main, « le dossier parent » mène à la liste où le dossier s'ajoute.
    parent: dict[str, Any] = {"type": "string", "format": "uuid", LIEN: "/api/dossiers"}
    forme = {"properties": {"parent": parent}}
    corps = {"requestBody": {"content": {"application/json": {"schema": forme}}}}
    routes = [
        Operation("commun.yaml", "POST", "/api/dossiers", corps),
        Operation("commun.yaml", "PUT", "/api/dossiers/{id}", corps),
    ]
    monkeypatch.setattr("tests.attaques.operations", lambda: routes)
    api = FastAPI()

    def ajouter() -> dict[str, str]:
        """Ajoute un dossier.

        Returns:
            Son identifiant.
        """
        return {"id": "d1"}

    api.post("/api/dossiers")(ajouter)
    connues = existants(TestClient(api), routes[1])
    assert connues["id"] == "d1"
    # S'il peut manquer, il manque : le premier dossier n'a pas de parent, et aucun n'est le sien.
    parent["type"] = ["string", "null"]
    for route in routes:
        assert ordinaire(route, connues | {f"{LIEN} /api/dossiers": "d1"}).corps == (
            b'{"parent": null}'
        )


def test_un_champ_de_fichiers_recoit_un_vrai_fichier(monkeypatch: pytest.MonkeyPatch) -> None:
    # Avec un identifiant inventé, tout serait refusé avant le code que les pièges visent.
    adresse = "/api/fiches/fichiers/scan"
    champ = {"type": "array", "items": {"type": "string", "format": "uuid"}, FICHIERS: adresse}
    forme = {"properties": {"scan": champ}}
    json_recu = {"requestBody": {"content": {"application/json": {"schema": forme}}}}
    octets = {
        "requestBody": {"content": {"*/*": {"schema": {"type": "string", "format": "binary"}}}}
    }
    routes = [
        Operation("commun.yaml", "POST", "/api/fiches", json_recu),
        envoi := Operation("commun.yaml", "POST", adresse, octets),
        ouverture := Operation(
            "commun.yaml", "GET", "/api/fiches/{id}/fichiers/scan/{fichier}", {}
        ),
    ]
    monkeypatch.setattr("tests.attaques.operations", lambda: routes)
    api, recus = FastAPI(), list[object]()

    @api.get(adresse)
    def donner_les_regles() -> dict[str, Any]:
        """Dit que ce champ n'accepte que des photos.

        Returns:
            Ses limites.
        """
        return {"genres": [{"mime": "image/jpeg"}]}

    @api.post(adresse)
    async def recevoir(requete: Request) -> dict[str, str]:
        """Reçoit un fichier.

        Args:
            requete: La demande.

        Returns:
            Son identifiant.
        """
        recus.append((await requete.body(), requete.headers["x-nom-du-fichier"]))
        return {"id": "f1"}

    @api.post("/api/fiches")
    async def ajouter(requete: Request) -> dict[str, str]:
        """Ajoute une fiche.

        Args:
            requete: La demande.

        Returns:
            Son identifiant.
        """
        recus.append(await requete.json())
        return {"id": "e1"}

    visite = TestClient(api)
    assert existants(visite, ouverture) == {
        f"{FICHIERS} {adresse}": "f1",
        "id": "e1",
        "fichier": "f1",
    }
    assert recus == [(JPEG, "essai.jpg"), {"scan": ["f1"]}]
    # Sans rien savoir, la liste est vide : la demande reste juste.
    assert ordinaire(routes[0]).corps == b'{"scan": []}'
    juste = ordinaire(envoi, existants(visite, envoi))
    assert (juste.corps, juste.genre) == (JPEG, "image/jpeg")
    assert "fichier page web" in {demande.piege for demande in pieges(envoi)}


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


def test_une_corbeille_est_attaquee_avec_un_element_dedans(
    scene: Scene, visite: TestClient
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    for operation in operations():
        if operation.methode == "POST" and operation.chemin.endswith(CORBEILLE + "/{id}"):
            reponse = envoyer(visite, ordinaire(operation, existants(visite, operation)))
            assert reponse.is_success, f"{operation.chemin} : {reponse.text}"


def test_ce_qui_est_supprime_n_est_dans_aucune_autre_liste(
    scene: Scene, visite: TestClient
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    listes = [o for o in operations() if o.methode == "GET" and "{" not in o.chemin]
    for corbeille in (o for o in listes if o.chemin.endswith(CORBEILLE)):
        dedans = replace(corbeille, chemin=corbeille.chemin + "/{id}")
        supprime = existants(visite, dedans)["id"]
        montrent = {o.chemin for o in listes if supprime in envoyer(visite, ordinaire(o)).text}
        assert montrent == {corbeille.chemin}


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


@pytest.mark.parametrize("operation", operations(), ids=lambda o: f"{o.methode} {o.chemin}")
def test_une_valeur_piegee_est_refusee_ou_sans_effet(
    scene: Scene,
    visite: TestClient,
    operation: Operation,
    record_property: Callable[[str, object], None],
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    # Quelqu'un d'autre : personne ne se remplace soi-même.
    scene.inscrire("yao@exemple.ci")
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
    elif connues and operation.methode != "GET":
        # Comme plus bas. Un fichier ne se joint qu'une fois : sans un autre, la première demande de
        # la suite serait refusée, et rien ne le dirait.
        connues.update(existants(visite, operation))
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


@pytest.mark.parametrize("unique", [False, True])
@pytest.mark.parametrize(
    ("genre", "regle"), [("date", "x-apres"), ("date-time-local", "x-a-partir-de")]
)
def test_un_exemple_met_ses_dates_dans_l_ordre(genre: str, regle: str, *, unique: bool) -> None:
    jour = {"type": "string", "format": genre} | ({"x-unique": True} if unique else {})
    forme = {
        "type": "object",
        "properties": {
            "menage": jour | {regle: "depart"},
            "depart": jour | {regle: "arrivee"},
            "arrivee": jour,
        },
    }
    exemples = [exemple("commun.yaml", forme) for _ in range(20)]
    for element in exemples:
        assert element["arrivee"] < element["depart"] < element["menage"], element
    if unique:
        for champ in ("arrivee", "depart", "menage"):
            assert len({element[champ] for element in exemples}) == len(exemples)


def test_deux_exemples_ne_prennent_pas_la_meme_place() -> None:
    jour = {"type": "string", "format": "date-time-local"}
    forme = {
        "type": "object",
        "properties": {
            "salle": {"type": "string"},
            "debut": jour | {"x-sans-chevauchement": ["salle"]},
            "fin": jour | {"x-apres": "debut"},
        },
    }
    exemples = [exemple("commun.yaml", forme) for _ in range(20)]
    exemples.sort(key=lambda element: element["debut"])
    for premier, suivant in pairwise(exemples):
        assert premier["debut"] < premier["fin"] <= suivant["debut"]
