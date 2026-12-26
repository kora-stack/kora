"""Écrit les types Python des contrats du dossier contrats/.

Le contrat est la seule source : le backend et le front en tirent leurs types,
et ne peuvent donc pas se contredire. « kora gen » lance cet outil et celui du front,
après chaque modification d'un contrat ; un test échoue si c'est oublié.

uv run python -m outils.types_contrats             écrit app/contrats/
uv run python -m outils.types_contrats --verifier  échoue s'ils ne sont plus à jour
"""

import keyword
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from urllib.parse import unquote

import yaml

RACINE = Path(__file__).resolve().parents[2]
CONTRATS = RACINE / "contrats"
SORTIE = RACINE / "backend" / "app" / "contrats"
COMMANDE = "kora gen"
# Début de chaque fichier de types : ce qui ne le porte pas a été écrit à la main.
MARQUE = "# Types issus de contrats/"


class ContratRefuseError(Exception):
    """Un contrat est mal écrit. Le message dit où et pourquoi."""


def controler() -> None:
    """Contrôle les contrats avant d'en tirer des types.

    Les outils de types laissent passer un renvoi vers une forme absente, et leur message
    pour une faute de frappe fait des dizaines de lignes.

    Raises:
        ContratRefuseError: Un contrat est mal rangé, mal nommé ou mal écrit, ou
            renvoie à une forme qui n'existe pas.
    """
    lus = {contrat.resolve(): _lire(contrat) for contrat in sorted(CONTRATS.rglob("*.y*ml"))}
    for contrat, contenu in lus.items():
        for renvoi in _renvois(contenu):
            fichier, _, chemin = renvoi.partition("#")
            vise = lus.get((contrat.parent / fichier).resolve() if fichier else contrat)
            if _suivre(vise, chemin) is None:
                raise ContratRefuseError(
                    f"contrats/{contrat.name} : « $ref: {renvoi} » ne mène à rien."
                )


def _lire(contrat: Path) -> object:
    """Lit un contrat, après avoir contrôlé sa place et son nom.

    Son nom devient celui d'un fichier Python : il doit pouvoir s'importer.

    Args:
        contrat: Fichier du contrat.

    Returns:
        Ce que le YAML contient.

    Raises:
        ContratRefuseError: Le fichier est mal rangé, mal nommé ou mal écrit.
    """
    nom = f"contrats/{contrat.relative_to(CONTRATS).as_posix()}"
    if contrat.parent != CONTRATS or contrat.suffix != ".yaml":
        raise ContratRefuseError(
            f"{nom} : un contrat se range directement dans contrats/, avec l'extension .yaml."
        )
    if not re.fullmatch("[a-z][a-z0-9_]*", contrat.stem) or keyword.iskeyword(contrat.stem):
        raise ContratRefuseError(
            f"{nom} : son nom doit commencer par une lettre, ne contenir que des minuscules "
            "sans accent, des chiffres et « _ », et ne pas être un mot réservé de Python."
        )
    try:
        return yaml.safe_load(contrat.read_text(encoding="utf-8"))
    except yaml.MarkedYAMLError as erreur:
        place = f", ligne {erreur.problem_mark.line + 1}" if erreur.problem_mark else ""
        raise ContratRefuseError(
            f"{nom}{place} : le YAML est mal écrit ({erreur.problem})."
        ) from erreur
    except yaml.YAMLError as erreur:
        raise ContratRefuseError(
            f"{nom} : un caractère n'y a pas sa place ({str(erreur).splitlines()[0]})."
        ) from erreur
    except UnicodeDecodeError as erreur:
        raise ContratRefuseError(f"{nom} : enregistrez ce fichier en UTF-8.") from erreur


def _suivre(contenu: object, chemin: str) -> object:
    """Suit un renvoi à l'intérieur d'un contrat.

    Args:
        contenu: Le contrat visé.
        chemin: Ce qui suit le « # » du renvoi, comme « /components/schemas/Nom ». Un « / »
            dans un nom y est écrit « ~1 », et un « ~ », « ~0 ». Vide, il vise tout le
            contrat.

    Returns:
        Ce que le renvoi vise, ou None s'il ne mène à rien.
    """
    for etape in unquote(chemin).split("/")[1:]:
        nom = etape.replace("~1", "/").replace("~0", "~")
        if isinstance(contenu, dict):
            # Un code HTTP écrit sans guillemets est un nombre pour YAML.
            noms = {str(cle): v for cle, v in cast("dict[object, object]", contenu).items()}
            contenu = noms.get(nom)
        elif isinstance(contenu, list) and nom.isdecimal():
            contenu = dict(enumerate(cast("list[object]", contenu))).get(int(nom))
        else:
            return None
    return contenu


def _renvois(contenu: object) -> Iterator[str]:
    """Cherche les renvois d'un contrat, à toute profondeur.

    Args:
        contenu: Le contrat, ou un morceau.

    Yields:
        La valeur de chaque « $ref ».
    """
    if isinstance(contenu, dict):
        for cle, valeur in cast("dict[str, object]", contenu).items():
            if cle == "$ref" and isinstance(valeur, str):
                yield valeur
            else:
                yield from _renvois(valeur)
    elif isinstance(contenu, list):
        for element in cast("list[object]", contenu):
            yield from _renvois(element)


def fabriquer() -> dict[str, str]:
    """Fabrique les types de tous les contrats, sans rien écrire dans le projet.

    Returns:
        Le contenu attendu de chaque fichier de app/contrats/, par nom de fichier.

    Raises:
        ContratRefuseError: Un contrat est mal écrit.
        subprocess.CalledProcessError: L'outil refuse un contrat ; il a affiché la
            raison.
    """
    controler()
    # Écrits à côté d'abord : si l'outil échoue, les types en place sont intacts.
    with tempfile.TemporaryDirectory() as travail:
        sortie = Path(travail) / "types"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "datamodel_code_generator",
                f"--input={CONTRATS}",
                "--input-file-type=openapi",
                f"--output={sortie}",
                "--output-model-type=pydantic_v2.BaseModel",
                "--base-class=app.forme.Forme",
                "--target-python-version=3.14",
                "--use-schema-description",
                "--use-field-description",
                # Une limite de longueur s'écrit alors d'une façon que pyright comprend.
                "--use-annotated",
                # Le droit d'un champ réservé suit ce champ jusqu'à app/forme.py.
                "--field-extra-keys",
                "x-droit",
                # Un champ « date » garde son nom, au lieu de devenir « date_aliased ».
                "--field-type-collision-strategy=rename-type",
                # Sans date ni mise en forme extérieure, le résultat est toujours le
                # même : c'est ce qui permet de le comparer.
                "--formatters=builtin",
                "--disable-timestamp",
            ],
            check=True,
        )
        return {
            fichier.name: _en_tete(fichier.name) + _sans_en_tete(fichier.read_text("utf-8"))
            for fichier in sorted(sortie.glob("*.py"))
        }


def _en_tete(nom: str) -> str:
    """Rédige l'avertissement placé en tête d'un fichier de types.

    Args:
        nom: Nom du fichier de types, par exemple « systeme.py ».

    Returns:
        Deux lignes de commentaire : d'où vient le fichier, et comment le refaire.
    """
    origine = "" if nom == "__init__.py" else nom.removesuffix(".py") + ".yaml"
    return (
        f"{MARQUE}{origine} : modifiez le contrat, pas ce fichier, puis\n# lancez « {COMMANDE} ».\n"
    )


def _sans_en_tete(contenu: str) -> str:
    """Retire les commentaires que l'outil écrit en tête d'un fichier.

    Args:
        contenu: Contenu écrit par l'outil.

    Returns:
        Le même contenu, à partir de la première ligne qui n'est pas un
        commentaire.
    """
    lignes = contenu.splitlines(keepends=True)
    while lignes and lignes[0].startswith("#"):
        lignes.pop(0)
    return "".join(lignes)


def _presents(attendus: dict[str, str]) -> dict[str, str]:
    """Lit les types en place.

    Un fichier écrit à la main dans app/contrats/ n'en est pas un, et reste où il est.

    Args:
        attendus: Types que donnent les contrats, par nom de fichier.

    Returns:
        Le contenu de chaque fichier de types, par nom.
    """
    lus = {fichier.name: fichier.read_text("utf-8") for fichier in SORTIE.glob("*.py")}
    return {nom: texte for nom, texte in lus.items() if nom in attendus or texte.startswith(MARQUE)}


def ecarts() -> list[str]:
    """Compare les types en place à ceux que donnent les contrats.

    Returns:
        Les noms des fichiers absents, en trop ou différents, triés. Une liste
        vide si tout est à jour.
    """
    attendus = fabriquer()
    presents = _presents(attendus)
    noms = sorted(attendus.keys() | presents.keys())
    return [nom for nom in noms if attendus.get(nom) != presents.get(nom)]


def ecrire() -> None:
    """Remplace les types en place par ceux que donnent les contrats.

    Les types dont le contrat n'existe plus sont supprimés. Un fichier déjà à jour n'est pas
    réécrit : « kora dev » relancerait l'API.
    """
    attendus = fabriquer()
    SORTIE.mkdir(parents=True, exist_ok=True)
    presents = _presents(attendus)
    for nom in presents.keys() - attendus.keys():
        (SORTIE / nom).unlink()
    for nom, contenu in attendus.items():
        if presents.get(nom) != contenu:
            # Les mêmes fins de ligne sous Windows et sous Linux.
            (SORTIE / nom).write_text(contenu, encoding="utf-8", newline="\n")


def principal(arguments: list[str]) -> int:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme :
            aucun pour écrire les types, « --verifier » pour les contrôler.

    Returns:
        Le code de sortie : 0 si tout va bien, 1 si des types sont à régénérer ou si un
        contrat est mal écrit, 2 si les arguments ne conviennent pas.
    """
    if arguments not in ([], ["--verifier"]):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if not arguments:
            ecrire()
        elif anciens := ecarts():
            print(f"Types à régénérer ({', '.join(anciens)}) : {COMMANDE}", file=sys.stderr)
            return 1
    except ContratRefuseError as refus:
        print(refus, file=sys.stderr)
        return 1
    except subprocess.CalledProcessError:
        # L'outil a déjà tout dit : une trace n'aiderait pas.
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
