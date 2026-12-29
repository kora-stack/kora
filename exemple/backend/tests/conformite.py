"""Compare ce que l'application répond à ce que ses contrats promettent.

Le navigateur simulé des tests (tests/donnees.py) passe chaque réponse à « comparer ». Un
champ oublié, en trop ou d'un autre genre fait donc échouer le test qui l'a reçu, sans rien
écrire de plus. Une adresse qu'aucun contrat ne décrit n'est pas comparée : c'est
« test_l_api_suit_ses_contrats » qui la refuse.

Un champ en trop n'est vu que si le contrat ferme l'objet, par « additionalProperties:
false ». Ceux que « kora module add » écrit le font.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urljoin

import yaml
from httpx2 import Response
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

CONTRATS = Path(__file__).parents[2] / "contrats"

METHODES = {"get", "post", "put", "patch", "delete"}
"""Méthodes qu'un contrat décrit. À côté d'elles, un chemin peut avoir d'autres clés."""

RACINE = "https://contrats.invalid/"
"""Début de l'adresse donnée à chaque contrat, pour suivre les renvois de l'un à l'autre.
Elle n'est jamais appelée : tout est lu dans le dossier contrats/."""

FORMATS = FormatChecker()
"""Formats contrôlés. « jsonschema » n'a ni les sommes d'argent ni les heures."""


@FORMATS.checks("decimal", raises=ArithmeticError)
def _est_une_somme(valeur: object) -> bool:
    """Dit si une valeur est un nombre décimal écrit en texte, comme « 12.50 ».

    Args:
        valeur: La valeur reçue. Le genre est contrôlé ailleurs : ici, seul un texte compte.

    Returns:
        Vrai si elle l'est.
    """
    return not isinstance(valeur, str) or Decimal(valeur).is_finite()


@FORMATS.checks("date-time", raises=ValueError)
def _est_une_heure(valeur: object) -> bool:
    """Dit si une valeur est une heure avec son fuseau.

    Args:
        valeur: La valeur reçue. Le genre est contrôlé ailleurs : ici, seul un texte compte.

    Returns:
        Vrai si elle l'est.
    """
    return not isinstance(valeur, str) or datetime.fromisoformat(valeur).tzinfo is not None


@FORMATS.checks("time-local", raises=ValueError)
def _est_une_heure_du_lieu(valeur: object) -> bool:
    """Dit si une valeur est une heure sans fuseau, à la minute, comme « 14:30 ».

    Args:
        valeur: La valeur reçue. Le genre est contrôlé ailleurs : ici, seul un texte compte.

    Returns:
        Vrai si elle l'est.
    """
    return not isinstance(valeur, str) or f"{time.fromisoformat(valeur):%H:%M}" == valeur


@FORMATS.checks("date-time-local", raises=ValueError)
def _est_un_jour_et_son_heure(valeur: object) -> bool:
    """Dit si une valeur est une date avec une heure sans fuseau, comme « 2026-03-12T20:30 ».

    Args:
        valeur: La valeur reçue. Le genre est contrôlé ailleurs : ici, seul un texte compte.

    Returns:
        Vrai si elle l'est.
    """
    if not isinstance(valeur, str):
        return True
    return datetime.fromisoformat(valeur).isoformat(timespec="minutes") == valeur


@dataclass(frozen=True)
class Operation:
    """Une adresse et une méthode qu'un contrat décrit.

    Attributes:
        contrat: Nom du fichier.
        methode: Comme « GET ».
        chemin: Comme « /api/factures/{id} ».
        description: Ce que le contrat en dit.
    """

    contrat: str
    methode: str
    chemin: str
    description: Mapping[str, Any]

    def reconnait(self, methode: str, chemin: str) -> bool:
        """Dit si une demande est pour elle.

        Args:
            methode: Méthode de la demande.
            chemin: Son chemin, sans ce qui suit le « ? ».

        Returns:
            Vrai si c'est elle.
        """
        motif = "[^/]+".join(re.escape(partie) for partie in re.split(r"\{\w+\}", self.chemin))
        return methode == self.methode and re.fullmatch(motif, chemin) is not None


@cache
def lire_les_contrats() -> dict[str, dict[str, Any]]:
    """Lit tous les contrats du projet, une seule fois.

    Returns:
        Leur contenu, par nom de fichier.
    """
    return {
        fichier.name: _en_texte(yaml.safe_load(fichier.read_text(encoding="utf-8")))
        for fichier in sorted(CONTRATS.glob("*.yaml"))
    }


def _en_texte(contenu: Any) -> Any:  # noqa: ANN401
    """Change en texte les clés que YAML lit comme des nombres, comme un code 200.

    Args:
        contenu: Un contrat, ou un morceau.

    Returns:
        Le même, avec des clés de texte partout.
    """
    if isinstance(contenu, dict):
        return {str(cle): _en_texte(v) for cle, v in cast("dict[object, object]", contenu).items()}
    if isinstance(contenu, list):
        return [_en_texte(element) for element in cast("list[object]", contenu)]
    return contenu


@cache
def operations() -> tuple[Operation, ...]:
    """Liste ce que les contrats décrivent.

    Returns:
        Les opérations, les adresses fixes d'abord : « /api/factures/total » n'est pas une
        facture nommée « total ».
    """
    trouvees = [
        Operation(nom, methode.upper(), chemin, _completer(description, methodes))
        for nom, contrat in lire_les_contrats().items()
        for chemin, methodes in contrat.get("paths", {}).items()
        for methode, description in methodes.items()
        if methode in METHODES
    ]
    return tuple(sorted(trouvees, key=lambda operation: operation.chemin.count("{")))


def _completer(description: Mapping[str, Any], methodes: Mapping[str, Any]) -> dict[str, Any]:
    """Ajoute à une opération les paramètres écrits pour tout son chemin.

    Args:
        description: Ce que le contrat dit de l'opération.
        methodes: Ce qu'il dit du chemin.

    Returns:
        L'opération, avec tous ses paramètres.
    """
    communs = [*methodes.get("parameters", []), *description.get("parameters", [])]
    return {**description, "parameters": communs}


def suivre(contrat: str, morceau: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    """Remplace un renvoi par ce qu'il vise.

    Args:
        contrat: Nom du contrat où est le morceau.
        morceau: Une partie du contrat, qui peut n'être qu'un « $ref ».

    Returns:
        Le contrat où mène le renvoi, et ce qu'il vise. Le morceau lui-même sans renvoi.
    """
    while "$ref" in morceau:
        renvoi = cast("str", morceau["$ref"])
        adresse, _, chemin = urljoin(RACINE + contrat, renvoi).partition("#")
        contrat = adresse.removeprefix(RACINE)
        vise: Any = lire_les_contrats()[contrat]
        for etape in unquote(chemin).split("/")[1:]:
            nom = etape.replace("~1", "/").replace("~0", "~")
            vise = cast("Any", vise[int(nom)] if isinstance(vise, list) else vise[nom])
        morceau = cast("Mapping[str, Any]", vise)
    return contrat, morceau


@cache
def registre() -> Registry[Any]:
    """Réunit les contrats, pour que « jsonschema » suive leurs renvois.

    Returns:
        Les contrats, chacun sous son adresse.
    """
    return Registry[Any]().with_resources(
        (RACINE + nom, Resource(contents=contrat, specification=DRAFT202012))
        for nom, contrat in lire_les_contrats().items()
    )


def valider(contrat: str, schema: Mapping[str, Any], valeur: Any) -> str | None:  # noqa: ANN401
    """Compare une valeur à la forme qu'un contrat décrit.

    Args:
        contrat: Nom du contrat où est la forme.
        schema: La forme.
        valeur: La valeur, telle que JSON la donne.

    Returns:
        L'écart le plus parlant, avec sa place, ou None s'il n'y en a pas.
    """
    # Un renvoi « #/… » se lit depuis le contrat qui le contient.
    entier = {"$id": RACINE + contrat, **lire_les_contrats()[contrat], "allOf": [schema]}
    controle = Draft202012Validator(entier, registry=registre(), format_checker=FORMATS)
    try:
        controle.validate(valeur)  # pyright: ignore[reportUnknownMemberType]
    except ValidationError as ecart:
        return f"à « {ecart.json_path} » : {ecart.message}"
    return None


def comparer(reponse: Response) -> None:
    """Compare une réponse à son contrat. Un écart fait échouer le test.

    Args:
        reponse: La réponse reçue.

    Raises:
        AssertionError: Le contrat ne prévoit pas cette réponse. Le message dit quel contrat,
            et où est l'écart.
    """
    demande = reponse.request
    trouvees = [o for o in operations() if o.reconnait(demande.method, demande.url.path)]
    if not trouvees:
        return
    operation = trouvees[0]
    ecart = _ecart(operation, reponse)
    if ecart is not None:
        raise AssertionError(
            f"{operation.methode} {operation.chemin} répond {reponse.status_code}, mais "
            f"contrats/{operation.contrat} ne le prévoit pas ainsi : {ecart}"
        )


def _ecart(operation: Operation, reponse: Response) -> str | None:
    """Cherche ce qui sépare une réponse de ce qui est promis.

    Args:
        operation: Ce que le contrat décrit.
        reponse: La réponse reçue.

    Returns:
        L'écart, en clair, ou None.
    """
    prevues = operation.description["responses"]
    code = str(reponse.status_code)
    if code not in prevues and f"{code[0]}XX" in prevues:
        code = f"{code[0]}XX"
    # « default » décrit les erreurs : une réussite imprévue ne s'y range pas.
    if code not in prevues and (reponse.status_code < 400 or "default" not in prevues):
        return f"les réponses prévues sont {', '.join(prevues)}"
    contrat, prevue = suivre(operation.contrat, prevues.get(code) or prevues["default"])
    contenu = reponse.read()
    formes = prevue.get("content")
    if formes is None:
        return "elle doit être vide" if contenu else None
    genre = reponse.headers.get("content-type", "").partition(";")[0]
    # Un contrat peut écrire « image/* », ou préciser « text/csv; charset=utf-8 ».
    decrits = {nom.partition(";")[0].strip(): forme for nom, forme in formes.items()}
    forme = decrits.get(genre, decrits.get(genre.partition("/")[0] + "/*", decrits.get("*/*")))
    if forme is None:
        return f"son type est « {genre} », et non « {', '.join(formes)} »"
    if not genre.endswith("json"):
        return None
    return valider(contrat, forme.get("schema", {}), reponse.json())
