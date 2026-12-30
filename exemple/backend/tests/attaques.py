"""De quoi attaquer n'importe quelle route, d'après ce que son contrat attend.

« tests/test_attaques.py » s'en sert contre toutes les routes de l'application, y compris
celles des modules du projet : une route ajoutée est attaquée sans rien écrire de plus.
"""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

from fastapi.testclient import TestClient
from httpx2 import Response

from app import horloge
from app.droits.modeles import ADMINISTRATEUR
from app.formes import numeroter_une_forme
from tests.conformite import Operation, operations, suivre
from tests.fichiers import fichier_d_essai

TEXTES = {
    "SQL qui rend tout vrai": "' or '1'='1",
    "SQL qui efface": "'; drop table clients; --",
    "script": "<script>alert(1)</script>",
    "chemin de fichier": "../../../../etc/passwd",
    "modèle": "{{7*7}}${7*7}%s%n",
    # Un navigateur n'envoie pas d'adresse beaucoup plus longue.
    "texte long": "a" * 5_000,
    "caractère nul": "a\0b",
}
"""Valeurs piégées, écrites dans une adresse comme dans un champ."""

VALEURS: dict[str, Any] = {
    **TEXTES,
    # Un demi-caractère, que JSON accepte et qu'aucune base ne sait écrire.
    "caractère coupé": "a\ud800b",
    "texte énorme": "a" * 100_000,
    "nombre géant": 10**400,
    "nombre négatif": -(2**63) - 1,
    "nombre à virgule": 1e308,
    "rien": None,
    "liste": [[]],
    "objet": {"$ne": None},
    "oui": True,
}
"""Valeurs piégées d'un champ."""

CORPS = {
    "vide": b"",
    "coupé": b'{"a": ',
    "liste": b"[]",
    "texte": b'"a"',
    "pas un nombre": b'{"a": NaN}',
    "octets illisibles": b'{"a": "\xff\xfe"}',
    "très imbriqué": b"[" * 100_000,
}
"""Demandes entières qui ne sont pas ce que la route attend."""

PEU_PROFONDE = "attaque peu profonde"
"""Nom de ce que retient un test dont la demande ordinaire est refusée. tests/conftest.py le
montre à la fin."""

CORBEILLE = "/corbeille"
"""Fin de l'adresse où un module montre ce qui a été supprimé, comme « /api/factures/corbeille »."""

LIEN = "x-lien"
"""Mot qu'un contrat ajoute à un champ qui désigne un élément d'un autre module. Il donne
l'adresse de cette liste, comme « x-lien: /api/clients »."""

FICHIERS = "x-fichiers"
"""Mot qu'un contrat ajoute à un champ qui reçoit des fichiers. Il donne l'adresse où ils
s'envoient, comme « x-fichiers: /api/factures/fichiers/scan »."""

UNIQUE = "x-unique"
"""Mot qu'un contrat ajoute à un champ où deux éléments n'ont jamais la même valeur : « x-unique:
true ». Chaque exemple en reçoit alors une autre, sinon le second serait refusé."""

UNIQUE_AVEC = "x-unique-avec"
"""Mot qu'un contrat ajoute à un champ qui ne revient jamais avec les mêmes autres, comme
« x-unique-avec: ["debut"] ». Chaque exemple en reçoit aussi un autre, si le champ en a assez."""

SANS_CHEVAUCHEMENT = "x-sans-chevauchement"
"""Mot qu'un contrat ajoute au début d'une période, avec ce qu'elle prend : « x-sans-chevauchement:
["salle"] ». Chaque exemple commence alors un autre jour, sinon le second serait refusé."""

MINIMUM, MAXIMUM = "x-minimum", "x-maximum"
"""Mots qu'un contrat ajoute à un nombre qui a des bornes, comme « x-minimum: "36.5" ». Le code du
module les contrôle : un exemple en dehors serait refusé avant d'atteindre ce qu'il attaque."""

FORME = "x-forme"
"""Mot qu'un contrat ajoute à un texte qui suit une forme, comme « x-forme: "AA-000-AA" »."""

APRES, A_PARTIR_DE = "x-apres", "x-a-partir-de"
"""Mots qu'un contrat ajoute à une date qui en suit une autre, comme « x-apres: "arrivee" ». Un
exemple qui les mettrait dans le désordre serait refusé avant d'atteindre ce qu'il attaque."""

GENRE = "genre de"
"""Devant l'adresse d'un envoi, le genre de fichier que son champ accepte."""

SAISIE = "saisie de"
"""Devant l'adresse d'une route, les champs que le contrat seul ne sait pas remplir, en JSON : un
circuit suit une somme ou une liste, selon le module."""

type Chemin = tuple[str, ...]
"""Où est un champ dans une saisie : « ("client",) », ou « ("billets", "film") » pour une ligne."""

NOM_DU_FICHIER = "X-Nom-Du-Fichier"
"""En-tête où la page écrit le nom du fichier qu'elle envoie."""

CONTENUS = {
    "vide": b"",
    "coupé": b"%PDF",
    "page web": b"<!doctype html><script>alert(1)</script>",
    "dessin qui porte un programme": b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
    "programme": b"MZ\x90\0" + b"\0" * 60,
    "archive abîmée": b"PK\x03\x04" + b"\xff" * 60,
    "photo sans fin": b"\xff\xd8\xff\xe1\xff\xff",
    "octets quelconques": bytes(range(256)) * 8,
}
"""Fichiers qui ne sont pas ce que leur champ attend."""

CODES_DE_CONTROLE = {"octets illisibles": "%ff%fe", "remontée": "..%2f..%2f"}
"""Morceaux d'adresse déjà codés, que le navigateur n'écrirait pas lui-même."""


@dataclass(frozen=True)
class Demande:
    """Une demande à envoyer à une route.

    Attributes:
        methode: Comme « POST ».
        chemin: Adresse, sans paramètres.
        parametres: Ce qui suit le « ? ».
        entetes: En-têtes que la route attend.
        corps: Ce qui est envoyé, déjà écrit, ou None.
        genre: Genre annoncé de « corps ».
        piege: Ce que la demande a d'anormal, pour le message d'un échec.
    """

    methode: str
    chemin: str
    parametres: Mapping[str, str | list[str]] = field(default_factory=dict[str, str | list[str]])
    entetes: Mapping[str, str] = field(default_factory=dict[str, str])
    corps: bytes | None = None
    genre: str = "application/json"
    piege: str = "rien"

    def arguments(self) -> dict[str, Any]:
        """Prépare la demande pour le navigateur simulé.

        Returns:
            Les arguments de « TestClient.request ».
        """
        genre = {} if self.corps is None else {"content-type": self.genre}
        return {
            "method": self.methode,
            "url": self.chemin,
            "params": dict(self.parametres),
            "content": self.corps,
            "headers": {**self.entetes, **genre},
        }


NUMEROS = count(1)
"""Numéros des envois : chaque demande a le sien, comme chaque clic d'une personne."""

SANS_FIN: Any = object()
"""Rendu par « exemple » pour une forme qui se contient elle-même sans pouvoir s'arrêter."""


def exemple(contrat: str, forme: Any, dans: tuple[int, ...] = ()) -> Any:  # noqa: ANN401
    """Fabrique une valeur qu'une forme accepte, autant que sa description le permet.

    Un motif (« pattern ») ou une règle du métier ne se devinent pas : le contrat peut donner
    son propre exemple, qui passe avant tout le reste.

    Args:
        contrat: Nom du contrat où est la forme.
        forme: La forme. « true » accepte tout.
        dans: Formes qui contiennent celle-ci, pour reconnaître celle qui se contient.

    Returns:
        Une valeur, telle que JSON l'écrit.
    """
    if not isinstance(forme, Mapping):
        return {}
    contrat, forme = suivre(contrat, cast("Mapping[str, Any]", forme))
    if id(forme) in dans:
        return SANS_FIN
    dans = (*dans, id(forme))
    for cle in ("example", "const", "default"):
        if cle in forme:
            return forme[cle]
    for cle in ("examples", "enum"):
        if forme.get(cle):
            return forme[cle][0]
    # Un lien désigne un élément qui existe : « ordinaire » le remplace, et il ne s'invente pas.
    differe = any(forme.get(mot) for mot in (UNIQUE, UNIQUE_AVEC, SANS_CHEVAUCHEMENT))
    change = differe and LIEN not in forme
    if MINIMUM in forme or MAXIMUM in forme:
        return _entre_ses_bornes(forme, next(NUMEROS) if change else 0)
    if change:
        return _differente(forme, next(NUMEROS))
    if "allOf" in forme:
        return _reunir(contrat, forme, dans)
    for cle in ("oneOf", "anyOf"):
        if cle in forme:
            choix = [exemple(contrat, branche, dans) for branche in forme[cle]]
            possibles = [valeur for valeur in choix if valeur is not SANS_FIN]
            # « rien » est accepté, mais n'apprend rien sur le code qui reçoit la valeur.
            return next((v for v in possibles if v is not None), None if possibles else SANS_FIN)
    genre = forme.get("type", "object")
    if isinstance(genre, list):
        genre = next((g for g in cast("list[str]", genre) if g != "null"), "null")
    match genre:
        case "null":
            return None
        case "boolean":
            return True
        case "integer" | "number":
            return _nombre(forme)
        case "array":
            element = exemple(contrat, forme.get("items", {}), dans)
            return [] if element is SANS_FIN else [element] * max(1, forme.get("minItems", 1))
        case "object":
            return _objet(contrat, forme, dans)
        case _:
            return _texte(forme)


def _entre_ses_bornes(forme: Mapping[str, Any], numero: int) -> int | str:
    """Fabrique un nombre que les bornes d'un champ admettent.

    Args:
        forme: La forme d'un nombre, avec « x-minimum », « x-maximum », ou les deux.
        numero: Change à chaque exemple d'un champ unique. Zéro pour un autre.

    Returns:
        Le nombre, tel que JSON l'écrit : un nombre à virgule est un texte.
    """
    if MINIMUM not in forme:
        nombre = Decimal(forme[MAXIMUM]) - numero
    elif MAXIMUM not in forme:
        nombre = Decimal(forme[MINIMUM]) + numero
    else:
        bas, haut = Decimal(forme[MINIMUM]), Decimal(forme[MAXIMUM])
        # Un champ unique laisse au moins cent valeurs. Cet écart en donne autant, sans exiger plus
        # de décimales que le champ n'en garde.
        ecart = Decimal(1).scaleb(((haut - bas) / 99).adjusted())
        nombre = bas + ecart * (numero % (int((haut - bas) / ecart) + 1))
    return int(nombre) if "integer" in forme.get("type", ()) else f"{nombre:f}"


def _differente(forme: Mapping[str, Any], numero: int) -> int | str:
    """Fabrique une valeur que les exemples d'avant n'avaient pas.

    Args:
        forme: La forme d'un champ unique : un texte, un nombre ou une date.
        numero: Change à chaque exemple.

    Returns:
        La valeur, telle que JSON l'écrit.
    """
    if "integer" in forme.get("type", ()):
        bas = max(1, forme.get("minimum", 1))
        return bas + numero % (forme.get("maximum", bas + numero) - bas + 1)
    if FORME in forme:
        return numeroter_une_forme(forme[FORME], numero)
    jour = (date(2026, 1, 31) + timedelta(days=numero)).isoformat()
    ecrits = {
        "date": jour,
        "date-time-local": f"{jour}T08:00",
        "time-local": f"{numero // 60 % 24:02}:{numero % 60:02}",
        "decimal": f"{numero}.5",
        # Avec l'indicatif, il convient aussi à un champ qui a un autre pays.
        "telephone": f"+22507{numero:08}",
        "email": f"awa{numero}@exemple.ci",
        "web": f"https://exemple.ci/{numero}",
    }
    # Les zéros devant remplissent une longueur minimale.
    simple = str(numero).zfill(forme.get("minLength", 1))
    return ecrits.get(_genre(forme), simple)


def _objet(contrat: str, forme: Mapping[str, Any], dans: tuple[int, ...]) -> Any:  # noqa: ANN401
    """Fabrique un objet.

    Args:
        contrat: Nom du contrat où est la forme.
        forme: La forme.
        dans: Formes qui contiennent celle-ci, elle comprise.

    Returns:
        L'objet, avec tous ses champs sauf ceux qui n'auraient pas de fin.
    """
    champs = {nom: exemple(contrat, f, dans) for nom, f in forme.get("properties", {}).items()}
    finis = {nom: valeur for nom, valeur in champs.items() if valeur is not SANS_FIN}
    _ranger_les_dates(forme.get("properties", {}), finis)
    return SANS_FIN if set(forme.get("required", [])) & (champs.keys() - finis.keys()) else finis


def _ranger_les_dates(formes: Mapping[str, Any], valeurs: dict[str, Any]) -> None:
    """Retarde chaque date qui en suit une autre, si elle vient trop tôt.

    Args:
        formes: La forme de chaque champ d'un objet.
        valeurs: Leurs exemples. Ceux qui viennent trop tôt y sont remplacés.
    """

    def ranger(nom: str) -> Any:  # noqa: ANN401
        """Donne la date d'un champ, une fois rangée celle qu'il suit.

        Args:
            nom: Son nom.

        Returns:
            La date, telle que JSON l'écrit.
        """
        lue = formes.get(nom)
        # Une forme peut n'être que « true ».
        forme: Mapping[str, Any] = (
            cast("Mapping[str, Any]", lue) if isinstance(lue, Mapping) else {}
        )
        suivie = forme.get(APRES) or forme.get(A_PARTIR_DE)
        autre = ranger(suivie) if suivie else None
        if isinstance(autre, str) and isinstance(valeurs.get(nom), str):
            jour, *heure = autre.split("T")
            apres = "T".join([(date.fromisoformat(jour) + timedelta(days=1)).isoformat(), *heure])
            # Celle d'un champ unique reste la sienne si elle convient déjà.
            valeurs[nom] = max(valeurs[nom], apres)
        return valeurs.get(nom)

    for nom in formes:
        ranger(nom)


def _reunir(contrat: str, forme: Mapping[str, Any], dans: tuple[int, ...]) -> Any:  # noqa: ANN401
    """Fabrique une valeur que toutes les branches d'un « allOf » acceptent.

    Args:
        contrat: Nom du contrat où est la forme.
        forme: La forme qui porte « allOf », et peut-être des champs à elle.
        dans: Formes qui contiennent celle-ci, elle comprise.

    Returns:
        Un objet avec les champs de toutes, ou la valeur de la dernière si ce ne sont pas des
        objets.
    """
    branches = [exemple(contrat, branche, dans) for branche in forme["allOf"]]
    if "properties" in forme:
        branches.append(_objet(contrat, forme, dans))
    if SANS_FIN in branches:
        return SANS_FIN
    if all(isinstance(branche, dict) for branche in branches):
        reunis: dict[str, Any] = {}
        for branche in branches:
            reunis |= branche
        return reunis
    return branches[-1]


def _nombre(forme: Mapping[str, Any]) -> int | float:
    """Fabrique un nombre entre les bornes d'une forme.

    Args:
        forme: La forme.

    Returns:
        Le plus petit nombre permis à partir de un, ou le plus grand s'il est sous un.
    """
    bas = max(1, forme.get("minimum", 1), forme.get("exclusiveMinimum", 0) + 1)
    return min(bas, forme.get("maximum", bas), forme.get("exclusiveMaximum", bas + 1) - 1)


def _texte(forme: Mapping[str, Any]) -> str:
    """Fabrique un texte du format demandé.

    Args:
        forme: La forme.

    Returns:
        Le texte.
    """
    if FORME in forme:
        return numeroter_une_forme(forme[FORME], 1)
    ecrits = {
        "uuid": str(UUID(int=1)),
        "date": "2026-01-31",
        "time": "08:00:00Z",
        "date-time": "2026-01-31T08:00:00Z",
        "time-local": "08:00",
        "date-time-local": "2026-01-31T08:00",
        "decimal": "1.50",
        "email": "awa@exemple.ci",
        "uri": "https://exemple.ci/",
        "telephone": "+225 07 00 00 00 00",
        "web": "https://exemple.ci/",
    }
    return ecrits.get(_genre(forme), "a" * max(1, forme.get("minLength", 1)))


def _genre(forme: Mapping[str, Any]) -> str:
    """Dit quel texte une forme attend.

    Args:
        forme: La forme d'un champ.

    Returns:
        Sa note « x-genre », comme « telephone », ou son format. Vide si tout texte convient.
    """
    return forme.get("x-genre", forme.get("format", ""))


def ordinaire(operation: Operation, connues: Mapping[str, str] | None = None) -> Demande:
    """Prépare une demande que rien ne distingue d'une vraie.

    Args:
        operation: La route, telle que son contrat la décrit.
        connues: Valeur de certains paramètres, comme l'identifiant d'un élément qui existe,
            telle que « existants » la donne.

    Returns:
        La demande, avec un exemple pour chaque paramètre et chaque champ.
    """
    chemin = operation.chemin
    parametres, entetes = dict[str, str | list[str]](), dict[str, str]()
    for contrat, parametre in lire_les_parametres(operation):
        nom, valeur = parametre["name"], _valeur(contrat, parametre)
        if connues and nom in connues:
            valeur = connues[nom]
        match parametre["in"]:
            case "path":
                chemin = chemin.replace("{" + nom + "}", quote(_coller(valeur), safe=""))
            case "query":
                parametres[nom] = valeur
            case "header" if parametre.get("schema", {}).get("format") == "uuid":
                # Le numéro d'un envoi : répété, l'application ne referait pas le travail.
                entetes[nom] = str(UUID(int=next(NUMEROS)))
            case "header":
                entetes[nom] = _coller(valeur)
            case _:
                # Le seul cookie de l'application est celui de la session.
                pass
    if _recoit_un_fichier(operation):
        genre = (connues or {}).get(f"{GENRE} {operation.chemin}", "application/pdf")
        nom, contenu = fichier_d_essai(genre)
        entetes[NOM_DU_FICHIER] = nom
        return Demande(operation.methode, chemin, parametres, entetes, contenu, genre)
    corps = _corps(operation, connues)
    ecrit = None if corps is RIEN else json.dumps(corps).encode()
    return Demande(operation.methode, chemin, parametres, entetes, ecrit)


def pieges(operation: Operation, connues: Mapping[str, str] | None = None) -> Iterator[Demande]:
    """Prépare toutes les attaques d'une route, un piège à la fois.

    Args:
        operation: La route, telle que son contrat la décrit.
        connues: Valeur de certains paramètres. Elles sont relues à chaque demande : celui qui
            envoie peut les changer en cours de route.

    Yields:
        Chaque demande piégée.
    """
    codes = {nom: quote(texte, safe="") for nom, texte in TEXTES.items()} | CODES_DE_CONTROLE
    for _, parametre in lire_les_parametres(operation):
        nom, place = parametre["name"], "{" + parametre["name"] + "}"
        for piege, code in codes.items() if parametre["in"] == "path" else ():
            chemin = operation.chemin.replace(place, code)
            chemin = ordinaire(replace(operation, chemin=chemin), connues).chemin
            bonne = ordinaire(operation, connues)
            yield replace(bonne, chemin=chemin, piege=f"{piege}, dans « {nom} »")
        for piege, texte in TEXTES.items() if parametre["in"] == "query" else ():
            bonne = ordinaire(operation, connues)
            parametres = {**bonne.parametres, nom: texte}
            yield replace(bonne, parametres=parametres, piege=f"{piege}, dans « {nom} »")
        for piege, texte in TEXTES.items() if parametre["in"] == "header" else ():
            # Un serveur refuse lui-même un en-tête avec un caractère nul.
            if "\0" not in texte:
                bonne = ordinaire(operation, connues)
                entetes = {**bonne.entetes, nom: texte}
                yield replace(bonne, entetes=entetes, piege=f"{piege}, dans « {nom} »")
    for piege, ecrit in CONTENUS.items() if _recoit_un_fichier(operation) else ():
        yield replace(ordinaire(operation, connues), corps=ecrit, piege=f"fichier {piege}")
    corps = _corps(operation, connues)
    if corps is RIEN:
        return
    for piege, ecrit in CORPS.items():
        yield replace(ordinaire(operation, connues), corps=ecrit, piege=f"corps {piege}")
    for nom, piege, change in _changer(corps):
        ecrit = json.dumps(change).encode()
        yield replace(ordinaire(operation, connues), corps=ecrit, piege=f"{piege}, dans « {nom} »")


def _changer(corps: Any) -> Iterator[tuple[str, str, Any]]:  # noqa: ANN401
    """Remplace tour à tour chaque champ d'un corps par chaque valeur piégée.

    Args:
        corps: Un corps juste. Dans une liste, seul le premier élément est piégé.

    Yields:
        Le nom du champ, celui du piège, et le corps changé.
    """
    if isinstance(corps, list) and corps:
        premier, *suite = cast("list[Any]", corps)
        for nom, piege, change in _changer(premier):
            yield nom, piege, [change, *suite]
    elif isinstance(corps, dict):
        champs = cast("dict[str, Any]", corps)
        for nom in [*champs, "champ_de_trop"]:
            for piege, valeur in VALEURS.items():
                yield nom, piege, {**champs, nom: valeur}
        for nom, lignes in champs.items():
            # Chaque champ d'une ligne aussi, comme la place d'un billet.
            if isinstance(lignes, list) and lignes and isinstance(lignes[0], dict):
                for dedans, piege, change in _changer(cast("list[Any]", lignes)):
                    yield f"{nom}.0.{dedans}", piege, {**champs, nom: change}
    else:
        for piege, valeur in VALEURS.items():
            yield "corps", piege, valeur


def lire_les_parametres(operation: Operation) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Lit les paramètres d'une route.

    Args:
        operation: La route.

    Yields:
        Chaque paramètre, avec le nom du contrat où il est décrit.
    """
    for parametre in operation.description.get("parameters", []):
        yield suivre(operation.contrat, parametre)


def _valeur(contrat: str, parametre: Mapping[str, Any]) -> str | list[str]:
    """Donne un exemple d'un paramètre, écrit comme dans une adresse.

    Args:
        contrat: Nom du contrat où il est décrit.
        parametre: Le paramètre.

    Returns:
        Un texte, ou une liste si le paramètre se répète.
    """
    if "content" in parametre:
        # Le paramètre est lui-même du JSON.
        contenu = next(iter(parametre["content"].values()))
        return json.dumps(_montre(contrat, contenu))
    valeur = _montre(contrat, parametre)
    if isinstance(valeur, list):
        return [_ecrit(element) for element in cast("list[object]", valeur)]
    return _ecrit(valeur)


def _ecrit(valeur: object) -> str:
    """Écrit une valeur simple comme dans une adresse.

    Args:
        valeur: La valeur.

    Returns:
        Son texte : un oui-non s'écrit « true », comme en JSON.
    """
    return valeur if isinstance(valeur, str) else json.dumps(valeur)


def _coller(valeur: str | list[str]) -> str:
    """Met une liste en un seul texte, là où un paramètre ne se répète pas.

    Args:
        valeur: Un texte, ou une liste.

    Returns:
        Le texte.
    """
    return valeur if isinstance(valeur, str) else ",".join(valeur)


def _montre(contrat: str, description: Mapping[str, Any]) -> Any:  # noqa: ANN401
    """Donne l'exemple écrit à côté d'une forme, ou en fabrique un.

    Args:
        contrat: Nom du contrat.
        description: Un paramètre ou un contenu, avec « schema » et peut-être « example » ou
            « examples ».

    Returns:
        La valeur.
    """
    if "example" in description:
        return description["example"]
    for montre in description.get("examples", {}).values():
        return suivre(contrat, montre)[1].get("value")
    valeur = exemple(contrat, description.get("schema", {}))
    return {} if valeur is SANS_FIN else valeur


RIEN: Any = object()
"""Rendu par « _corps » pour une route qui ne reçoit pas de JSON."""


def _corps(operation: Operation, connues: Mapping[str, str] | None = None) -> Any:  # noqa: ANN401
    """Donne un exemple de ce que reçoit une route.

    Args:
        operation: La route.
        connues: Ce que « existants » a trouvé, dont les éléments que ses champs désignent.

    Returns:
        L'exemple, ou RIEN si elle ne reçoit rien, ou autre chose que du JSON.
    """
    if "requestBody" not in operation.description:
        return RIEN
    contrat, corps = suivre(operation.contrat, operation.description["requestBody"])
    contenu = corps.get("content", {}).get("application/json")
    if contenu is None:
        return RIEN
    montre = _montre(contrat, contenu)
    if isinstance(montre, dict):
        montre = cast("dict[str, Any]", montre)
        for champ, forme in _champs_avec(operation, LIEN).items():
            element = (connues or {}).get(f"{LIEN} {forme[LIEN]}")
            # Vers la même liste, comme un responsable : le premier ajouté n'a personne à désigner,
            # et aucun ne se désigne lui-même.
            ici = operation.chemin.split("/{")[0] == forme[LIEN]
            if (ici or not element) and "null" in forme.get("type", ()):
                _remplacer(montre, champ, None)
            elif element:
                _remplacer(montre, champ, element)
        for champ, adresse in _designes(operation, FICHIERS).items():
            # Un fichier inventé serait refusé, et la demande avec lui.
            envoye = (connues or {}).get(f"{FICHIERS} {adresse}")
            _remplacer(montre, champ, [envoye] if envoye else [])
        montre |= json.loads((connues or {}).get(f"{SAISIE} {operation.chemin}", "{}"))
    return montre


def _remplacer(corps: object, chemin: Chemin, valeur: object) -> None:
    """Donne une valeur à un champ, dans chaque ligne s'il est dans une liste.

    Args:
        corps: L'exemple, changé sur place.
        chemin: Où est le champ. Rien ne se passe s'il n'y est pas.
        valeur: Sa valeur.
    """
    for ligne in cast("list[object]", corps) if isinstance(corps, list) else ():
        _remplacer(ligne, chemin, valeur)
    if not isinstance(corps, dict):
        return
    champs, (nom, *suite) = cast("dict[str, Any]", corps), chemin
    if nom not in champs:
        return
    if suite:
        _remplacer(champs[nom], (*suite,), valeur)
    else:
        champs[nom] = valeur


def _recoit_un_fichier(operation: Operation) -> bool:
    """Dit si une route reçoit le contenu d'un fichier.

    Args:
        operation: La route.

    Returns:
        Vrai si le contrat y décrit des octets, et non du JSON.
    """
    if "requestBody" not in operation.description:
        return False
    contrat, corps = suivre(operation.contrat, operation.description["requestBody"])
    formes = [suivre(contrat, c.get("schema", {}))[1] for c in corps.get("content", {}).values()]
    return any(forme.get("format") == "binary" for forme in formes)


def _designes(operation: Operation, mot: str) -> dict[Chemin, str]:
    """Cherche les champs qui désignent autre chose : un élément d'un autre module, des fichiers.

    Args:
        operation: La route.
        mot: LIEN ou FICHIERS.

    Returns:
        L'adresse où se trouve ce qui est désigné, pour chaque champ, ceux des lignes compris.
    """
    return {champ: forme[mot] for champ, forme in _champs_avec(operation, mot).items()}


def _champs_avec(operation: Operation, mot: str) -> dict[Chemin, Mapping[str, Any]]:
    """Cherche les champs dont la forme porte un mot.

    Args:
        operation: La route.
        mot: LIEN ou FICHIERS.

    Returns:
        La forme de chaque champ trouvé, ceux des lignes compris.
    """
    if "requestBody" not in operation.description:
        return {}
    contrat, corps = suivre(operation.contrat, operation.description["requestBody"])
    forme = corps.get("content", {}).get("application/json", {}).get("schema")
    return dict(_chercher_le_mot(contrat, forme, mot)) if forme else {}


def _chercher_le_mot(
    contrat: str,
    forme: Any,  # noqa: ANN401
    mot: str,
    debut: Chemin = (),
) -> Iterator[tuple[Chemin, Mapping[str, Any]]]:
    """Cherche un mot dans les champs d'une forme, et dans ceux des lignes de ses listes.

    Args:
        contrat: Nom du contrat où est la forme.
        forme: La forme. Elle peut être « true », qui accepte tout.
        mot: LIEN ou FICHIERS.
        debut: Où elle est dans la saisie. Une liste dans une liste n'est pas lue : aucune saisie
            n'en a, et une forme peut se contenir elle-même.

    Yields:
        Chaque champ qui porte le mot, et sa forme.
    """
    if not isinstance(forme, Mapping):
        return
    contrat, forme = suivre(contrat, cast("Mapping[str, Any]", forme))
    for nom, champ in forme.get("properties", {}).items():
        if not isinstance(champ, Mapping):
            continue
        if mot in champ:
            yield (*debut, nom), cast("Mapping[str, Any]", champ)
        elif not debut and "items" in champ:
            yield from _chercher_le_mot(contrat, champ["items"], mot, (nom,))


def _relier(
    visite: TestClient, operation: Operation, connues: dict[str, str], vues: frozenset[str]
) -> None:
    """Ajoute les éléments et les fichiers qu'une route désigne.

    Sans eux, elle refuserait sa demande ordinaire, ou n'aurait pas de fichier à traiter.

    Args:
        visite: Un navigateur où un administrateur est connecté.
        operation: La route.
        connues: Reçoit leurs identifiants. Ceux qui y sont déjà ne sont pas refaits.
        vues: Listes où l'on est déjà en train d'ajouter. Un lien qui y ramène reste vide.
    """
    if _recoit_un_fichier(operation):
        connues[f"{GENRE} {operation.chemin}"] = _lire_le_genre(visite, operation.chemin)
    for adresse in _designes(operation, FICHIERS).values():
        if f"{FICHIERS} {adresse}" not in connues:
            genre = _lire_le_genre(visite, adresse)
            nom, contenu = fichier_d_essai(genre)
            entetes = {"content-type": genre, NOM_DU_FICHIER: nom}
            envoye = visite.post(adresse, content=contenu, headers=entetes)
            if envoye.is_success:
                connues[f"{FICHIERS} {adresse}"] = envoye.json()["id"]
    for liste in set(_designes(operation, LIEN).values()):
        if f"{LIEN} {liste}" not in connues and liste not in vues:
            element = replace(operation, chemin=liste + "/{id}", description={})
            if (id := existants(visite, element, vues | {liste}).get("id")) is not None:
                connues[f"{LIEN} {liste}"] = id


def _lire_le_genre(visite: TestClient, adresse: str) -> str:
    """Demande à un champ quel genre de fichier lui envoyer.

    Args:
        visite: Un navigateur où un administrateur est connecté.
        adresse: Adresse où ses fichiers s'envoient. « GET » y donne ses limites.

    Returns:
        Le premier genre qu'il accepte, ou une image s'il ne le dit pas.
    """
    lues = visite.get(adresse)
    # Une adresse peut recevoir un fichier sans être le champ d'un module : l'icône d'un client.
    if not lues.is_success or "genres" not in lues.json():
        return "image/png"
    return lues.json()["genres"][0]["mime"]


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


def existants(
    visite: TestClient, operation: Operation, vues: frozenset[str] = frozenset()
) -> dict[str, str]:
    """Trouve de quoi viser un élément qui existe : sans lui, une route répondrait « absent ».

    Args:
        visite: Un navigateur où un administrateur est connecté.
        operation: Une route comme « PUT /api/factures/{id} ».
        vues: Listes où l'on est déjà en train d'ajouter, quand un lien mène à un autre.

    Returns:
        La valeur de chaque paramètre trouvé, comme « id » et « version », et l'identifiant de
        chaque élément que ses champs désignent.
    """
    connues: dict[str, str] = {}
    _relier(visite, operation, connues, vues)
    morceaux = re.split(r"/\{(\w+)\}", operation.chemin)
    for rang in range(1, len(morceaux), 2):
        debut = "".join(
            f"/{{{texte}}}" if n % 2 else texte for n, texte in enumerate(morceaux[:rang])
        )
        # « /api/factures » : c'est là que l'élément s'ajoute, et qu'il se retrouve.
        ici = {o.methode: o for o in operations() if o.chemin == debut}
        avant = lister(visite, ici, connues)
        rendu: object = None
        if debut.endswith(CORBEILLE):
            _jeter(visite, replace(operation, chemin=debut.removesuffix(CORBEILLE) + "/{id}"))
        if "POST" in ici:
            _relier(visite, ici["POST"], connues, vues | {debut})
            reponse = envoyer(visite, ordinaire(ici["POST"], connues))
            rendu = reponse.json() if reponse.is_success and reponse.content else None
        nom = morceaux[rang]
        # « …/{id}/fichiers/scan/{fichier} » : l'élément vient d'être ajouté avec ce fichier.
        envoi = re.sub(r"/\{\w+\}", "", debut)
        if envoye := connues.get(f"{FICHIERS} {envoi}"):
            connues[nom] = envoye
            continue
        candidats = [rendu, *(e for e in lister(visite, ici, connues) if e not in avant), *avant]
        for candidat in candidats:
            valeurs = cast("dict[str, Any]", candidat) if isinstance(candidat, dict) else {}
            if (valeur := valeurs.get(nom, valeurs.get("id"))) is not None:
                connues[nom] = str(valeur)
                if "version" in valeurs:
                    connues["version"] = str(valeurs["version"])
                break
    if juste := _saisie_des_circuits(visite, operation, connues):
        connues[f"{SAISIE} {operation.chemin}"] = json.dumps(juste)
    return connues


def _saisie_des_circuits(
    visite: TestClient, operation: Operation, connues: Mapping[str, str]
) -> dict[str, Any]:
    """Remplit ce qu'attend une route des circuits, d'après ceux du projet.

    Args:
        visite: Un navigateur où un administrateur est connecté.
        operation: La route.
        connues: Ce qui est déjà trouvé, dont le module du circuit.

    Returns:
        Les champs à mettre à la place de ceux de l'exemple. Vide pour une autre route, ou si rien
        ne permet de la servir.
    """
    debut = "/api/validation/circuits/{module}"
    if (operation.methode, operation.chemin) == ("POST", "/api/validation/remplacements"):
        return _saisie_d_un_remplacement(visite)
    if (operation.methode, operation.chemin) not in {("PUT", debut), ("POST", f"{debut}/essai")}:
        return {}
    lus = visite.get("/api/validation/circuits").json()["circuits"]
    trouve = next((lu for lu in lus if lu["module"] == connues.get("module")), None)
    if trouve is None:
        return {}
    # Avec une somme, une limite et un plafond de plus : les pièges visent aussi leurs montants.
    avec_somme = trouve["choix"] is None or trouve["somme"] is not None
    etape = {
        "nom": "Direction",
        "roles": [ADMINISTRATEUR],
        "comptes": [],
        "meme_equipe": False,
        "sa_saisie": "plafond" if avec_somme else "jamais",
        "plafond": "500" if avec_somme else None,
        "document": None,
    }
    choix = [c["valeur"] for c in trouve["choix"] or ()]
    tranches = [
        {"jusqu_a": jusqu_a, "valeur": valeur, "etapes": [etape]}
        for valeur in choix or [None]
        for jusqu_a in (["1000", None] if avec_somme else [None])
    ]
    if operation.methode == "PUT":
        return {"version": trouve["version"], "tranches": tranches}
    return {
        "tranches": tranches,
        "valeur": choix[0] if choix else "100",
        "montant": "100" if trouve["somme"] is not None else None,
        "compte": None,
    }


def _saisie_d_un_remplacement(visite: TestClient) -> dict[str, Any]:
    """Fait remplacer la personne connectée par une autre, un jour où personne ne le fait encore.

    Args:
        visite: Un navigateur où un administrateur est connecté.

    Returns:
        Le remplacement à demander. Vide s'il n'y a personne d'autre.
    """
    moi = visite.get("/api/session").json()["compte"]["email"]
    lues = visite.get("/api/validation/decideurs")
    autres = (
        [p["id"] for p in lues.json()["elements"] if p["email"] != moi] if lues.is_success else []
    )
    if not autres:
        return {}
    # L'heure de l'application, pas celle du poste : un test l'arrête, et « un an au plus » la suit.
    du = horloge.maintenant() + timedelta(days=1 + next(NUMEROS) % 300)
    jours = {"du": du.isoformat(), "jusqu_a": (du + timedelta(hours=1)).isoformat()}
    return {"absent": None, "remplacant": autres[0], **jours}


def _jeter(visite: TestClient, element: Operation) -> None:
    """Ajoute un élément, puis le supprime : rien d'autre ne remplit une corbeille.

    Args:
        visite: Un navigateur où un administrateur est connecté.
        element: Une route de l'élément, comme « … /api/factures/{id} ». Sans suppression à cette
            adresse, rien n'est fait.
    """
    for route in operations():
        if (route.methode, route.chemin) == ("DELETE", element.chemin):
            envoyer(visite, ordinaire(route, existants(visite, route)))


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
