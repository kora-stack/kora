"""Le code secret d'un service extérieur : annoncé, lu, demandé, et jamais montré."""

import io
import json
import logging
import subprocess
import sys
from collections.abc import Iterator

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from app import projet, services
from app.carnet import Carnet
from app.erreurs import installer
from app.reglages import RACINE, Reglages
from tests.donnees import SECRET

CODE = "code-tres-secret"


@pytest.fixture(autouse=True)
def sms(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Annonce un service de SMS, sans code. À la fin, l'application n'a plus aucun code.

    Args:
        monkeypatch: Remet ensuite les services du projet.

    Yields:
        Rien.
    """
    monkeypatch.setattr(projet, "SERVICES", {"sms": "Clé du service de SMS"}, raising=False)
    services.regler({})
    yield
    services.regler({})


def test_lit_le_code_des_services_annonces() -> None:
    lus = services.lire({"KORA_SERVICE_SMS": CODE, "KORA_SERVICE_AUTRE": "x", "KORA_SECRET": "y"})
    assert lus == {"sms": CODE}
    assert services.lire({"KORA_SERVICE_SMS": ""}) == {}


def test_donne_le_code_regle() -> None:
    assert not services.est_regle("sms")
    services.regler({"sms": CODE})
    assert services.est_regle("sms")
    assert services.secret("sms") == CODE


def test_dit_ce_qui_manque_sans_erreur_interne() -> None:
    api = FastAPI()
    routeur = APIRouter()
    routeur.add_api_route("/envoyer", lambda: services.secret("sms"))
    api.include_router(routeur)
    installer(api, Reglages(hote="127.0.0.1", port=1, secret=SECRET), Carnet(None))

    reponse = TestClient(api).get("/envoyer")

    assert reponse.status_code == 503
    assert "Clé du service de SMS" in reponse.json()["detail"]


def test_un_service_oublie_dans_la_liste_se_dit_au_developpeur() -> None:
    with pytest.raises(KeyError, match=r"app/projet\.py"):
        services.secret("paiement")


@pytest.mark.parametrize(
    "liste",
    [
        {"SMS": "Clé"},
        {"clé": "Clé"},
        {"sms": " "},
        {"sms": "a" * 121},
        {"sms": "a\nb"},
        {"sms": "a\u2028b"},
        {"sms": "\u00a0"},
        {f"s{rang}": "Clé" for rang in range(21)},
    ],
)
def test_refuse_une_liste_mal_remplie(
    monkeypatch: pytest.MonkeyPatch, liste: dict[str, str]
) -> None:
    monkeypatch.setattr(projet, "SERVICES", liste, raising=False)
    with pytest.raises(ValueError, match=r"app/projet\.py"):
        services.annonces()


def test_un_projet_sans_liste_n_a_aucun_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(projet, "SERVICES")
    assert services.annonces() == {}
    assert services.lire({"KORA_SERVICE_SMS": CODE}) == {}


@pytest.mark.parametrize(
    ("developpement", "faire"),
    [(True, "KORA_SERVICE_SMS=… dans le fichier .env"), (False, "kora-wrapper secret regler sms")],
)
def test_le_journal_dit_ce_qui_manque(
    caplog: pytest.LogCaptureFixture, developpement: bool, faire: str
) -> None:
    with caplog.at_level(logging.WARNING, logger="app"):
        services.prevenir(developpement=developpement)
        assert faire in caplog.text
        caplog.clear()
        services.regler({"sms": CODE})
        services.prevenir(developpement=developpement)
    assert not caplog.text


def test_les_reglages_cachent_les_codes() -> None:
    base = {"KORA_PORT": "8080", "KORA_SECRET": SECRET}
    reglages = Reglages.lire(base | {"KORA_SERVICE_SMS": CODE})
    assert reglages.services == {"sms": CODE}
    assert CODE not in repr(reglages)


def test_donne_la_liste_a_kora_build() -> None:
    ecrit = subprocess.run(
        [sys.executable, "-m", "app.services"],
        cwd=RACINE / "backend",
        capture_output=True,
        check=True,
        encoding="utf-8",
    )
    assert all({"nom", "titre"} == set(service) for service in json.loads(ecrit.stdout))


def test_un_titre_a_ses_espaces_insecables(monkeypatch: pytest.MonkeyPatch) -> None:
    titre = "Clé du SMS\u00a0: Orange\u202f?"
    monkeypatch.setattr(projet, "SERVICES", {"sms": titre}, raising=False)
    assert services.annonces() == {"sms": titre}


@pytest.mark.parametrize(
    ("code", "cite"),
    [
        (CODE, f"Bearer {CODE}"),
        ("clé/é+secrète", "https://sms.example/?cle=cl%C3%A9%2F%C3%A9%2Bsecr%C3%A8te"),
        ("-----BEGIN KEY-----\nMIIEvQIBADAN\n-----END KEY-----", "MIIEvQIBADAN"),
        ("-----BEGIN KEY-----\nMIIEvQIBADAN", repr("-----BEGIN KEY-----\nMIIEvQIBADAN")),
    ],
    ids=["en-tête", "adresse", "une ligne", "écrit par Python"],
)
def test_le_journal_n_ecrit_jamais_un_code(code: str, cite: str) -> None:
    services.regler({"sms": code})
    ecrit = io.StringIO()
    sortie = logging.StreamHandler(ecrit)
    # Celui d'une bibliothèque, comme celle qui parle au service.
    autre = logging.getLogger("bibliotheque")
    autre.addHandler(sortie)
    try:
        autre.warning("refusé : %s", cite)
        try:
            raise ValueError(cite)
        except ValueError:
            autre.exception("✗ Travail « %s »", "Rappeler")
        autre.warning("%s jours", 12)
    finally:
        autre.removeHandler(sortie)
    dit = ecrit.getvalue()
    assert dit.count("[code de sms]") == 2
    assert "MIIEvQ" not in dit
    assert cite not in dit
    # La trace reste, avec le genre de l'erreur, et le reste du journal ne change pas.
    assert "ValueError" in dit
    assert "✗ Travail « Rappeler »" in dit
    assert dit.endswith("12 jours\n")


def test_un_code_court_ne_brouille_pas_le_journal() -> None:
    services.regler({"sms": "12"})
    assert services.masquer("12 jours") == "12 jours"
