"""Pages du front compilé, servies par FastAPI."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.front import FrontAbsentError
from app.principal import creer
from app.reglages import Reglages
from tests.donnees import SECRET


def test_sert_la_page_d_accueil_a_revérifier(client: TestClient) -> None:
    reponse = client.get("/")

    assert reponse.status_code == 200
    assert "Accueil" in reponse.text
    assert reponse.headers["cache-control"] == "no-cache"


def test_garde_un_an_les_fichiers_au_nom_unique(client: TestClient) -> None:
    reponse = client.get("/_next/static/a1b2.js")

    assert reponse.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_une_page_inconnue_rend_la_page_404(client: TestClient) -> None:
    reponse = client.get("/inconnue", headers={"accept": "text/html"})

    assert reponse.status_code == 404
    assert "Page introuvable" in reponse.text
    assert reponse.headers["cache-control"] == "no-cache"


def test_un_fichier_absent_n_est_pas_garde_un_an(client: TestClient) -> None:
    reponse = client.get("/_next/static/absent.js")

    assert reponse.status_code == 404
    assert reponse.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("chemin", ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt"])
def test_ne_sort_pas_du_dossier_du_front(client: TestClient, front: Path, chemin: str) -> None:
    # Un fichier juste au-dessus du dossier servi, que chaque adresse vise.
    (front.parent / "secret.txt").write_text("secret", encoding="utf-8")

    assert "secret" not in client.get(chemin).text


def test_refuse_de_demarrer_sans_front_compile(tmp_path: Path) -> None:
    with pytest.raises(FrontAbsentError, match="kora pnpm --dir frontend build"):
        creer(Reglages(hote="127.0.0.1", port=1, secret=SECRET, front=tmp_path / "absent"))


def test_en_developpement_ne_sert_que_l_api(tmp_path: Path) -> None:
    reglages = Reglages(
        hote="127.0.0.1", port=1, secret=SECRET, front=tmp_path / "absent", developpement=True
    )
    client = TestClient(creer(reglages))

    assert client.get("/api/etat").status_code == 200
    assert client.get("/").status_code == 404
