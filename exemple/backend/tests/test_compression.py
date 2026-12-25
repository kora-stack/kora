"""Pages envoyées compressées, telles que « pnpm build » les a préparées."""

import gzip
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SCRIPT = "/_next/static/a1b2.js"


@pytest.fixture
def front(front: Path) -> Path:
    """Ajoute au front des fichiers compressés.

    Args:
        front: Le front des autres tests.

    Returns:
        Le même dossier. Le contenu « br » n'est pas du vrai Brotli : Python ne sait pas
        en écrire, et l'application l'envoie sans le lire.
    """
    for nom in ("index.html", "exemple/index.html", SCRIPT.lstrip("/")):
        fichier = front / nom
        fichier.with_name(f"{fichier.name}.gz").write_bytes(gzip.compress(fichier.read_bytes()))
        fichier.with_name(f"{fichier.name}.br").write_bytes(b"brotli de " + nom.encode())
    return front


def lire(client: TestClient, chemin: str, accepte: str) -> tuple[str | None, bytes]:
    """Demande un fichier et lit la réponse telle qu'elle arrive, sans la décompresser.

    Args:
        client: Navigateur simulé.
        chemin: Adresse demandée.
        accepte: Valeur de l'en-tête « Accept-Encoding ».

    Returns:
        La compression annoncée, puis le contenu reçu.
    """
    with client.stream("GET", chemin, headers={"accept-encoding": accepte}) as reponse:
        assert reponse.status_code == 200
        assert reponse.headers["vary"] == "Accept-Encoding"
        return reponse.headers.get("content-encoding"), b"".join(reponse.iter_raw())


@pytest.mark.parametrize(
    ("accepte", "attendu"),
    [
        ("gzip, deflate, br, zstd", "br"),
        ("gzip, deflate", "gzip"),
        ("BR", "br"),
        ("br;q=0, gzip", "gzip"),
        ("br; q=0.0, gzip;q=0.5", "gzip"),
        ("br;q=abc, gzip", "gzip"),
        ("identity", None),
        ("", None),
    ],
)
def test_choisit_ce_que_le_navigateur_accepte(
    client: TestClient, front: Path, accepte: str, attendu: str | None
) -> None:
    compression, contenu = lire(client, "/exemple/", accepte)

    suffixe = {"br": ".br", "gzip": ".gz", None: ""}[attendu]
    assert compression == attendu
    assert contenu == (front / "exemple" / f"index.html{suffixe}").read_bytes()


@pytest.mark.parametrize("chemin", ["/", "/index.html", "/exemple/", SCRIPT])
def test_ne_change_que_la_taille(client: TestClient, chemin: str) -> None:
    original = client.get(chemin, headers={"accept-encoding": "identity"})
    compresse = client.get(chemin, headers={"accept-encoding": "gzip"})

    assert compresse.headers["content-encoding"] == "gzip"
    assert compresse.content == original.content
    for nom in ("content-type", "cache-control", "content-security-policy"):
        assert compresse.headers[nom] == original.headers[nom]


def test_un_fichier_inchange_n_est_pas_renvoye(client: TestClient) -> None:
    entetes = {"accept-encoding": "gzip"}
    marque = client.get("/", headers=entetes).headers["etag"]

    reponse = client.get("/", headers={**entetes, "if-none-match": marque})

    assert reponse.status_code == 304
    # Un cache qui garde les deux versions doit savoir laquelle est encore bonne.
    assert reponse.headers["vary"] == "Accept-Encoding"
    assert client.get("/", headers={"accept-encoding": "br"}).headers["etag"] != marque


def test_sans_version_compressee_l_original_part(client: TestClient, front: Path) -> None:
    (front / "seul.txt").write_text("seul", encoding="utf-8")

    reponse = client.get("/seul.txt", headers={"accept-encoding": "gzip, br"})

    assert reponse.text == "seul"
    assert "content-encoding" not in reponse.headers


def test_la_page_404_reste_lisible(client: TestClient) -> None:
    reponse = client.get("/inconnue", headers={"accept": "text/html", "accept-encoding": "gzip"})

    assert reponse.status_code == 404
    assert "Page introuvable" in reponse.text


def test_l_api_n_est_jamais_compressee(client: TestClient) -> None:
    reponse = client.get("/api/etat", headers={"accept-encoding": "gzip, br"})

    assert reponse.status_code == 200
    assert "content-encoding" not in reponse.headers
