"""Origine des demandes, politique des pages et en-têtes de sécurité."""

import base64
import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.types import ASGIApp

from app import securite
from app.comptes.acces import publique
from app.principal import assembler
from app.reglages import Reglages
from tests.donnees import SECRET, socle


def application(front: Path | None, *, domaine: str | None = None) -> ASGIApp:
    """Donne une application avec une route qui modifie quelque chose.

    Args:
        front: Front compilé, ou None pour se placer sous « kora dev ».
        domaine: Domaine de l'installation.

    Returns:
        L'application entière.
    """
    reglages = Reglages(
        hote="127.0.0.1",
        port=1,
        secret=SECRET,
        front=front or Path("absent"),
        domaine=domaine,
        developpement=front is None,
    )
    api = socle(reglages)
    api.add_api_route(
        "/api/essai",
        lambda: "fait",
        methods=["GET", "POST", "PUT", "DELETE"],
        dependencies=[publique()],
    )
    return assembler(api, reglages)


@pytest.mark.parametrize("methode", ["POST", "PUT", "DELETE"])
def test_accepte_les_demandes_de_ses_pages(front: Path, methode: str) -> None:
    client = TestClient(application(front), base_url="https://acme.exemple.ci:8443")

    for entetes in (
        {"origin": "https://acme.exemple.ci:8443"},
        {"origin": "https://ACME.exemple.ci:8443"},
        # Un navigateur qui n'annonce pas l'adresse dit au moins d'où il vient.
        {"sec-fetch-site": "same-origin"},
    ):
        assert client.request(methode, "/api/essai", headers=entetes).status_code == 200


@pytest.mark.parametrize(
    "entetes",
    [
        {},
        {"origin": "null"},
        {"origin": ""},
        {"origin": "https://globex.exemple.ci"},
        {"origin": "https://acme.exemple.ci:444"},
        {"origin": "http://acme.exemple.ci"},
        {"origin": "https://acme.exemple.ci.pirate.example"},
        {"sec-fetch-site": "same-site"},
        {"sec-fetch-site": "none"},
        # L'adresse l'emporte : elle est plus précise.
        {"origin": "https://globex.exemple.ci", "sec-fetch-site": "same-origin"},
        # En production, un visiteur peut écrire cet en-tête lui-même.
        {"origin": "https://pirate.example", "x-forwarded-host": "pirate.example"},
    ],
)
def test_refuse_les_demandes_venues_d_ailleurs(front: Path, entetes: dict[str, str]) -> None:
    client = TestClient(application(front), base_url="https://acme.exemple.ci")

    reponse = client.post("/api/essai", headers=entetes)

    assert reponse.status_code == 403
    assert reponse.headers["content-type"] == "application/problem+json"
    assert reponse.headers["x-content-type-options"] == "nosniff"
    # Lire ne change rien : l'adresse d'origine n'y est pas demandée.
    assert client.get("/api/essai", headers=entetes).status_code == 200


def test_un_relais_en_https_devant_un_serveur_en_http(front: Path) -> None:
    client = TestClient(application(front), base_url="http://intranet.example")

    accepte = client.post("/api/essai", headers={"origin": "https://intranet.example"})

    assert accepte.status_code == 200


def test_en_developpement_l_adresse_visitee_est_celle_de_nextjs() -> None:
    client = TestClient(application(None), base_url="http://127.0.0.1:8081")
    entetes = {"x-forwarded-host": "localhost:8080"}

    for origine, code in (("http://localhost:8080", 200), ("http://127.0.0.1:8081", 403)):
        reponse = client.post("/api/essai", headers={**entetes, "origin": origine})
        assert reponse.status_code == code


def empreinte(script: str) -> str:
    """Calcule l'empreinte d'un script comme un navigateur le fait.

    Args:
        script: Contenu du script.

    Returns:
        L'empreinte, telle qu'elle s'écrit dans une politique.
    """
    return f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'"


@pytest.mark.parametrize("chemin", ["/exemple/", "/exemple", "/exemple/index.html"])
def test_une_page_n_execute_que_ses_scripts(client: TestClient, chemin: str) -> None:
    politique = client.get(chemin).headers["content-security-policy"]

    scripts = next(d for d in politique.split("; ") if d.startswith("script-src "))
    assert set(scripts.split()[1:]) == {
        "'self'",
        empreinte('self.essai = "é < à"'),
        empreinte("alert(1)"),
    }
    assert "frame-ancestors 'none'" in politique


def test_une_page_n_autorise_pas_les_scripts_d_une_autre(client: TestClient) -> None:
    for chemin in ("/", "/inconnue", "/_next/static/a1b2.js"):
        assert "sha256" not in client.get(chemin).headers["content-security-policy"]


def test_l_api_ne_sert_aucune_page(client: TestClient) -> None:
    politique = client.get("/api/etat").headers["content-security-policy"]

    assert politique == "default-src 'none'; frame-ancestors 'none'"


@pytest.mark.parametrize("chemin", ["/", "/api/etat", "/api/inconnue"])
def test_les_autres_en_tetes(client: TestClient, front: Path, chemin: str) -> None:
    entetes = client.get(chemin).headers
    assert entetes["x-content-type-options"] == "nosniff"
    assert entetes["referrer-policy"] == "no-referrer"
    # Sans domaine, le serveur est en HTTP : l'imposer en HTTPS le rendrait injoignable.
    assert "strict-transport-security" not in entetes

    entetes = TestClient(application(front, domaine="exemple.ci")).get(chemin).headers
    assert entetes["strict-transport-security"] == "max-age=31536000"


def test_un_service_exterieur_s_ajoute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(securite, "SOURCES_EXTERIEURES", {"img-src": ["https://cartes.example"]})

    directives = securite.politique().split("; ")
    assert "img-src 'self' data: blob: https://cartes.example" in directives
    assert "connect-src 'self'" in directives


def test_une_faute_dans_les_sources_exterieures_se_voit(monkeypatch: pytest.MonkeyPatch) -> None:
    for sources in ({"image-src": ["https://a.example"]}, {"img-src": ["https://a.example; x"]}):
        monkeypatch.setattr(securite, "SOURCES_EXTERIEURES", sources)
        with pytest.raises(ValueError, match="SOURCES_EXTERIEURES"):
            securite.politique()


def test_la_politique_de_developpement_ajoute_ce_que_nextjs_exige() -> None:
    directives = securite.politique(developpement=True).split("; ")

    assert "script-src 'self' 'unsafe-inline' 'unsafe-eval'" in directives
    assert "connect-src 'self' ws:" in directives
    assert "frame-ancestors 'none'" in directives


def test_un_chemin_n_ecrit_pas_une_fausse_ligne_de_journal(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    refus = client.post("/api/x%0ACompte 1 : connecté", headers={"origin": "https://pirate.test"})
    assert refus.status_code == 403
    assert "\nCompte" not in caplog.text
    assert "/api/x\\nCompte 1 : connecté" in caplog.text
