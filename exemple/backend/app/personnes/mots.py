"""Mots d'un module, pour qui lit ses données hors de sa page.

« kora module add » les écrit dans le « module.json » de chaque module. Un module écrit à la main
n'en a pas toujours : le nom de la colonne sert alors de libellé.
"""

import contextlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, cast

_MODULES = Path(__file__).parents[1] / "modules"

_LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss"})


@dataclass(frozen=True, slots=True)
class Mots:
    """Les mots d'un module.

    Attributes:
        titre: Son nom, comme « Patients ».
        libelles: Libellé de chaque champ, par colonne.
        choix: Pour une liste de choix, le nom de chaque valeur, par colonne.
    """

    titre: str
    libelles: Mapping[str, str] = field(default_factory=dict[str, str])
    choix: Mapping[str, Mapping[str, str]] = field(default_factory=dict[str, Mapping[str, str]])

    def libelle(self, colonne: str) -> str:
        """Donne le libellé d'un champ.

        Args:
            colonne: Son nom dans la base.

        Returns:
            Le libellé, ou à défaut le nom de la colonne, en clair.
        """
        return self.libelles.get(colonne) or _en_clair(colonne)

    def ecrire(self, colonne: str, valeur: object) -> str:
        """Écrit une valeur comme on la lit.

        Args:
            colonne: Son champ.
            valeur: La valeur, telle que la base la donne.

        Returns:
            Le texte : « 04/05/1990 », « 5 000,50 », ou le nom d'un choix.
        """
        match valeur:
            case bool():
                return "oui" if valeur else "non"
            case datetime():
                return valeur.strftime("%d/%m/%Y %H:%M") + (" UTC" if valeur.tzinfo else "")
            case date():
                return valeur.strftime("%d/%m/%Y")
            case time():
                return valeur.strftime("%H:%M:%S" if valeur.second else "%H:%M")
            case int() | Decimal():
                # L'espace est insécable : un nombre ne se coupe pas en fin de ligne.
                return f"{valeur:,}".replace(",", "\u00a0").replace(".", ",")
            case str():
                return self.choix.get(colonne, {}).get(valeur, valeur)
            case dict() | list():
                return json.dumps(valeur, ensure_ascii=False, default=str)
            case bytes():
                return "(contenu qui ne se lit pas)"
            case _:
                return str(valeur)


@cache
def mots_de(table: str) -> Mots:
    """Trouve les mots d'un module.

    Args:
        table: Sa table, qui porte le nom de son dossier, ou celle de ses lignes.

    Returns:
        Ses mots. Sans « module.json » qui se lise, son titre vient du nom de la table.
    """
    try:
        fiche = _MODULES / table / "module.json"
        lu: Any = (
            json.loads(fiche.read_text(encoding="utf-8")) if fiche.exists() else _lignes(table)
        )
        champs = cast("list[dict[str, Any]]", lu["champs"])
        return Mots(
            titre=str(lu["titre"]),
            libelles={str(c["nom"]): str(c["libelle"]) for c in champs},
            choix={
                str(c["nom"]): {
                    code: v for v in str(c.get("precision", "")).split(",") for code in _codes(v)
                }
                for c in champs
                if c["type"] == "choix"
            },
        )
    except OSError, ValueError, KeyError, TypeError:
        return Mots(_en_clair(table))


def _lignes(table: str) -> dict[str, Any]:
    """Trouve la description des lignes d'un module, dans le « module.json » de celui-ci.

    Args:
        table: Leur table, comme « billets ».

    Returns:
        La description. Son titre nomme aussi le module : « Réservations, billets ».

    Raises:
        KeyError: Aucun module n'a ces lignes.
    """
    for fiche in sorted(_MODULES.glob("*/module.json")):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            lu: Any = json.loads(fiche.read_text(encoding="utf-8"))
            for lignes in cast("list[dict[str, Any]]", lu.get("lignes", [])):
                if lignes["identifiant"].replace("-", "_") == table:
                    titre = str(lignes["titre"])
                    return lignes | {"titre": f"{lu['titre']}, {titre[:1].lower()}{titre[1:]}"}
    raise KeyError(table)


def _codes(valeur: str) -> tuple[str, str]:
    """Donne ce que la base peut garder pour une valeur de liste, d'après « kora module add ».

    Il met « v_ » devant un nombre, comme « v_18_25_ans », et devant des noms que Python a déjà,
    comme « v_index ».

    Args:
        valeur: Son nom, comme « Groupe électrogène ».

    Returns:
        Ses deux codes possibles, comme « groupe_electrogene » et « v_groupe_electrogene ».
    """
    lettres = unicodedata.normalize("NFD", valeur.lower()).translate(_LIGATURES)
    sans_accent = "".join(lettre for lettre in lettres if not unicodedata.combining(lettre))
    code = re.sub(r"[^a-z0-9]+", "_", sans_accent).strip("_")
    return code, f"v_{code}"


def _en_clair(nom: str) -> str:
    """Écrit le nom d'une table ou d'une colonne pour une personne.

    Args:
        nom: Le nom, comme « date_de_naissance ».

    Returns:
        « Date de naissance ».
    """
    return nom.replace("_", " ").strip().capitalize()
