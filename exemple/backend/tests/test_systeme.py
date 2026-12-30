"""Route /api/etat et conformité au contrat."""

import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, cast

import pytest
import yaml
from fastapi import Body, FastAPI
from fastapi.testclient import TestClient
from pydantic import Field, NaiveDatetime

from app.contrats.systeme import Etat, EtatDeLaBase
from app.principal import creer_api
from app.reglages import Reglages
from tests.conformite import CONTRATS, METHODES, lire_les_contrats
from tests.donnees import SECRET

# Ces textes expliquent le contrat sans rien imposer au code, comme toute note « x-… ».
DESCRIPTIF = {"title", "description", "summary"}


def test_etat_rend_l_heure_du_serveur(client: TestClient) -> None:
    reponse = client.get("/api/etat")

    assert reponse.status_code == 200
    etat = Etat.model_validate_json(reponse.content)
    assert etat.etat == "pret"
    # Aucune base n'est réglée ici : l'application répond quand même.
    assert etat.base is EtatDeLaBase.indisponible
    assert abs(datetime.now(UTC) - etat.heure) < timedelta(seconds=10)


def test_une_reponse_de_l_api_n_est_jamais_gardee(client: TestClient) -> None:
    assert client.get("/api/etat").headers["cache-control"] == "no-store"


def depouiller(forme: object) -> object:
    """Retire d'un schéma ce qui décrit sans contraindre.

    Deux schémas qui n'ont pas les mêmes textes peuvent ainsi être comparés.

    Args:
        forme: Un schéma JSON, ou un morceau de schéma.

    Returns:
        Le même schéma sans titre, description, résumé ni note « x-… », champs
        obligatoires triés.
    """
    if isinstance(forme, dict):
        resultat: dict[str, object] = {}
        for cle, valeur in cast("dict[str, object]", forme).items():
            # Une propriété peut s'appeler « title » : sa valeur est un schéma.
            if isinstance(valeur, str) and cle in DESCRIPTIF:
                continue
            if _est_une_note(cle, valeur):
                continue
            resultat[cle] = (
                sorted(cast("list[str]", valeur)) if cle == "required" else depouiller(valeur)
            )
        return _reecrire(resultat)
    if isinstance(forme, list):
        return [depouiller(element) for element in cast("list[object]", forme)]
    return forme


def _est_une_note(cle: str, valeur: object) -> bool:
    """Dit si une clé d'un schéma en est une note, que le code ne répète pas.

    Args:
        cle: La clé.
        valeur: Ce qu'elle porte. Un schéma, si une propriété s'appelle « x-… ».

    Returns:
        Vrai pour un texte (« x-lien »), un oui-non (« x-unique ») ou une liste (« x-unique-avec »).
    """
    return cle.startswith("x-") and isinstance(valeur, str | bool | list)


def _reecrire(forme: dict[str, object]) -> dict[str, object]:
    """Donne la même écriture à deux schémas qui veulent dire la même chose.

    FastAPI n'écrit ni une valeur qui peut manquer, ni une somme d'argent, comme les
    contrats.

    Args:
        forme: Un schéma, dont les morceaux sont déjà réécrits.

    Returns:
        Le schéma, tel qu'un contrat l'écrirait.
    """
    if isinstance(renvoi := forme.get("$ref"), str):
        # FastAPI range dans un seul document les formes que commun.yaml partage.
        # Si deux contrats donnent le même nom à une forme, il y met aussi celui du fichier. Il
        # coupe en deux celle qui est à la fois reçue et rendue.
        debut, _, nom = renvoi.partition("#")[2].rpartition("/")
        nom = re.sub(r"^app__contrats__.+__|-(Input|Output)$", "", nom)
        return forme | {"$ref": f"#{debut}/{nom}"}
    genre, choix = forme.get("type"), cast("list[object]", forme.get("anyOf", []))
    if isinstance(genre, list):
        genres = cast("list[object]", genre)
        return {
            "anyOf": [
                {"type": seul} if seul == "null" else _reecrire(forme | {"type": seul})
                for seul in genres
            ]
        }
    if genre == "string" and str(forme.get("format")).endswith("time-local"):
        # Le contrat dit que l'heure est celle du lieu. FastAPI ne connaît que « time ».
        return forme | {"format": str(forme["format"]).removesuffix("-local")}
    if genre == "string" and forme.get("format") == "decimal":
        # FastAPI n'annonce qu'un texte pour une somme d'argent qu'il rend.
        return {"type": "string"}
    if choix[:2] == [{"type": "number"}, {"type": "string"}]:
        # Pydantic annonce aussi un nombre pour une somme reçue, que Forme refuse.
        return {"type": "string"} if len(choix) == 2 else {"anyOf": choix[1:]}
    return forme


def routes(document: dict[str, Any]) -> dict[str, Any]:
    """Résume les routes d'un document OpenAPI.

    Args:
        document: Document OpenAPI, lu d'un contrat ou déduit du code.

    Returns:
        Pour chaque route, comme « get /api/etat », son nom, la forme de ce qu'elle
        reçoit et celle de ses réponses réussies.
    """
    formes = document.get("components", {}).get("schemas", {})

    def forme(contenu: dict[str, Any] | None) -> object:
        """Donne la forme d'un corps de demande ou de réponse.

        Args:
            contenu: Le corps décrit, ou None s'il n'y en a pas.

        Returns:
            Son schéma dépouillé, ou None.
        """
        if not contenu or "content" not in contenu:
            return None
        # Un fichier reçu ou rendu n'a pas de forme à comparer.
        schema = contenu["content"].get("application/json", {}).get("schema")
        if schema is None:
            return None
        fichier, _, nom = schema.get("$ref", "").partition("#/components/schemas/")
        if fichier:
            # Une forme commune à plusieurs contrats, comme « ./commun.yaml#/… ».
            communes = lire_les_contrats()[fichier.removeprefix("./")]
            return depouiller(communes["components"]["schemas"][nom])
        return depouiller(formes[nom] if nom else schema)

    resultat: dict[str, Any] = {}
    for chemin, methodes in document["paths"].items():
        for methode, operation in methodes.items():
            if methode not in METHODES:
                continue
            reussites = {
                code: forme(reponse)
                for code, reponse in operation["responses"].items()
                if code.startswith("2")
            }
            recu = forme(operation.get("requestBody"))
            resultat[f"{methode} {chemin}"] = (operation["operationId"], recu, reussites)
    return resultat


@pytest.mark.parametrize(
    ("genre", "schema"),
    [
        (str | None, {"type": ["string", "null"]}),
        (Annotated[str | None, Field(max_length=9)], {"type": ["string", "null"], "maxLength": 9}),
        (date | None, {"type": ["string", "null"], "format": "date"}),
        (time | None, {"type": ["string", "null"], "format": "time-local"}),
        (NaiveDatetime, {"type": "string", "format": "date-time-local"}),
        (Decimal, {"type": "string", "format": "decimal"}),
        (Decimal | None, {"type": ["string", "null"], "format": "decimal"}),
    ],
)
def test_deux_ecritures_d_un_meme_schema_se_valent(
    genre: object, schema: dict[str, object]
) -> None:
    api = FastAPI()

    def echo(valeur: object) -> object:
        """Rend ce qu'elle reçoit.

        Args:
            valeur: Une valeur du genre essayé.

        Returns:
            La même valeur.
        """
        return valeur

    echo.__annotations__ = {"valeur": Annotated[genre, Body()], "return": genre}
    api.post("/echo")(echo)

    _, recu, reussites = routes(api.openapi())["post /echo"]
    assert recu == depouiller(schema)
    assert reussites == {"200": depouiller(schema)}


def test_une_forme_commune_se_compare_par_son_nom() -> None:
    suivi = {"$ref": "#/components/schemas/Suivi"}
    assert depouiller({"$ref": "./commun.yaml#/components/schemas/Suivi"}) == suivi
    assert depouiller({"$ref": "./commun.yaml#/components/schemas/Probleme"}) != suivi
    # Reçue et rendue, FastAPI l'écrit deux fois.
    for sens in ("Input", "Output"):
        assert depouiller({"$ref": f"#/components/schemas/Suivi-{sens}"}) == suivi


def test_une_reponse_peut_etre_une_forme_commune() -> None:
    commune = {"$ref": "./commun.yaml#/components/schemas/ReglesDeFichier"}
    contenu = {"content": {"application/json": {"schema": commune}}}
    route = {"operationId": "a", "responses": {"200": contenu}}
    (_, _, reussites) = routes({"paths": {"/a": {"get": route}}})["get /a"]
    assert reussites["200"]["required"] == ["genres", "nombre", "taille"]


def test_une_note_du_contrat_n_impose_rien_au_code() -> None:
    assert depouiller({"type": "string", "x-lien": "clients"}) == {"type": "string"}
    assert depouiller({"type": "string", "x-unique": True}) == {"type": "string"}
    assert depouiller({"type": "string", "x-unique-avec": ["debut"]}) == {"type": "string"}
    # Une propriété qui porte ce nom reste comparée : sa valeur est un schéma.
    assert depouiller({"x-lien": {"type": "string"}}) == {"x-lien": {"type": "string"}}


def test_une_valeur_facultative_n_est_pas_une_valeur_obligatoire() -> None:
    assert depouiller({"type": ["string", "null"]}) != depouiller({"type": "string"})


def test_l_api_suit_ses_contrats() -> None:
    # Compare ce que disent les contrats à ce que FastAPI déduit du code : une
    # route oubliée, en trop ou d'une autre forme fait échouer le test.
    attendu: dict[str, Any] = {}
    for contrat in sorted(CONTRATS.glob("*.yaml")):
        attendu |= routes(yaml.safe_load(contrat.read_text(encoding="utf-8")))

    # Sans contrat trouvé, la comparaison suivante ne prouverait rien.
    assert attendu
    api = creer_api(Reglages(hote="127.0.0.1", port=1, secret=SECRET))
    assert routes(api.openapi()) == attendu
