"""Failles connues : lues, acceptées à un seul endroit, et dites dans une seule fiche."""

import json
import shutil
import subprocess
from collections.abc import Mapping
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from outils import failles
from outils.failles import Faille, PanneError

JINJA = {
    "name": "jinja2",
    "version": "2.10",
    "vulns": [
        {
            "id": "PYSEC-2021-66",
            "fix_versions": ["2.11.3"],
            "aliases": ["CVE-2020-28493", "GHSA-g3rq-g295-4j3m"],
            "description": "Un texte long.",
        }
    ],
}
"""Une réponse de pip-audit, réduite à un paquet."""

PILLOW = {
    "name": "pillow",
    "version": "13.0.0",
    "vulns": [
        {"id": "CVE-2026-137940", "fix_versions": [], "aliases": ["GHSA-rr9w-vmjp-9cg9"]},
    ],
}
"""Une faille que personne n'a encore corrigée."""


def avis(**changements: object) -> dict[str, Any]:
    """Donne un avis de « pnpm audit ».

    Args:
        **changements: Ce qui diffère d'un avis critique et corrigé, sur une dépendance directe.

    Returns:
        L'avis.
    """
    return {
        "findings": [{"version": "0.0.8", "paths": [".>minimist"], "dev": False}],
        "module_name": "minimist",
        "patched_versions": ">=0.2.4",
        "severity": "critical",
        "github_advisory_id": "GHSA-xvch-5gv4-984h",
    } | changements


def api(*paquets: dict[str, Any]) -> list[Faille]:
    """Lit une réponse de pip-audit.

    Args:
        *paquets: Les bibliothèques qu'elle donne.

    Returns:
        Leurs failles.
    """
    return failles.lire_api(json.dumps({"dependencies": list(paquets)}))


def pages(*lus: dict[str, Any]) -> list[Faille]:
    """Lit une réponse de « pnpm audit ».

    Args:
        *lus: Les avis qu'elle donne.

    Returns:
        Leurs failles critiques.
    """
    return failles.lire_pages(json.dumps({"advisories": {str(i): un for i, un in enumerate(lus)}}))


def test_une_faille_de_l_api_porte_son_numero_cve_et_sa_correction() -> None:
    (lue,) = api({"name": "alembic", "version": "1.20.1", "vulns": []}, JINJA)
    assert (lue.paquet, lue.version, lue.nom, lue.corrigee) == (
        "jinja2",
        "2.10",
        "CVE-2020-28493",
        "2.11.3",
    )
    assert failles.commandes([lue]) == ["kora uv lock --project backend --upgrade-package jinja2"]


@pytest.mark.parametrize(
    ("changements", "commande"),
    [
        ({}, "kora pnpm --dir frontend add minimist@0.2.4"),
        (
            {"findings": [{"version": "0.0.8", "paths": [".>mkdirp>minimist"], "dev": False}]},
            "kora pnpm --dir frontend audit --fix",
        ),
        ({"patched_versions": "<0.0.0"}, ""),
        ({"patched_versions": ">=1.2.0 <2 || >=3.1.0"}, ""),
    ],
)
def test_une_faille_des_pages_donne_la_bonne_commande(
    changements: dict[str, Any], commande: str
) -> None:
    (lue,) = pages(avis(**changements))
    assert lue.nom == "GHSA-xvch-5gv4-984h"
    assert failles.commandes([lue]) == ([commande] if commande else [])


@pytest.mark.parametrize("ordre", [("16.9.4", "16.10.1"), ("16.10.1", "16.9.4")])
def test_deux_failles_d_une_bibliotheque_donnent_une_seule_commande(
    ordre: tuple[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Deux commandes se déferaient : la seconde remettrait la version la plus basse."""
    trouvees = pages(
        *(avis(module_name="next", patched_versions=f">={version}") for version in ordre)
    )
    voulue = "kora pnpm --dir frontend add next@16.10.1"
    assert failles.commandes(trouvees) == [voulue]
    failles.dire(trouvees)
    for texte in (failles.ecrire(trouvees, []), capsys.readouterr().out):
        assert texte.count("add next@") == 1
        assert voulue in texte


def test_cote_pages_seule_une_faille_critique_compte() -> None:
    assert pages(avis(severity="high"), avis(severity="moderate")) == []


@pytest.mark.parametrize(
    "piege",
    [
        "x; rm -rf ~",
        "$(id)",
        "`id`",
        "--index-url=http://a.example",
        "a\nb",
        "@tous",
        "a|b",
        "<img>",
        "é" * 9,
    ],
)
def test_un_nom_piege_ne_donne_ni_commande_ni_texte(piege: str) -> None:
    trouvees = [
        *api(JINJA | {"name": piege}),
        *pages(avis(module_name=piege), avis(patched_versions=f">={piege}")),
        *api(JINJA | {"vulns": [{"id": piege, "fix_versions": [piege], "aliases": [piege]}]}),
    ]
    assert len(trouvees) == 4
    texte = failles.ecrire(trouvees, [])
    assert piege not in texte
    assert not any(piege in commande for commande in failles.commandes(trouvees))


@pytest.mark.parametrize(
    "reponse", ["", "Error: ERR_PNPM_AUDIT_BAD_RESPONSE", "[]", "{}", '{"error": {"code": "E500"}}']
)
def test_une_reponse_sans_liste_est_une_panne(reponse: str) -> None:
    with pytest.raises(PanneError):
        failles.lire_api(reponse)
    with pytest.raises(PanneError):
        failles.lire_pages(reponse)


def liste(tmp_path: Path, texte: str) -> Path:
    """Écrit une liste de failles acceptées.

    Args:
        tmp_path: Le dossier du test.
        texte: Le contenu du fichier.

    Returns:
        Le fichier.
    """
    fichier = tmp_path / "failles-acceptees.toml"
    fichier.write_text(texte, "utf-8")
    return fichier


def test_une_faille_sans_correction_s_accepte_par_n_importe_lequel_de_ses_noms(
    tmp_path: Path,
) -> None:
    fichier = liste(tmp_path, '[[faille]]\nnom = "GHSA-rr9w-vmjp-9cg9"\nraison = "Pas employé."\n')
    acceptees = failles.lire_acceptees(fichier)
    assert failles.a_corriger(api(PILLOW), acceptees) == []


def test_une_faille_acceptee_revient_des_qu_elle_a_une_correction(tmp_path: Path) -> None:
    fichier = liste(tmp_path, '[[faille]]\nnom = "CVE-2020-28493"\nraison = "Pas employé."\n')
    assert failles.a_corriger(api(JINJA), failles.lire_acceptees(fichier)) == api(JINJA)


def test_une_faille_decrite_deux_fois_n_en_fait_qu_une() -> None:
    """Deux registres la décrivent, et un seul sait qu'elle est corrigée."""
    decrite: list[dict[str, Any]] = [
        {"id": "PYSEC-2026-2206", "fix_versions": [], "aliases": ["CVE-2026-44708"]},
        {"id": "GHSA-8g87-j6q8-g93x", "fix_versions": ["3.2.1"], "aliases": ["CVE-2026-44708"]},
        {"id": "CVE-2026-1", "fix_versions": [], "aliases": []},
    ]
    trouvees = api({"name": "mistune", "version": "2.0.2", "vulns": decrite})
    acceptees = {"CVE-2026-44708": "Une raison."}
    premiere, seconde = failles.a_corriger(trouvees, acceptees)
    assert premiere.noms == ("PYSEC-2026-2206", "CVE-2026-44708", "GHSA-8g87-j6q8-g93x")
    assert premiere.corrigee == "3.2.1"
    assert seconde.nom == "CVE-2026-1"


def test_sans_liste_rien_n_est_accepte(tmp_path: Path) -> None:
    assert failles.lire_acceptees(tmp_path / "absente.toml") == {}


@pytest.mark.parametrize(
    "texte",
    [
        "[[faille]",
        '[[faille]]\nnom = "CVE-2020-28493"\n',
        '[[faille]]\nnom = "CVE-2020-28493"\nraison = " "\n',
        '[[faille]]\nnom = "pillow"\nraison = "Pas employé."\n',
        '[[failles]]\nnom = "CVE-2020-28493"\nraison = "Pas employé."\n',
    ],
)
def test_une_liste_mal_ecrite_est_refusee(tmp_path: Path, texte: str) -> None:
    with pytest.raises(failles.ListeIllisibleError, match=r"failles-acceptees\.toml"):
        failles.lire_acceptees(liste(tmp_path, texte))


def test_la_liste_livree_se_lit_et_donne_ses_raisons() -> None:
    assert all(failles.lire_acceptees(failles.ACCEPTEES).values())


class FauxGitHub:
    """Un dépôt GitHub en mémoire : ses fiches, et ce qu'on lui a demandé."""

    def __init__(self, *, prive: object = True) -> None:
        """Crée un dépôt sans fiche.

        Args:
            prive: Ce que GitHub répond à « ce dépôt est-il privé ? ».
        """
        self.prive = prive
        self.fiches: list[dict[str, Any]] = []
        self.commentaires: list[str] = []
        self.ecritures = 0

    def __call__(self, methode: str, chemin: str, corps: Mapping[str, Any] | None = None) -> object:
        """Répond comme l'API de GitHub.

        Args:
            methode: GET, POST ou PATCH.
            chemin: L'adresse, après celle de l'API.
            corps: Ce qui est envoyé.

        Returns:
            La réponse.

        Raises:
            AssertionError: Le script a demandé autre chose.
        """
        adresse = urlsplit(chemin)
        morceaux = adresse.path.removeprefix("/repos/acme/clinique").strip("/").split("/")
        self.ecritures += methode != "GET"
        match methode, morceaux:
            case "GET", [""]:
                return {"private": self.prive}
            case "GET", ["issues"]:
                demande = parse_qs(adresse.query)
                assert demande["creator"] == ["github-actions[bot]"]
                page = int(demande["page"][0])
                ouvertes = [une for une in self.fiches if une["state"] == "open"]
                return ouvertes[(page - 1) * 100 : page * 100]
            case "POST", ["issues"]:
                assert corps is not None
                self.fiches.append({"number": len(self.fiches) + 1, "state": "open", **corps})
                return self.fiches[-1]
            case "PATCH", ["issues", numero]:
                assert corps is not None
                self.fiches[int(numero) - 1].update(corps)
                return self.fiches[int(numero) - 1]
            case "POST", ["issues", _, "comments"]:
                assert corps is not None
                self.commentaires.append(corps["body"])
                return {}
            case _:
                raise AssertionError((methode, chemin))


def tenir(github: FauxGitHub, trouvees: list[Faille], *pannes: str) -> int:
    """Tient la fiche du dépôt d'essai.

    Args:
        github: Le dépôt en mémoire.
        trouvees: Les failles à corriger.
        *pannes: Les parties qui n'ont pas pu être contrôlées.

    Returns:
        Le code de sortie.
    """
    return failles.tenir_la_fiche(github, "acme/clinique", trouvees, list(pannes))


def test_une_seule_fiche_s_ouvre_se_met_a_jour_puis_se_ferme() -> None:
    github = FauxGitHub()
    assert tenir(github, api(JINJA)) == 0
    (fiche,) = github.fiches
    assert fiche["title"] == "Failles connues : 1 à corriger"
    assert "`jinja2`" in fiche["body"]
    assert "kora uv lock --project backend --upgrade-package jinja2" in fiche["body"]

    # Rien de neuf la semaine suivante : personne n'est dérangé.
    ecritures = github.ecritures
    assert tenir(github, api(JINJA)) == 0
    assert github.ecritures == ecritures

    assert tenir(github, [*api(JINJA), *pages(avis())]) == 0
    assert len(github.fiches) == 1
    assert fiche["title"] == "Failles connues : 2 à corriger"
    assert "Nouvelle : `GHSA-xvch-5gv4-984h`" in github.commentaires[-1]

    assert tenir(github, pages(avis())) == 0
    assert "Corrigée ou acceptée : `CVE-2020-28493`" in github.commentaires[-1]

    assert tenir(github, []) == 0
    assert (len(github.fiches), fiche["state"]) == (1, "closed")
    assert "kora release" in github.commentaires[-1]

    # Une autre faille, plus tard : une autre fiche, et l'ancienne garde son histoire.
    assert tenir(github, api(JINJA)) == 0
    assert [une["state"] for une in github.fiches] == ["closed", "open"]


def test_une_panne_se_dit_et_ne_ferme_pas_la_fiche(capsys: pytest.CaptureFixture[str]) -> None:
    github = FauxGitHub()
    tenir(github, api(JINJA))
    avant = dict(github.fiches[0]), github.ecritures
    assert tenir(github, [], "api") == 1
    assert (github.fiches[0], github.ecritures) == avant
    assert "L'API n'a pas pu être contrôlée" in capsys.readouterr().out


def test_une_panne_d_un_cote_n_empeche_pas_de_dire_les_failles_de_l_autre() -> None:
    github = FauxGitHub()
    assert tenir(github, api(JINJA), "pages") == 1
    assert "`jinja2`" in github.fiches[0]["body"]
    assert "Les pages n'ont pas pu être contrôlées" in github.fiches[0]["body"]


@pytest.mark.parametrize("prive", [False, None, "true"])
def test_un_depot_public_n_a_ni_fiche_ni_nom_dans_le_journal(
    prive: object, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FauxGitHub(prive=prive)
    assert tenir(github, api(JINJA)) == 1
    assert github.fiches == []
    dit = capsys.readouterr().out
    assert "kora doctor" in dit
    assert "jinja2" not in dit
    assert "CVE" not in dit
    assert tenir(github, []) == 0


def test_un_resultat_cache_ne_touche_pas_a_la_fiche(capsys: pytest.CaptureFixture[str]) -> None:
    """La recherche a cru le dépôt public, à tort : elle n'a remis qu'un nombre."""
    github = FauxGitHub()
    tenir(github, api(JINJA))
    avant = [dict(une) for une in github.fiches]
    assert failles.tenir_la_fiche(github, "acme/clinique", [], [], cachees=2) == 1
    assert github.fiches == avant
    assert "Relancez" in capsys.readouterr().out


def test_dans_un_depot_public_un_nombre_suffit_a_echouer(
    capsys: pytest.CaptureFixture[str],
) -> None:
    github = FauxGitHub(prive=False)
    assert failles.tenir_la_fiche(github, "acme/clinique", [], [], cachees=2) == 1
    assert github.fiches == []
    assert "2 à corriger" in capsys.readouterr().out


def test_la_fiche_d_une_personne_n_est_jamais_touchee() -> None:
    github = FauxGitHub()
    github("POST", "/repos/acme/clinique/issues", {"title": "Failles connues", "body": "À voir."})
    github(
        "POST",
        "/repos/acme/clinique/issues",
        {"title": "PR", "body": "<!-- kora:failles  -->", "pull_request": {}},
    )
    tenir(github, [])
    assert [une["state"] for une in github.fiches] == ["open", "open"]


def test_la_fiche_se_retrouve_apres_cent_autres() -> None:
    github = FauxGitHub()
    for _ in range(100):
        github("POST", "/repos/acme/clinique/issues", {"title": "Autre", "body": None})
    tenir(github, api(JINJA))
    tenir(github, api(JINJA))
    assert len(github.fiches) == 101


def test_un_depot_sans_fiches_le_dit(capsys: pytest.CaptureFixture[str]) -> None:
    def refuser(methode: str, chemin: str, corps: Mapping[str, Any] | None = None) -> object:
        """Répond comme un dépôt privé où « Issues » est éteint.

        Args:
            methode: GET, POST ou PATCH.
            chemin: L'adresse, après celle de l'API.
            corps: Ce qui est envoyé.

        Returns:
            Les réglages du dépôt.

        Raises:
            HTTPError: Toute autre demande.
        """
        if chemin == "/repos/acme/clinique":
            return {"private": True}
        raise HTTPError(chemin, 410, "Gone", Message(), BytesIO())

    assert failles.tenir_la_fiche(refuser, "acme/clinique", api(JINJA), []) == 1
    dit = capsys.readouterr().out
    assert "Issues" in dit
    assert "jinja2" in dit


def test_le_resultat_passe_d_un_travail_a_l_autre_sur_une_ligne() -> None:
    trouvees = [*api(JINJA), *pages(avis())]
    texte = failles.emballer(trouvees, ["pages"], prive=True)
    assert "\n" not in texte
    assert failles.deballer(texte) == (trouvees, ["pages"], 0)


def test_un_resultat_force_est_nettoye_de_nouveau() -> None:
    """Le premier travail installe des bibliothèques : le second ne le croit pas sur parole."""
    piege = {
        "partie": "api",
        "paquet": "x`](http://a.example) @tous",
        "version": "$(id)",
        "noms": ["<!-- -->"],
        "corrigee": "1; id",
        "directe": True,
    }
    (lue,), pannes, _ = failles.deballer(
        json.dumps({"failles": [piege], "cachees": 0, "pannes": ["api", "$(id)"]})
    )
    texte = failles.ecrire([lue], pannes)
    assert not any(morceau in texte for morceau in ("a.example", "@tous", "$(id)", "1; id"))
    assert pannes == ["api"]


@pytest.mark.parametrize(
    "texte",
    [
        "",
        "null",
        "[1]",
        '{"failles": 3}',
        '{"failles": [], "cachees": 0, "pannes": 1}',
        '{"failles": [], "pannes": []}',
        '{"failles": [], "cachees": "2", "pannes": []}',
        '{"failles": [], "cachees": -1, "pannes": []}',
    ],
)
def test_un_resultat_illisible_arrete_tout(texte: str) -> None:
    with pytest.raises(PanneError):
        failles.deballer(texte)


def jouer(monkeypatch: pytest.MonkeyPatch, *reponses: tuple[int, str, str]) -> list[list[str]]:
    """Remplace les outils par des réponses toutes prêtes.

    Args:
        monkeypatch: Remet les vrais ensuite.
        *reponses: Code, sortie et erreurs de chaque lancement, dans l'ordre. La dernière se répète.

    Returns:
        Les commandes lancées, à mesure.
    """
    lancees: list[list[str]] = []

    def trouver(nom: str) -> str:
        """Trouve toujours l'outil.

        Args:
            nom: Son nom.

        Returns:
            Son chemin.
        """
        return f"/outils/{nom}"

    def lancer(commande: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        """Rend la réponse suivante.

        Args:
            commande: L'outil et ses arguments, retenus.
            **_: Les réglages de `subprocess.run`, sans effet ici.

        Returns:
            Le lancement terminé.
        """
        lancees.append(commande)
        code, sortie, erreurs = reponses[min(len(lancees), len(reponses)) - 1]
        return subprocess.CompletedProcess(commande, code, sortie, erreurs)

    monkeypatch.setattr(subprocess, "run", lancer)
    monkeypatch.setattr(shutil, "which", trouver)
    monkeypatch.setattr(failles, "ATTENTE", 0)
    monkeypatch.setattr(failles, "ACCEPTEES", Path("absente.toml"))
    return lancees


PROPRE = (0, '{"advisories": {}}', "")
FAUTIF = (1, json.dumps({"advisories": {"1": avis()}}), "")
COUPE = (1, "", "error sending request for url")


def test_en_ci_une_faille_arrete_et_donne_la_commande(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    jouer(monkeypatch, FAUTIF)
    assert failles.principal(["pages"], {}) == 1
    assert "kora pnpm --dir frontend add minimist@0.2.4" in capsys.readouterr().out


def test_en_ci_rien_a_corriger_passe(monkeypatch: pytest.MonkeyPatch) -> None:
    jouer(monkeypatch, PROPRE)
    assert failles.principal(["pages"], {}) == 0


def test_une_coupure_se_reessaie_puis_se_dit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    jouer(monkeypatch, COUPE, PROPRE)
    assert failles.principal(["pages"], {}) == 0
    lancees = jouer(monkeypatch, COUPE)
    assert failles.principal(["pages"], {}) == 1
    assert len(lancees) == failles.ESSAIS
    assert "n'ont pas pu être contrôlées" in capsys.readouterr().out


def test_le_lundi_la_recherche_remet_son_resultat_sans_nommer_de_faille(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    jouer(monkeypatch, (0, "", ""), (1, json.dumps({"dependencies": [JINJA]}), ""), COUPE)
    sortie = tmp_path / "sortie"
    depot = {"GITHUB_OUTPUT": str(sortie), "PRIVE": "true"}
    assert failles.principal(["chercher"], depot) == 0
    nom, _, valeur = sortie.read_text("utf-8").strip().partition("=")
    assert nom == "resultat"
    assert failles.deballer(valeur) == (api(JINJA), ["pages"], 0)
    # Le journal d'un dépôt public se lit par tous.
    journal = capsys.readouterr().out
    assert "jinja2" not in journal
    assert "Les pages n'ont pas pu être contrôlées" in journal


@pytest.mark.parametrize("prive", [{}, {"PRIVE": ""}, {"PRIVE": "false"}])
def test_dans_un_depot_public_la_recherche_ne_remet_qu_un_nombre(
    prive: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """GitHub écrit dans le journal, lu par tous, ce qu'un travail remet à un autre."""
    jouer(monkeypatch, (0, "", ""), (1, json.dumps({"dependencies": [JINJA]}), ""), FAUTIF)
    sortie = tmp_path / "sortie"
    assert failles.principal(["chercher"], {"GITHUB_OUTPUT": str(sortie), **prive}) == 0
    ecrit = sortie.read_text("utf-8")
    for secret in ("jinja2", "2.10", "2.11.3", "minimist", "CVE", "GHSA", "PYSEC"):
        assert secret not in ecrit
    assert failles.deballer(ecrit.partition("=")[2]) == ([], [], 2)


@pytest.mark.parametrize(
    ("reponse", "attendu"),
    [
        (b'{"private": true}', "true"),
        (b'{"private": false}', "false"),
        (b"{}", "false"),
        (b"<html>", "false"),
        (None, "false"),
    ],
)
def test_dans_le_doute_le_depot_est_public(
    reponse: bytes | None, attendu: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def ouvrir(demande: Request, timeout: int) -> BytesIO:
        """Rend la réponse voulue sur le dépôt.

        Args:
            demande: La demande préparée par le script.
            timeout: Son attente la plus longue, en secondes.

        Returns:
            La réponse, à lire.

        Raises:
            URLError: GitHub ne répond pas.
        """
        assert demande.full_url.endswith("/repos/acme/clinique")
        assert timeout
        if reponse is None:
            raise URLError("coupé")
        return BytesIO(reponse)

    monkeypatch.setattr(failles, "urlopen", ouvrir)
    sortie = tmp_path / "sortie"
    assert failles.principal(["prive"], {**ENVIRONNEMENT, "GITHUB_OUTPUT": str(sortie)}) == 0
    assert sortie.read_text("utf-8") == f"prive={attendu}\n"


def test_une_commande_inconnue_donne_l_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert failles.principal(["tout"], {}) == 2
    assert "api, pages, prive, chercher ou fiche" in capsys.readouterr().err


ENVIRONNEMENT = {
    "RESULTAT": failles.emballer(api(JINJA), [], prive=True),
    "GITHUB_REPOSITORY": "acme/clinique",
    "GITHUB_API_URL": "https://api.github.example",
    "GITHUB_TOKEN": "jeton-invente",
}
"""Ce que GitHub donne au travail qui tient la fiche."""


def test_la_fiche_passe_par_l_api_de_github(monkeypatch: pytest.MonkeyPatch) -> None:
    depot = FauxGitHub()

    def ouvrir(demande: Request, timeout: int) -> BytesIO:
        """Répond comme l'API de GitHub.

        Args:
            demande: La demande préparée par le script.
            timeout: Son attente la plus longue, en secondes.

        Returns:
            La réponse, à lire.
        """
        assert timeout
        assert demande.get_header("Authorization") == "Bearer jeton-invente"
        corps = json.loads(demande.data) if isinstance(demande.data, bytes) else None
        chemin = demande.full_url.removeprefix(ENVIRONNEMENT["GITHUB_API_URL"])
        return BytesIO(json.dumps(depot(demande.get_method(), chemin, corps)).encode())

    monkeypatch.setattr(failles, "urlopen", ouvrir)
    assert failles.principal(["fiche"], ENVIRONNEMENT) == 0
    assert [une["title"] for une in depot.fiches] == [failles.titre(1)]


def test_le_jeton_ne_part_jamais_en_clair(capsys: pytest.CaptureFixture[str]) -> None:
    clair = {**ENVIRONNEMENT, "GITHUB_API_URL": "http://api.github.example"}
    assert failles.principal(["fiche"], clair) == 1
    ecrit = capsys.readouterr()
    assert "HTTPS" in ecrit.err
    assert "jeton-invente" not in ecrit.out + ecrit.err
