"""Refuse les lignes d'attribution dans les commits et dans le texte d'une PR.

Le travail est au nom de l'équipe : ni co-auteur ajouté, ni signature d'outil. L'intégration
continue lance ce contrôle ; sur un poste, « kora doctor » le fait aussi.

Tout se lit dans l'environnement : BASE et TETE bornent les commits à lire, PR_TITRE et
PR_CORPS sont le texte de la PR, s'il y en a une.

BASE=main TETE=HEAD uv run python -m outils.attribution
"""

import os
import re
import subprocess
import sys
from collections.abc import Mapping

CO_AUTEUR = re.compile(r"^\s*co-authored-by\s*:", re.IGNORECASE)
"""Une ligne de co-auteur, quel que soit son auteur."""

GENERE = re.compile(r"^[\W_]*generated\s+(?:with|by)\b", re.IGNORECASE)
"""Une mention de génération, même précédée d'un émoji ou de sa mise en forme."""

# Coupées en deux : ce fichier ne doit pas être pris pour une signature.
SIGNATURES = ("noreply@" + "anthropic.com", "claude.com/" + "claude-code", "claude.ai/" + "code")
"""Signatures d'outils connues, où qu'elles soient dans la ligne."""


def fautives(texte: str) -> list[str]:
    """Cherche les lignes d'attribution d'un texte.

    Args:
        texte: Message d'un commit, titre ou description d'une PR.

    Returns:
        Les lignes en cause, sans leurs espaces de bord.
    """
    return [
        ligne.strip()
        for ligne in texte.splitlines()
        if CO_AUTEUR.search(ligne)
        or GENERE.search(ligne)
        or any(signature in ligne.lower() for signature in SIGNATURES)
    ]


def git(*arguments: str) -> str | None:
    """Interroge git.

    Args:
        *arguments: Ce qui lui est demandé.

    Returns:
        Sa réponse, ou None s'il refuse.
    """
    fini = subprocess.run(
        ["git", *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return fini.stdout if fini.returncode == 0 else None


def textes(environnement: Mapping[str, str]) -> dict[str, str] | None:
    """Réunit ce qu'il faut contrôler.

    Args:
        environnement: Variables lues, décrites en tête de ce fichier.

    Returns:
        Chaque texte, par l'endroit d'où il vient, ou None si TETE n'est pas un commit.
    """
    tete = git(
        "rev-parse", "--verify", "--quiet", f"{environnement.get('TETE', 'HEAD')}^{{commit}}"
    )
    if tete is None:
        return None
    # Une branche neuve ou réécrite n'a pas de point de départ connu : seul son dernier
    # commit est alors lu.
    base = git("rev-parse", "--verify", "--quiet", f"{environnement.get('BASE', '')}^{{commit}}")
    portee = ["-1", tete.strip()] if base is None else [f"{base.strip()}..{tete.strip()}"]
    messages = git("log", "-z", "--format=%h%x01%B", *portee) or ""
    lus = {
        f"commit {empreinte}": message
        for empreinte, _, message in (texte.partition("\x01") for texte in messages.split("\0"))
        if empreinte
    }
    return lus | {
        "titre de la PR": environnement.get("PR_TITRE", ""),
        "description de la PR": environnement.get("PR_CORPS", ""),
    }


def principal(environnement: Mapping[str, str]) -> int:
    """Exécute la commande.

    Args:
        environnement: Variables lues, décrites en tête de ce fichier.

    Returns:
        Le code de sortie : 0 si rien n'est trouvé, 1 sinon, 2 si TETE n'est pas un commit.
    """
    lus = textes(environnement)
    if lus is None:
        print("TETE n'est pas un commit de ce dépôt.", file=sys.stderr)
        return 2
    trouvees = [f"{place} : {ligne}" for place, texte in lus.items() for ligne in fautives(texte)]
    if trouvees:
        print("Des lignes d'attribution sont à retirer :", *trouvees, sep="\n  ", file=sys.stderr)
        print(
            "\nDernier commit : git commit --amend. Plus ancien : git rebase -i.", file=sys.stderr
        )
        return 1
    commits = sum(place.startswith("commit ") for place in lus)
    print(f"Aucune ligne d'attribution (commits lus : {commits}).")
    return 0


if __name__ == "__main__":
    sys.exit(principal(os.environ))
