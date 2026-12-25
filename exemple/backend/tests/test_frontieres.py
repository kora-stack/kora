"""Frontières entre modules, écrites dans pyproject.toml et contrôlées par import-linter.

Un module peut ainsi être changé, retiré ou sorti dans un service séparé sans défaire
les autres.
"""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

BACKEND = Path(__file__).parents[1]
AUTRE = "Un module n'en appelle un autre que par son fichier public.py"
BOUCLE = "Deux modules ne s'appellent pas l'un l'autre, même en passant par un troisième"
SOCLE = "Le socle n'appelle aucun module"
METIER = "Un fichier metier.py ne connaît ni la base ni le web"


def controler(dossier: Path) -> str:
    """Contrôle les imports d'une application.

    Args:
        dossier: Dossier qui contient « app ».

    Returns:
        Ce qui ne va pas, d'après import-linter, ou un texte vide.
    """
    resultat = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-c",
            "from importlinter.cli import lint_imports_command; lint_imports_command()",
            f"--config={BACKEND / 'pyproject.toml'}",
            "--no-cache",
        ],
        cwd=dossier,
        env=os.environ | {"PYTHONPATH": str(dossier), "PYTHONUTF8": "1", "COLUMNS": "200"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if resultat.returncode == 0:
        return ""
    # Sans le dessin et la liste des règles suivies, qui cachent la règle brisée.
    return resultat.stdout.partition("Broken contracts\n")[2] or resultat.stdout + resultat.stderr


@pytest.fixture
def copie(tmp_path: Path) -> Path:
    """Copie l'application, avec trois modules d'essai à la place de ceux du projet.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier qui contient « app ».
    """
    app = tmp_path / "app"
    shutil.copytree(BACKEND / "app", app, ignore=shutil.ignore_patterns("__pycache__"))
    for dossier in (app / "modules").iterdir():
        if dossier.is_dir():
            shutil.rmtree(dossier)
    noms = ("achats", "stocks", "ventes")
    for nom in noms:
        dossier = app / "modules" / nom
        dossier.mkdir()
        ici = f"from app.modules.{nom} import"
        for fichier, contenu in {
            "__init__": f"from app.modules.{nom}.routes import ROUTES as MODULE\n",
            "depot": "import sqlalchemy\n",
            "metier": "from app.contrats import commun\n",
            "public": f"{ici} depot\n",
            "routes": f"import fastapi\n{ici} depot, metier\nROUTES = 1\n",
        }.items():
            (dossier / f"{fichier}.py").write_text(contenu, encoding="utf-8")
    (app / "modules" / "registre.py").write_text(
        f"from app.modules import {', '.join(noms)}\n", encoding="utf-8"
    )
    return tmp_path


def test_les_modules_du_projet_restent_chez_eux() -> None:
    if defauts := controler(BACKEND):
        # pytest couperait le texte d'un « assert » : on ne verrait pas quoi corriger.
        pytest.fail(f"Des imports ne suivent pas les règles :\n{defauts}", pytrace=False)


def test_aucun_dossier_n_echappe_au_controle() -> None:
    # Alembic lit les migrations par leur chemin : elles ne s'importent pas.
    oublies = {
        str(fichier.parent.relative_to(BACKEND))
        for fichier in (BACKEND / "app").rglob("*.py")
        if not (fichier.parent / "__init__.py").exists()
        and "migrations" not in fichier.relative_to(BACKEND).parts
    }
    assert oublies == set(), "import-linter ne lit pas un dossier sans __init__.py : ajoutez-le"


def test_tout_le_socle_est_controle() -> None:
    reglages = tomllib.loads((BACKEND / "pyproject.toml").read_text("utf-8"))
    regles = {regle["name"]: regle for regle in reglages["tool"]["importlinter"]["contracts"]}
    socle = {
        f"app.{element.stem}"
        for element in (BACKEND / "app").iterdir()
        if element.suffix == ".py" or (element / "__init__.py").exists()
    } - {"app.__init__", "app.modules"}
    # Écrit par « kora new » dans chaque projet, donc absent du gabarit.
    socle.add("app.projet")
    assert set(regles[SOCLE]["source_modules"]) == socle, "complétez la liste de pyproject.toml"


@pytest.mark.parametrize(
    ("fichier", "ajout", "regle"),
    [
        ("modules/ventes/routes.py", "from app.modules.stocks import public", None),
        ("modules/ventes/routes.py", "from app.modules.stocks import depot", AUTRE),
        ("modules/ventes/routes.py", "from app.modules import stocks", AUTRE),
        ("modules/ventes/routes.py", "from app.modules.stocks.public import x, depot", None),
        ("base/client.py", "from app.modules.stocks import public", SOCLE),
        ("comptes/acces.py", "from app.modules.registre import MODULES", SOCLE),
        ("principal.py", "from app.modules.stocks import depot", SOCLE),
        ("demarrage.py", "from app.modules.stocks import public", SOCLE),
        ("modules/ventes/metier.py", "import sqlalchemy", METIER),
        ("modules/ventes/metier.py", "from fastapi import HTTPException", METIER),
        ("modules/ventes/metier.py", "from app.modules.ventes import depot", METIER),
        ("modules/ventes/metier.py", "from app.modules.stocks import public", METIER),
    ],
)
def test_chaque_frontiere_se_voit(copie: Path, fichier: str, ajout: str, regle: str | None) -> None:
    with (copie / "app" / fichier).open("a", encoding="utf-8") as ouvert:
        ouvert.write(f"\n{ajout}\n")

    defauts = controler(copie)

    assert (regle in defauts) if regle else (defauts == "")


@pytest.mark.parametrize("chemin", [("achats", "stocks"), ("achats", "stocks", "ventes")])
def test_une_boucle_se_voit(copie: Path, chemin: tuple[str, ...]) -> None:
    for appelant, appele in zip(chemin, (*chemin[1:], chemin[0]), strict=True):
        with (copie / "app" / "modules" / appelant / "routes.py").open("a") as ouvert:
            ouvert.write(f"from app.modules.{appele} import public as {appele}\n")

    assert BOUCLE in controler(copie)
