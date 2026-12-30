"""Cherche les failles connues des bibliothèques livrées avec l'application.

La CI s'en sert à chaque PR, et chaque lundi pour un projet où personne ne pousse plus rien :

uv run python -m outils.failles api                     # l'API, dans la CI d'une PR
uv run --no-project python -m outils.failles pages      # les pages, dans la CI d'une PR
uv run --no-project python -m outils.failles prive      # le lundi : le dépôt est-il privé ?
uv run python -m outils.failles chercher                # le lundi : les deux
uv run --no-project python -m outils.failles fiche      # le lundi : tient la fiche GitHub

Côté API, la moindre faille compte, car pip-audit ne donne pas la gravité. Côté pages, seule une
faille critique compte. Une faille sans correction s'accepte dans .github/failles-acceptees.toml.

Tout ce qui vient d'ailleurs, comme le nom d'une bibliothèque, est contrôlé avant d'être écrit : ni
une commande ni la fiche ne peuvent en être détournées.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

RACINE = Path(__file__).resolve().parents[2]
ACCEPTEES = RACINE / ".github" / "failles-acceptees.toml"
"""La liste des failles que l'équipe a étudiées, et accepte."""

PARTIES = {"api": "l'API", "pages": "les pages"}
"""Les deux côtés de l'application, et leur nom dans une phrase."""

ESSAIS = 3
"""Nombre de recherches avant de dire qu'un service ne répond pas."""

ATTENTE = 20
"""Secondes entre deux recherches."""

MONTREES = 100
"""Failles montrées dans une fiche : GitHub refuse un texte trop long."""

ILLISIBLE = "illisible"
"""Remplace ce qui n'a pas la forme attendue."""

PAQUET = re.compile(r"(?:@[A-Za-z0-9][A-Za-z0-9._~-]*/)?[A-Za-z0-9][A-Za-z0-9._~-]{0,120}")
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+!_-]{0,60}")
NOM = re.compile(r"(?:CVE|GHSA|PYSEC|MAL)-[0-9A-Za-z-]{1,40}")

MARQUE = re.compile(r"<!-- kora:failles ([A-Za-z0-9,-]*) -->")
"""Début du texte de la fiche : il la reconnaît, et retient les failles déjà dites."""


class PanneError(Exception):
    """La recherche n'a pas pu se faire : rien ne dit que tout va bien."""


class ListeIllisibleError(ValueError):
    """La liste des failles acceptées est mal écrite."""


class Demander(Protocol):
    """Interroge l'API de GitHub."""

    def __call__(self, methode: str, chemin: str, corps: Mapping[str, Any] | None = None) -> object:
        """Envoie une demande.

        Args:
            methode: GET, POST ou PATCH.
            chemin: L'adresse, après celle de l'API.
            corps: Ce qui est envoyé.
        """


@dataclass(frozen=True)
class Faille:
    """Une faille connue d'une bibliothèque livrée. À créer avec `nettoyer`."""

    partie: str
    """« api » ou « pages »."""
    paquet: str
    version: str
    noms: tuple[str, ...]
    """Tous ses numéros : CVE, GHSA, PYSEC, ou MAL pour une bibliothèque piégée."""
    corrigee: str
    """La plus haute des versions données comme corrigées, ou vide s'il n'y en a pas de connue."""
    directe: bool
    """Vrai si le projet demande lui-même cette bibliothèque."""

    @property
    def nom(self) -> str:
        """Le numéro CVE, que l'on retrouve partout, ou à défaut le premier."""
        return next(
            (nom for nom in self.noms if nom.startswith("CVE-")), next(iter(self.noms), ILLISIBLE)
        )


def commandes(trouvees: Iterable[Faille]) -> list[str]:
    """Donne de quoi prendre les versions corrigées.

    Une bibliothèque n'a qu'une commande, vers la plus haute de ses versions corrigées : la seconde
    déferait la première.

    Args:
        trouvees: Les failles.

    Returns:
        Les commandes à lancer à la racine du projet.
    """
    versions: dict[tuple[str, str, bool], str] = {}
    for faille in trouvees:
        if faille.corrigee and ILLISIBLE not in (faille.paquet, faille.corrigee):
            cle = (faille.partie, faille.paquet, faille.directe)
            versions[cle] = max(versions.get(cle, ""), faille.corrigee, key=nombres)
    voulues: list[str] = []
    for (partie, paquet, directe), version in versions.items():
        if partie == "api":
            voulues.append(f"kora uv lock --project backend --upgrade-package {paquet}")
        elif directe:
            voulues.append(f"kora pnpm --dir frontend add {paquet}@{version}")
        else:
            voulues.append("kora pnpm --dir frontend audit --fix")
    return list(dict.fromkeys(voulues))


def nombres(version: str) -> list[int]:
    """Donne de quoi comparer deux versions : 16.10 vient après 16.9.

    Args:
        version: Une version, ou un texte vide, plus petit que toutes.

    Returns:
        Ses nombres.
    """
    return [int(nombre) for nombre in re.findall(r"[0-9]+", version)]


def nettoyer(brute: Mapping[str, Any]) -> Faille:
    """Crée une faille avec ce qui a la forme attendue, et rien d'autre.

    Args:
        brute: Les champs de `Faille`, tels que reçus.

    Returns:
        La faille. Un nom de bibliothèque ou une version douteuse y est « illisible ».
    """

    def propre(forme: re.Pattern[str], valeur: object) -> str:
        """Garde un texte s'il a la bonne forme.

        Args:
            forme: Celle qui est attendue.
            valeur: Le texte reçu.

        Returns:
            Le texte, ou « illisible ».
        """
        return valeur if isinstance(valeur, str) and forme.fullmatch(valeur) else ILLISIBLE

    noms = cast("list[object]", brute["noms"]) if isinstance(brute["noms"], list) else []
    return Faille(
        partie="api" if brute["partie"] == "api" else "pages",
        paquet=propre(PAQUET, brute["paquet"]),
        version=propre(VERSION, brute["version"]),
        noms=tuple(nom for nom in noms if isinstance(nom, str) and NOM.fullmatch(nom)),
        corrigee=propre(VERSION, brute["corrigee"]) if brute["corrigee"] else "",
        directe=brute["directe"] is True,
    )


def lire_api(reponse: str) -> list[Faille]:
    """Lit la réponse de pip-audit.

    Args:
        reponse: Ce qu'il a écrit, en JSON.

    Returns:
        Les failles, dans son ordre.

    Raises:
        PanneError: Il n'a pas donné la liste des bibliothèques.
    """
    try:
        return [
            nettoyer(
                {
                    "partie": "api",
                    "paquet": paquet["name"],
                    "version": paquet.get("version"),
                    "noms": [faille["id"], *faille.get("aliases", [])],
                    "corrigee": next(iter(reversed(faille.get("fix_versions", []))), ""),
                    "directe": True,
                }
            )
            for paquet in json.loads(reponse)["dependencies"]
            for faille in paquet.get("vulns", [])
        ]
    except (ValueError, LookupError, TypeError, AttributeError) as erreur:
        raise PanneError("pip-audit n'a pas donné sa liste") from erreur


def lire_pages(reponse: str) -> list[Faille]:
    """Lit la réponse de « pnpm audit », et garde les failles critiques.

    Args:
        reponse: Ce qu'il a écrit, en JSON.

    Returns:
        Les failles, dans son ordre.

    Raises:
        PanneError: Il n'a pas donné la liste des failles.
    """

    def corrigee(etendue: str) -> str:
        """Lit la version corrigée.

        Args:
            etendue: Les versions sans la faille, comme « >=0.2.4 ».

        Returns:
            La version, ou un texte vide si l'étendue en donne plusieurs, ou aucune.
        """
        simple = etendue.removeprefix(">=").strip()
        return "" if not simple or simple.startswith("<") or " " in simple else simple

    try:
        return [
            nettoyer(
                {
                    "partie": "pages",
                    "paquet": avis["module_name"],
                    "version": avis["findings"][0]["version"],
                    "noms": [avis.get("github_advisory_id")],
                    "corrigee": corrigee(avis.get("patched_versions") or ""),
                    # « .>a » est demandé par le projet, « .>a>b » par a.
                    "directe": any(
                        chemin.count(">") == 1
                        for place in avis["findings"]
                        for chemin in place.get("paths", [])
                    ),
                }
            )
            for avis in json.loads(reponse)["advisories"].values()
            if avis["severity"] == "critical"
        ]
    except (ValueError, LookupError, TypeError, AttributeError) as erreur:
        raise PanneError("pnpm audit n'a pas donné sa liste") from erreur


def lire_acceptees(fichier: Path) -> dict[str, str]:
    """Lit la liste des failles acceptées par l'équipe.

    Args:
        fichier: La liste. Absente, rien n'est accepté.

    Returns:
        La raison de chacune, par son numéro.

    Raises:
        ListeIllisibleError: Elle est mal écrite. Une faute y laisserait passer une faille, ou en
            bloquerait une que l'équipe croit acceptée.
    """
    if not fichier.exists():
        return {}
    modele = '[[faille]], puis nom = "CVE-…" ou "GHSA-…", et raison = "…"'
    try:
        lue = tomllib.loads(fichier.read_text("utf-8"))
        acceptees = {str(une["nom"]): str(une["raison"]).strip() for une in lue.pop("faille", [])}
    except (tomllib.TOMLDecodeError, LookupError, TypeError) as erreur:
        raise ListeIllisibleError(f"{fichier.name} est mal écrit. Il attend {modele}.") from erreur
    if lue or not all(NOM.fullmatch(nom) and raison for nom, raison in acceptees.items()):
        raise ListeIllisibleError(f"{fichier.name} est mal écrit. Chaque faille attend {modele}.")
    return acceptees


def reunir(trouvees: Iterable[Faille]) -> list[Faille]:
    """Ne garde qu'une ligne par faille d'une bibliothèque.

    Plusieurs registres décrivent parfois la même, sous des numéros différents, et tous ne savent
    pas qu'elle est corrigée.

    Args:
        trouvees: Toutes les failles.

    Returns:
        Les failles, chacune avec tous ses numéros, et sa correction si un registre la connaît.
    """
    gardees: list[Faille] = []
    for faille in trouvees:
        for place, autre in enumerate(gardees):
            memes = replace(autre, noms=(), corrigee="") == replace(faille, noms=(), corrigee="")
            if autre == faille or (memes and set(autre.noms) & set(faille.noms)):
                gardees[place] = replace(
                    autre,
                    noms=tuple(dict.fromkeys(autre.noms + faille.noms)),
                    corrigee=autre.corrigee or faille.corrigee,
                )
                break
        else:
            gardees.append(faille)
    return gardees


def a_corriger(trouvees: Iterable[Faille], acceptees: Mapping[str, str]) -> list[Faille]:
    """Retire les failles acceptées.

    Une faille s'accepte tant que personne ne l'a corrigée. Dès qu'une version corrigée existe, elle
    revient : il n'y a plus de raison d'attendre.

    Args:
        trouvees: Toutes les failles.
        acceptees: La raison de chaque faille acceptée, par son numéro.

    Returns:
        Celles qui restent, sans doublon.
    """
    return [
        faille
        for faille in reunir(trouvees)
        if faille.corrigee or not any(nom in acceptees for nom in faille.noms)
    ]


def lancer(commande: list[str], dossier: Path) -> str:
    """Lance un outil.

    Args:
        commande: Le programme et ses arguments.
        dossier: Où le lancer.

    Returns:
        Ce qu'il a écrit. Les deux outils finissent par un échec s'ils trouvent une faille : leur
        code ne dit donc rien.

    Raises:
        PanneError: Il n'est pas sur la machine, ou n'a rien écrit.
    """
    programme = shutil.which(commande[0])
    if programme is None:
        raise PanneError(f"{commande[0]} est introuvable")
    fini = subprocess.run(
        [programme, *commande[1:]],
        cwd=dossier,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if fini.returncode and not fini.stdout.strip():
        lignes = fini.stderr.strip().splitlines() or [f"code {fini.returncode}"]
        raise PanneError(f"{Path(commande[0]).stem} : {lignes[-1].strip()}")
    return fini.stdout


def chercher_api() -> list[Faille]:
    """Cherche les failles des bibliothèques de l'API, auprès de PyPI.

    Returns:
        Les failles.
    """
    backend = RACINE / "backend"
    with tempfile.TemporaryDirectory() as travail:
        livrees = str(Path(travail) / "livrees.txt")
        exporter = "uv export --quiet --locked --no-dev --no-emit-project --output-file"
        lancer([*exporter.split(), livrees], backend)
        auditer = "-m pip_audit --progress-spinner off --disable-pip --format json --requirement"
        return lire_api(lancer([sys.executable, *auditer.split(), livrees], backend))


def chercher_pages() -> list[Faille]:
    """Cherche les failles des bibliothèques des pages, auprès de npm.

    Returns:
        Les failles critiques.
    """
    return lire_pages(lancer(["pnpm", "audit", "--prod", "--json"], RACINE / "frontend"))


def chercher(parties: Iterable[str]) -> tuple[list[Faille], list[str]]:
    """Cherche les failles à corriger.

    Args:
        parties: « api », « pages », ou les deux.

    Returns:
        Les failles, puis les parties qui n'ont pas pu être contrôlées.
    """
    acceptees = lire_acceptees(ACCEPTEES)
    recherches: dict[str, Callable[[], list[Faille]]] = {
        "api": chercher_api,
        "pages": chercher_pages,
    }
    trouvees: list[Faille] = []
    pannes: list[str] = []
    for partie in parties:
        for essai in range(1, ESSAIS + 1):
            try:
                trouvees += recherches[partie]()
                break
            except PanneError as panne:
                print(f"Recherche dans {PARTIES[partie]}, essai {essai} sur {ESSAIS} : {panne}")
                if essai == ESSAIS:
                    pannes.append(partie)
                else:
                    time.sleep(ATTENTE)
    return a_corriger(trouvees, acceptees), pannes


def emballer(trouvees: list[Faille], pannes: list[str], *, prive: bool) -> str:
    """Écrit le résultat d'une recherche sur une ligne, pour un autre travail de la CI.

    GitHub l'écrit aussi dans le journal, que tous lisent si le dépôt est public : il n'y a alors
    que le nombre de failles.

    Args:
        trouvees: Les failles.
        pannes: Les parties qui n'ont pas pu être contrôlées.
        prive: Vrai si le dépôt est privé, sans aucun doute.

    Returns:
        Du JSON, sans retour à la ligne.
    """
    return json.dumps(
        {
            "failles": [asdict(faille) for faille in trouvees] if prive else [],
            "cachees": 0 if prive else len(trouvees),
            "pannes": pannes,
        }
    )


def deballer(texte: str) -> tuple[list[Faille], list[str], int]:
    """Relit le résultat d'une recherche.

    Le travail qui l'a écrit installe des bibliothèques extérieures. Celui-ci peut écrire dans le
    dépôt : il contrôle donc tout de nouveau.

    Args:
        texte: Ce que rend `emballer`.

    Returns:
        Les failles, les parties qui n'ont pas pu être contrôlées, puis le nombre de failles que la
        recherche n'a pas nommées.

    Raises:
        PanneError: Ce n'est pas un résultat.
    """
    try:
        lu = json.loads(texte)
        trouvees = [nettoyer(brute) for brute in lu["failles"]]
        pannes = [partie for partie in PARTIES if partie in list(lu["pannes"])]
        cachees = lu["cachees"]
    except (ValueError, LookupError, TypeError) as erreur:
        raise PanneError("la recherche n'a pas rendu de résultat") from erreur
    if type(cachees) is not int or cachees < 0:
        raise PanneError("la recherche n'a pas rendu le nombre de failles")
    return trouvees, pannes, cachees


def titre(nombre: int) -> str:
    """Donne le titre de la fiche.

    Args:
        nombre: Combien de failles sont à corriger.

    Returns:
        Le titre.
    """
    return f"Failles connues : {nombre} à corriger"


def non_controlees(pannes: Iterable[str]) -> str:
    """Dit ce qui n'a pas pu être contrôlé.

    Args:
        pannes: « api », « pages », ou les deux.

    Returns:
        Une phrase par partie.
    """
    phrases = {
        "api": "L'API n'a pas pu être contrôlée cette fois.",
        "pages": "Les pages n'ont pas pu être contrôlées cette fois.",
    }
    return " ".join(phrases[partie] for partie in pannes)


def ecrire(trouvees: list[Faille], pannes: list[str]) -> str:
    """Écrit le texte de la fiche.

    Args:
        trouvees: Les failles.
        pannes: Les parties qui n'ont pas pu être contrôlées.

    Returns:
        Le texte, en Markdown.
    """
    montrees = trouvees[:MONTREES]
    lignes = [
        f"<!-- kora:failles {','.join(sorted({faille.nom for faille in montrees}))} -->",
        "Des bibliothèques livrées avec l'application ont une faille connue, dans la branche "
        "principale.",
        "",
        "| Bibliothèque | Version | Faille | Corrigée dans |",
        "| --- | --- | --- | --- |",
    ]
    for faille in montrees:
        nom = f"`{faille.nom}`"
        if faille.noms:
            nom = f"[{nom}](https://osv.dev/vulnerability/{faille.nom})"
        corrigee = f"`{faille.corrigee}`" if faille.corrigee else "pas encore de correction"
        lignes.append(f"| `{faille.paquet}` | `{faille.version}` | {nom} | {corrigee} |")
    if len(trouvees) > MONTREES:
        lignes += ["", f"Et {len(trouvees) - MONTREES} de plus : `kora doctor` les donne toutes."]
    if pannes:
        lignes += ["", f"**{non_controlees(pannes)}**"]
    if voulues := commandes(montrees):
        lignes += [
            "",
            "**Pour corriger,** à la racine du projet :",
            "",
            "```bash",
            *voulues,
            "```",
        ]
    if any(faille.partie == "api" and faille.corrigee for faille in montrees):
        lignes += [
            "",
            "Une version ne bouge pas ? `backend/pyproject.toml` la retient : changez-y sa limite, "
            "puis recommencez.",
        ]
    lignes += [
        "",
        "Lancez ensuite `kora verifier`, puis fusionnez. La fiche se ferme seule le lundi suivant, "
        "ou tout de suite si vous relancez « Failles connues » dans l'onglet « Actions ».",
        "",
        "**Vos clients ne sont protégés qu'avec une nouvelle version :** publiez-la avec "
        "`kora release`, puis installez-la chez eux.",
        "",
        "**Pas encore de correction, et votre code n'est pas touché ?** Acceptez la faille, avec "
        f"la raison, dans `.github/{ACCEPTEES.name}`.",
        "",
        "Ce texte est réécrit à chaque recherche : pour en discuter, ajoutez un commentaire.",
    ]
    return "\n".join(lignes)


def trouver_la_fiche(demander: Demander, depot: str) -> dict[str, Any] | None:
    """Cherche la fiche ouverte par cette CI.

    Args:
        demander: Interroge GitHub.
        depot: Le dépôt, comme « acme/clinique ».

    Returns:
        La fiche, ou None s'il n'y en a pas. Celle d'une personne n'est jamais prise.
    """
    page = 1
    while True:
        lues = demander(
            "GET",
            f"/repos/{depot}/issues?state=open&creator=github-actions%5Bbot%5D"
            f"&sort=created&direction=asc&per_page=100&page={page}",
        )
        fiches = cast("list[dict[str, Any]]", lues)
        for fiche in fiches:
            if "pull_request" not in fiche and MARQUE.match(fiche.get("body") or ""):
                return fiche
        if len(fiches) < 100:
            return None
        page += 1


def est_prive(demander: Demander, depot: str) -> bool:
    """Dit si un dépôt est privé.

    Dans le doute, il est public : une fiche ou un journal y montrerait à tous par où attaquer.

    Args:
        demander: Interroge GitHub.
        depot: Le dépôt, comme « acme/clinique ».

    Returns:
        Vrai si GitHub le dit clairement.
    """
    reglages = cast("dict[str, object]", demander("GET", f"/repos/{depot}"))
    return reglages.get("private") is True


def tenir_la_fiche(
    demander: Demander,
    depot: str,
    trouvees: list[Faille],
    pannes: list[str],
    *,
    cachees: int = 0,
) -> int:
    """Ouvre la fiche des failles, la met à jour, ou la ferme.

    Args:
        demander: Interroge GitHub.
        depot: Le dépôt, comme « acme/clinique ».
        trouvees: Les failles à corriger.
        pannes: Les parties qui n'ont pas pu être contrôlées.
        cachees: Combien de failles la recherche a trouvées sans les nommer.

    Returns:
        Le code de sortie : 1 si une partie n'a pas été contrôlée, si le dépôt est public et a une
        faille, ou si GitHub refuse la fiche.
    """
    if not est_prive(demander, depot):
        nombre = len(trouvees) + cachees
        if nombre:
            print(
                f"{titre(nombre)}. Ce dépôt est public, donc aucune fiche ne les nomme : lancez "
                "« kora doctor » sur votre poste."
            )
        print(non_controlees(pannes))
        return int(bool(nombre or pannes))
    if cachees:
        print(
            f"{titre(cachees)}. La recherche n'a pas su que ce dépôt est privé, et ne les a donc "
            "pas nommées. Relancez « Failles connues ». La fiche reste comme elle est."
        )
        return 1
    try:
        ecrire_la_fiche(demander, depot, trouvees, pannes)
    except HTTPError as refus:
        refus.close()
        print(
            f"GitHub refuse la fiche (code {refus.code}). Activez « Issues » dans les réglages du "
            "dépôt, ou regardez les droits donnés aux workflows de votre organisation."
        )
        dire(trouvees)
        return 1
    return int(bool(pannes))


def ecrire_la_fiche(
    demander: Demander, depot: str, trouvees: list[Faille], pannes: list[str]
) -> None:
    """Met la fiche d'un dépôt privé d'accord avec les failles.

    Args:
        demander: Interroge GitHub.
        depot: Le dépôt, comme « acme/clinique ».
        trouvees: Les failles à corriger.
        pannes: Les parties qui n'ont pas pu être contrôlées.
    """
    fiches = f"/repos/{depot}/issues"
    fiche = trouver_la_fiche(demander, depot)
    contenu = {"title": titre(len(trouvees)), "body": ecrire(trouvees, pannes)}
    if fiche is None:
        if trouvees:
            ouverte = cast("dict[str, object]", demander("POST", fiches, contenu))
            print(f"Fiche n° {ouverte['number']} ouverte.")
        print(non_controlees(pannes) or f"{len(trouvees)} à corriger.")
        return
    numero = int(fiche["number"])
    if pannes:
        # Une faille qui manque aujourd'hui n'est peut-être que pas trouvée.
        print(f"{non_controlees(pannes)} La fiche n° {numero} reste comme elle est.")
        dire(trouvees)
        return
    if not trouvees:
        fin = (
            "Plus aucune faille à corriger dans la branche principale. Si vos clients n'ont pas "
            "encore la correction, publiez une version avec `kora release`."
        )
        demander("POST", f"{fiches}/{numero}/comments", {"body": fin})
        demander("PATCH", f"{fiches}/{numero}", {"state": "closed", "state_reason": "completed"})
        print(f"Fiche n° {numero} fermée.")
        return
    marque = MARQUE.match(fiche["body"])
    avant = set(filter(None, marque[1].split(","))) if marque else set[str]()
    ici = {faille.nom for faille in trouvees[:MONTREES]}
    # Changer le texte ne prévient personne ; un commentaire, si.
    nouvelles = [f"Nouvelle : `{nom}`" for nom in sorted(ici - avant)]
    parties = [f"Corrigée ou acceptée : `{nom}`" for nom in sorted(avant - ici)]
    if contenu["title"] != fiche["title"] or contenu["body"] != fiche["body"]:
        demander("PATCH", f"{fiches}/{numero}", contenu)
    if nouvelles or parties:
        demander("POST", f"{fiches}/{numero}/comments", {"body": "\n".join([*nouvelles, *parties])})
    print(f"Fiche n° {numero} à jour.")


def github(environnement: Mapping[str, str]) -> Demander:
    """Prépare les demandes à l'API de GitHub.

    Args:
        environnement: Donne GITHUB_API_URL et GITHUB_TOKEN.

    Returns:
        De quoi l'interroger.

    Raises:
        PanneError: L'adresse n'est pas en HTTPS : le jeton y passerait en clair.
    """
    base = environnement["GITHUB_API_URL"].rstrip("/")
    if not base.startswith("https://"):
        raise PanneError("l'adresse de GitHub n'est pas en HTTPS")

    def demander(methode: str, chemin: str, corps: Mapping[str, Any] | None = None) -> object:
        """Envoie une demande.

        Args:
            methode: GET, POST ou PATCH.
            chemin: L'adresse, après celle de l'API.
            corps: Ce qui est envoyé.

        Returns:
            La réponse, lue.
        """
        demande = Request(  # noqa: S310
            base + chemin,
            method=methode,
            data=None if corps is None else json.dumps(corps).encode(),
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {environnement['GITHUB_TOKEN']}",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urlopen(demande, timeout=30) as reponse:  # noqa: S310
            return json.loads(reponse.read())

    return demander


def dire(trouvees: list[Faille]) -> None:
    """Écrit les failles dans le terminal, avec de quoi les corriger.

    Args:
        trouvees: Les failles.
    """
    for faille in trouvees:
        remede = f"corrigée dans la {faille.corrigee}" if faille.corrigee else "sans correction"
        print(f"  {faille.paquet} {faille.version} : {faille.nom}, {remede}")
    if voulues := commandes(trouvees):
        print("Pour corriger, à la racine du projet :", *voulues, sep="\n  ")
    if any(not faille.corrigee for faille in trouvees):
        print(
            "Une faille sans correction, qui ne touche pas votre code, s'accepte dans "
            f".github/{ACCEPTEES.name}."
        )


def principal(arguments: list[str], environnement: Mapping[str, str]) -> int:
    """Exécute la commande.

    Args:
        arguments: « api », « pages », « prive », « chercher » ou « fiche ».
        environnement: Les variables données par la CI. « prive » et « chercher » écrivent dans
            GITHUB_OUTPUT ; « chercher » lit PRIVE, et « fiche », RESULTAT. « prive » et « fiche »
            interrogent GitHub, avec GITHUB_TOKEN, GITHUB_REPOSITORY et GITHUB_API_URL.

    Returns:
        Le code de sortie : 0 si tout va bien, 1 s'il y a quelque chose à voir, 2 si la commande ou
        la liste des failles acceptées est mal écrite.
    """
    try:
        match arguments:
            case ["api" | "pages" as partie]:
                trouvees, pannes = chercher([partie])
                dire(trouvees)
                print(non_controlees(pannes) or titre(len(trouvees)))
                return int(bool(trouvees or pannes))
            case ["prive"]:
                try:
                    prive = est_prive(github(environnement), environnement["GITHUB_REPOSITORY"])
                except (PanneError, OSError, ValueError) as doute:
                    print(f"GitHub n'a pas dit si ce dépôt est privé : {doute}")
                    prive = False
                with Path(environnement["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as sortie:
                    sortie.write(f"prive={str(prive).lower()}\n")
                return 0
            case ["chercher"]:
                trouvees, pannes = chercher(PARTIES)
                with Path(environnement["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as sortie:
                    prive = environnement.get("PRIVE") == "true"
                    sortie.write(f"resultat={emballer(trouvees, pannes, prive=prive)}\n")
                print(non_controlees(pannes) or titre(len(trouvees)))
                return 0
            case ["fiche"]:
                trouvees, pannes, cachees = deballer(environnement["RESULTAT"])
                depot = environnement["GITHUB_REPOSITORY"]
                demander = github(environnement)
                return tenir_la_fiche(demander, depot, trouvees, pannes, cachees=cachees)
            case _:
                print("Choisissez : api, pages, prive, chercher ou fiche.", file=sys.stderr)
                return 2
    except ListeIllisibleError as faute:
        print(faute, file=sys.stderr)
        return 2
    except (PanneError, URLError) as panne:
        print(f"Recherche arrêtée : {panne}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:], os.environ))
