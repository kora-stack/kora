"""Documentation du code : chaque argument est expliqué.

ruff contrôle la forme des docstrings, mais ne signale pas une rubrique
« Args » entièrement oubliée.
"""

import ast
import inspect
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).parents[1]
FICHIERS = sorted(
    fichier
    for dossier in ("app", "outils", "tests")
    for fichier in (BACKEND / dossier).rglob("*.py")
    # Issus des contrats : personne ne les écrit.
    if "contrats" not in fichier.parts
)

type Fonction = ast.FunctionDef | ast.AsyncFunctionDef


def arguments(fonction: Fonction) -> list[str]:
    """Liste les arguments d'une fonction.

    Args:
        fonction: Fonction lue dans le code.

    Returns:
        Les noms, dans l'ordre, sans « self » ni « cls ».
    """
    tous = fonction.args
    noms = [a.arg for a in (*tous.posonlyargs, *tous.args)]
    noms += [f"*{tous.vararg.arg}"] if tous.vararg else []
    noms += [a.arg for a in tous.kwonlyargs]
    noms += [f"**{tous.kwarg.arg}"] if tous.kwarg else []
    return [nom for nom in noms if nom not in ("self", "cls")]


def arguments_expliques(fonction: Fonction) -> list[str]:
    """Liste les arguments que la docstring d'une fonction explique.

    Args:
        fonction: Fonction lue dans le code.

    Returns:
        Les noms de la rubrique « Args », dans l'ordre.
    """
    docstring = inspect.cleandoc(ast.get_docstring(fonction) or "")
    rubrique = re.search(r"^Args:\n((?: .*\n?|\n)*)", docstring, re.MULTILINE)
    return re.findall(r"^    (\S+?):", rubrique[1], re.MULTILINE) if rubrique else []


@pytest.mark.parametrize("fichier", FICHIERS, ids=lambda f: f.relative_to(BACKEND).as_posix())
def test_chaque_argument_est_explique(fichier: Path) -> None:
    ecarts = [
        f"{fichier.name}:{noeud.lineno} {noeud.name} : {arguments(noeud)}"
        for noeud in ast.walk(ast.parse(fichier.read_text(encoding="utf-8")))
        if isinstance(noeud, ast.FunctionDef | ast.AsyncFunctionDef)
        # Le nom d'un test dit ce qu'il vérifie, et ses arguments sont des montages.
        and not noeud.name.startswith("test_")
        # Une signature « @overload » précise la suivante, qui porte l'explication.
        and "overload" not in [ast.unparse(d) for d in noeud.decorator_list]
        and arguments(noeud) != arguments_expliques(noeud)
    ]

    assert ecarts == []
