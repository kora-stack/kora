"""Le bloc court qui explique une erreur dans le terminal."""

import json
from pathlib import Path

import pytest

from app.diagnostic import Endroit, expliquer


def ecrire(racine: Path, nom: str, code: str) -> Path:
    """Écrit un fichier de code dans un faux projet.

    Args:
        racine: Dossier du faux projet.
        nom: Chemin du fichier depuis ce dossier.
        code: Contenu du fichier.

    Returns:
        Le chemin complet du fichier.
    """
    fichier = racine / nom
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(code, encoding="utf-8")
    return fichier


def provoquer(fichier: Path) -> BaseException:
    """Exécute un fichier de code et attrape l'erreur qu'il lève.

    Args:
        fichier: Fichier écrit par « ecrire ».

    Returns:
        L'erreur, avec sa trace. Le test échoue s'il n'y en a pas.
    """
    try:
        exec(compile(fichier.read_text(encoding="utf-8"), fichier, "exec"), {})  # noqa: S102
    except BaseException as erreur:
        return erreur
    pytest.fail("aucune erreur levée")


def test_montre_la_ligne_du_projet_et_non_celle_de_la_bibliotheque(tmp_path: Path) -> None:
    fichier = ecrire(
        tmp_path,
        "backend/app/lecture.py",
        "import json\n\ndef lire(texte):\n    avant = 1\n"
        "    return json.loads(texte)\n\nlire('{')\n",
    )

    lignes = expliquer(provoquer(fichier), tmp_path)

    assert lignes[0].startswith("JSONDecodeError : ")
    assert lignes[1:] == [
        "backend/app/lecture.py:5, dans lire",
        "     4 |     avant = 1",
        ">    5 |     return json.loads(texte)",
        "     6 | ",
    ]


def test_ecarte_les_dependances_installees_dans_le_projet(tmp_path: Path) -> None:
    ecrire(tmp_path, "backend/.venv/lib/outil.py", "def agir():\n    raise ValueError('non')\n")
    fichier = ecrire(
        tmp_path,
        "backend/app/appel.py",
        f"import sys\nsys.path.insert(0, {str(tmp_path / 'backend/.venv/lib')!r})\n"
        "import outil\noutil.agir()\n",
    )

    assert "backend/app/appel.py:4" in expliquer(provoquer(fichier), tmp_path)[1]


def test_donne_la_premiere_cause(tmp_path: Path) -> None:
    fichier = ecrire(
        tmp_path,
        "backend/app/cause.py",
        "try:\n    {}['cle']\nexcept KeyError as e:\n    raise RuntimeError('échec') from e\n",
    )

    lignes = expliquer(provoquer(fichier), tmp_path)

    assert lignes[0] == "RuntimeError : échec"
    debut = lignes.index("Première cause : KeyError : 'cle'")
    assert lignes[debut + 1] == "backend/app/cause.py:2"


def test_une_cause_ecartee_n_est_pas_montree(tmp_path: Path) -> None:
    fichier = ecrire(
        tmp_path,
        "backend/app/cause.py",
        "try:\n    {}['cle']\nexcept KeyError:\n    raise RuntimeError('échec') from None\n",
    )

    assert not any("cause :" in ligne for ligne in expliquer(provoquer(fichier), tmp_path))


def test_situe_une_faute_de_syntaxe(tmp_path: Path) -> None:
    fichier = ecrire(tmp_path, "backend/app/faute.py", "a = 1\ndef f(:\n    pass\n")

    lignes = expliquer(provoquer(fichier), tmp_path)

    assert lignes[0].startswith("SyntaxError : ")
    assert "faute.py, line" not in lignes[0]
    assert lignes[1] == "backend/app/faute.py:2"
    assert ">    2 | def f(:" in lignes


def test_ouvre_un_groupe_d_erreurs(tmp_path: Path) -> None:
    fichier = ecrire(
        tmp_path,
        "backend/app/groupe.py",
        "def f():\n    raise ValueError('au fond')\ntry:\n    f()\n"
        "except ValueError as e:\n    raise ExceptionGroup('groupe', [e]) from None\n",
    )

    lignes = expliquer(provoquer(fichier), tmp_path)

    assert lignes[:2] == ["ValueError : au fond", "backend/app/groupe.py:2, dans f"]


def test_sans_ligne_du_projet_montre_l_endroit_connu(tmp_path: Path) -> None:
    fichier = ecrire(tmp_path, "backend/app/route.py", "async def lire():\n    pass\n")
    # L'erreur naît dans json, appelé par ce test : aucune ligne du faux projet.
    with pytest.raises(ValueError, match="Expecting") as levee:
        json.loads("{")

    lignes = expliquer(levee.value, tmp_path, Endroit(str(fichier), 1, "lire"))

    assert lignes[1] == "backend/app/route.py:1, dans lire"


def test_un_message_sur_plusieurs_lignes_reste_aligne(tmp_path: Path) -> None:
    lignes = expliquer(ValueError("un\ndeux"), tmp_path)

    assert lignes == ["ValueError : un", "  deux"]


def test_une_erreur_sans_message(tmp_path: Path) -> None:
    assert expliquer(ValueError(), tmp_path) == ["ValueError"]
