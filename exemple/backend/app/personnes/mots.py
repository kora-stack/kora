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
        unites: Unité de chaque nombre qui en a une, comme « kg », par colonne.
        nombres: Colonnes d'un nombre à virgule qui n'est pas une somme.
    """

    titre: str
    libelles: Mapping[str, str] = field(default_factory=dict[str, str])
    choix: Mapping[str, Mapping[str, str]] = field(default_factory=dict[str, Mapping[str, str]])
    unites: Mapping[str, str] = field(default_factory=dict[str, str])
    nombres: frozenset[str] = frozenset()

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
            Le texte : « 04/05/1990 », « 5 000,50 », « 12,5 kg », ou le nom d'un choix.
            Plusieurs choix se suivent : « Lait, Arachide ».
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
                if isinstance(valeur, Decimal) and colonne in self.nombres:
                    # La base rend « 12.500 » : comme à la page, les zéros inutiles s'en vont.
                    valeur = _sans_zeros(valeur)
                # L'espace est insécable : un nombre ne se coupe pas en fin de ligne.
                nombre = f"{valeur:,}".replace(",", "\u00a0").replace(".", ",")
                unite = self.unites.get(colonne)
                return f"{nombre}\u00a0{unite}" if unite else nombre
            case str():
                return self.choix.get(colonne, {}).get(valeur, valeur)
            case list() if colonne in self.choix:
                noms = self.choix[colonne]
                return ", ".join(
                    noms.get(str(code), str(code)) for code in cast("list[Any]", valeur)
                )
            case dict() | list():
                return json.dumps(valeur, ensure_ascii=False, default=str)
            case bytes():
                return "(contenu qui ne se lit pas)"
            case _:
                return str(valeur)


def _sans_zeros(nombre: Decimal) -> Decimal:
    """Retire les zéros à la fin des décimales.

    Args:
        nombre: Le nombre, tel que la base le rend.

    Returns:
        « 12.5 » pour « 12.500 », et « 1250 » pour « 1250.0 ».
    """
    # « normalize » seul écrirait 1250 « 1.25E+3 ».
    return (
        nombre.quantize(Decimal(1)) if nombre == nombre.to_integral_value() else nombre.normalize()
    )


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
                if c["type"] in {"choix", "choix-multiple"}
            },
            unites={str(c["nom"]): str(c["unite"]) for c in champs if c.get("unite")},
            nombres=frozenset(str(c["nom"]) for c in champs if c["type"] == "nombre"),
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
