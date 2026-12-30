"""Montages communs aux tests.

pytest les donne à tout test qui porte leur nom en argument.

Example:
    Interroger l'application dans un test::

        def test_etat(client: TestClient) -> None:
            assert client.get("/api/etat").status_code == 200
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.forme import tous_les_champs
from app.principal import assembler
from app.reglages import Reglages
from tests.attaques import PEU_PROFONDE
from tests.charge import ELEMENTS, LIGNES, NON_MESUREE, PEINE, PERSONNES, REQUETES
from tests.couverture import surveiller
from tests.donnees import (
    PAGE,
    SECRET,
    Adresses,
    Horloge,
    navigateur,
    ouvrir_a_jour,
    socle,
    vider,
)
from tests.scene import Scene

pytest_plugins = ["tests.etapes", "tests.navigateur", "tests.preuve"]
"""Phrases communes aux scénarios, que tout fichier « test_scenarios.py » connaît, et ce que
« kora report » dit d'eux."""


def choisir_la_base() -> None:
    """Donne sa base à cet ouvrier, si les tests se lancent à plusieurs.

    « kora test » prépare une base par ouvrier, et numérote leurs adresses. Un ouvrier
    sans la sienne n'en a aucune : partager celle d'un autre mélangerait leurs tests.
    """
    ouvrier = os.environ.get("PYTEST_XDIST_WORKER")
    if ouvrier is None:
        return
    rang = ouvrier.removeprefix("gw")
    for nom in ("KORA_BASE", "KORA_BASE_PROPRIETAIRE"):
        os.environ[nom] = os.environ.get(f"{nom}_{rang}", "")


def pytest_configure(config: pytest.Config) -> None:
    """Donne sa base à chaque ouvrier, et règle les seuils de couverture.

    Args:
        config: Ce qui a été demandé à pytest.
    """
    choisir_la_base()
    surveiller(config)


REMARQUES = {
    PEU_PROFONDE: (
        "Attaques peu profondes",
        "Donnez à ces routes un exemple juste, dans leur contrat.",
    ),
    PEINE: (
        "Listes qui peinent",
        f"Avec {ELEMENTS} éléments et {PERSONNES} personnes à la fois. "
        f"Au plus : une seconde, {REQUETES} requêtes, {LIGNES} lignes lues.",
    ),
    NON_MESUREE: (
        "Listes non mesurées",
        "Rien ne dit si elles tiendront une fois pleines. La raison suit.",
    ),
}
"""Titre et conseil de chaque sorte de remarque. « kora verifier » reconnaît ces titres."""


def pytest_make_parametrize_id(val: object, argname: str) -> str | None:
    """Nomme un cas de test dont une valeur est faite d'octets, sans citer ces octets.

    Une archive créée pour un test contient l'heure : son nom changerait d'une seconde à l'autre,
    et les ouvriers qui se partagent les tests refuseraient de partir avec des listes différentes.

    Args:
        val: La valeur.
        argname: Le nom de l'argument qui la reçoit.

    Returns:
        Le nom de l'argument pour des octets. None pour laisser pytest choisir.
    """
    return argname if isinstance(val, bytes) else None


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Dit à la fin ce que des tests réussis ont remarqué, et qui n'est pas un échec.

    Args:
        terminalreporter: Le compte rendu de pytest.
    """
    rendus: list[pytest.TestReport] = terminalreporter.stats.get("passed", [])
    for genre, (titre, conseil) in REMARQUES.items():
        phrases = [dit for r in rendus for nom, dit in r.user_properties if nom == genre]
        if phrases:
            terminalreporter.section(titre)
            terminalreporter.line(conseil)
            for dit in phrases:
                terminalreporter.line(str(dit)[:300])


@pytest.fixture(autouse=True)
def hors_d_une_demande() -> Iterator[None]:
    """Commence chaque test comme l'application hors d'une demande : aucun champ n'est caché.

    Un test qui appelle « ouvrir_les_champs » dans son propre fil laisserait sinon ses droits au
    suivant, qui échouerait ou non selon l'ordre.

    Yields:
        Rien.
    """
    with tous_les_champs():
        yield


@pytest.fixture
def front(tmp_path: Path) -> Path:
    """Écrit un front compilé réduit à quelques fichiers.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier, à donner à Reglages.front.
    """
    dossier = tmp_path / "out"
    (dossier / "_next" / "static").mkdir(parents=True)
    (dossier / "index.html").write_text("<h1>Accueil</h1>", encoding="utf-8")
    (dossier / "exemple").mkdir()
    (dossier / "exemple" / "index.html").write_text(PAGE, encoding="utf-8")
    (dossier / "404.html").write_text("<h1>Page introuvable</h1>", encoding="utf-8")
    (dossier / "_next" / "static" / "a1b2.js").write_text("1", encoding="utf-8")
    return dossier


@pytest.fixture
def api() -> FastAPI:
    """Crée l'API seule, à laquelle un test peut ajouter des routes.

    Returns:
        La même API que celle de « client », si le test demande les deux.
    """
    return socle(Reglages(hote="127.0.0.1", port=1, secret=SECRET))


@pytest.fixture
def client(api: FastAPI, front: Path) -> TestClient:
    """Ouvre un navigateur simulé devant l'application entière.

    Args:
        api: L'API du test.
        front: Le front compilé du test.

    Returns:
        Un client qui envoie des demandes sans ouvrir de port.
    """
    return navigateur(
        assembler(api, Reglages(hote="127.0.0.1", port=1, secret=SECRET, front=front))
    )


@pytest.fixture
def horloge(monkeypatch: pytest.MonkeyPatch) -> Horloge:
    """Arrête l'heure de l'application, que le test avance lui-même.

    Args:
        monkeypatch: Outil de pytest, qui remet la vraie heure à la fin.

    Returns:
        L'heure du test.
    """
    arretee = Horloge()
    monkeypatch.setattr("app.horloge.maintenant", lambda: arretee.heure)
    return arretee


@pytest.fixture
def anyio_backend() -> str:
    """Choisit la boucle des tests asynchrones, marqués « pytest.mark.anyio ».

    Returns:
        « asyncio », celle de l'application.
    """
    return "asyncio"


@pytest.fixture
def base_vide() -> Iterator[Adresses]:
    """Donne une vraie base PostgreSQL, vide.

    Un test qui la demande échoue si elle manque : le sauter ferait croire que la
    séparation des clients est contrôlée.

    Yields:
        Les adresses de la base. Elle est vidée de nouveau à la fin du test.
    """
    adresses = lire_les_adresses()
    vider(adresses)
    yield adresses
    vider(adresses)


def lire_les_adresses() -> Adresses:
    """Lit où est la base de test.

    Returns:
        Ses adresses. Le test échoue si elle manque.
    """
    application = os.environ.get("KORA_BASE")
    proprietaire = os.environ.get("KORA_BASE_PROPRIETAIRE")
    if not application or not proprietaire:
        if "PYTEST_XDIST_WORKER" in os.environ:
            pytest.fail(
                "Cet ouvrier n'a pas sa base : lancez « kora test --ouvriers 4 », sans « -n ».",
                pytrace=False,
            )
        pytest.fail("Ce test demande PostgreSQL : lancez « kora test ».", pytrace=False)
    return Adresses(application, proprietaire)


@pytest.fixture
def base_a_jour() -> Adresses:
    """Donne une vraie base PostgreSQL, avec toutes les migrations et aucune donnée d'un autre test.

    Returns:
        Les adresses de la base.
    """
    adresses = lire_les_adresses()
    ouvrir_a_jour(adresses)
    return adresses


@pytest.fixture
def scene(base_a_jour: Adresses, front: Path, tmp_path: Path) -> Scene:
    """Prépare l'application et ses deux clients.

    Args:
        base_a_jour: Adresses de la base.
        front: Front compilé.
        tmp_path: Dossier temporaire du test.

    Returns:
        La scène.
    """
    return Scene(base_a_jour, front, tmp_path / "application")


@pytest.fixture
def visite(scene: Scene) -> Iterator[TestClient]:
    """Ouvre un navigateur chez « acme ».

    Args:
        scene: L'application.

    Yields:
        Le navigateur.
    """
    with scene.ouvrir() as navigateur_ouvert:
        yield navigateur_ouvert
