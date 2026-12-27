"""Un fichier se range dans un stockage S3, se relit et s'efface, sans base."""

import asyncio
import logging
import socket
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient

from app.fichiers.rangement import RangementIndisponibleError, RangementRefuseError
from app.fichiers.stockage import Stockage, annoncer, decouper, signer
from app.reglages import AccesAuStockage
from tests.stockage import FauxStockage, faux_stockage

BACKEND = Path(__file__).resolve().parents[1]
CLIENT, ID = uuid4(), uuid4()
CONTENU = bytes(range(256)) * 4000
"""Un peu plus d'un million d'octets : il se lit en plusieurs morceaux."""

AMAZON = AccesAuStockage(
    "https://examplebucket.s3.amazonaws.com/seau",
    "AKIAIOSFODNN7EXAMPLE",  # kora: pas-un-secret
    "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
)
"""Le compte imaginaire de la documentation d'Amazon."""


@pytest.fixture
def service() -> Iterator[FauxStockage]:
    """Lance un faux stockage.

    Yields:
        Le service.
    """
    with faux_stockage() as service:
        yield service


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """Écrit un fichier reçu.

    Args:
        tmp_path: Dossier du test.

    Returns:
        Son emplacement.
    """
    fichier = tmp_path / "recu"
    fichier.write_bytes(CONTENU)
    return fichier


def ouvrir(service: FauxStockage, plage: str | None = None, id: UUID = ID) -> Mapping[str, object]:
    """Lit un fichier comme un navigateur.

    Args:
        service: Le stockage.
        plage: Partie demandée, ou None pour tout.
        id: Identifiant du fichier.

    Returns:
        Le code, le contenu et les en-têtes.
    """
    stockage = Stockage(service.acces)

    async def rendre(_: Request) -> Response:
        """Rend le fichier.

        Args:
            _: La demande, inutile ici.

        Returns:
            La réponse, ou 404.
        """
        reponse = await stockage.rendre(CLIENT, id, {"content-type": "application/pdf"}, plage)
        return reponse or Response(status_code=404)

    with TestClient(Starlette(routes=[Route("/", rendre)])) as visite:
        reponse = visite.get("/")
    return {"code": reponse.status_code, "contenu": reponse.content, **reponse.headers}


def test_signe_comme_la_documentation_d_amazon() -> None:
    # https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html
    instant = datetime(2013, 5, 24, tzinfo=UTC)
    hote = {"host": "examplebucket.s3.amazonaws.com"}
    lire = signer(
        AMAZON, "GET", "/test.txt", {**hote, "range": "bytes=0-9"}, sha256().hexdigest(), instant
    )
    assert lire["authorization"].endswith(
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    ecrire = signer(
        AMAZON,
        "PUT",
        "/test%24file.text",
        {
            **hote,
            "date": "Fri, 24 May 2013 00:00:00 GMT",
            "x-amz-storage-class": "REDUCED_REDUNDANCY",
        },
        sha256(b"Welcome to Amazon S3.").hexdigest(),
        instant,
    )
    assert ecrire["authorization"].endswith(
        "Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
    )


@pytest.mark.parametrize(
    ("adresse", "attendu"),
    [
        (
            "https://Fichiers.exemple.ci/kora",
            (True, "fichiers.exemple.ci", 443, "fichiers.exemple.ci"),
        ),
        # Un port habituel ne se signe pas : le stockage ne le voit pas dans la demande.
        (
            "https://fichiers.exemple.ci:443/kora",
            (True, "fichiers.exemple.ci", 443, "fichiers.exemple.ci"),
        ),
        ("http://127.0.0.1:80/kora", (False, "127.0.0.1", 80, "127.0.0.1")),
        ("http://127.0.0.1:443/kora", (False, "127.0.0.1", 443, "127.0.0.1:443")),
        ("http://[::1]/kora", (False, "::1", 80, "[::1]")),
        ("http://[::1]:3900/kora", (False, "::1", 3900, "[::1]:3900")),
    ],
)
def test_decoupe_l_adresse(adresse: str, attendu: tuple[bool, str, int, str]) -> None:
    assert decouper(adresse) == attendu


@pytest.mark.anyio
async def test_ranger_relire_effacer(service: FauxStockage, source: Path) -> None:
    stockage = Stockage(service.acces)
    await stockage.ranger(CLIENT, ID, source)
    assert not list(source.parent.iterdir())
    # La même adresse que sur le disque : copier de l'un à l'autre ne renomme rien.
    assert service.gardes == {f"/kora/{CLIENT}/{ID.hex[-2:]}/{ID}": CONTENU}
    await stockage.effacer(CLIENT, ID)
    await stockage.effacer(CLIENT, ID)
    assert not service.gardes


def garder(service: FauxStockage) -> None:
    """Met le fichier dans le stockage.

    Args:
        service: Le stockage.
    """
    service.gardes[f"/kora/{CLIENT}/{ID.hex[-2:]}/{ID}"] = CONTENU


def test_un_fichier_se_lit_entier_ou_en_partie(service: FauxStockage) -> None:
    garder(service)
    tout = ouvrir(service)
    assert (tout["code"], tout["contenu"]) == (200, CONTENU)
    # Le genre vient de l'application, jamais du stockage.
    assert (tout["content-type"], tout["accept-ranges"]) == ("application/pdf", "bytes")
    assert tout["content-length"] == str(len(CONTENU))

    partie = ouvrir(service, "bytes=1000-1999")
    assert (partie["code"], partie["contenu"]) == (206, CONTENU[1000:2000])
    assert partie["content-range"] == f"bytes 1000-1999/{len(CONTENU)}"
    assert ouvrir(service, "bytes=-10")["contenu"] == CONTENU[-10:]
    assert ouvrir(service, "bytes=2000000-")["code"] == 416
    # Plusieurs parties, ou une demande mal écrite : tout le fichier, comme le permet HTTP.
    for plage in ("bytes=0-1,5-6", "bytes=-", "lignes=1-2", "bytes=0-9\r\nx: y"):
        assert ouvrir(service, plage)["code"] == 200


def test_un_fichier_absent_se_dit(service: FauxStockage) -> None:
    assert ouvrir(service, id=uuid4())["code"] == 404


# Sans nom : un intermédiaire, et non le stockage, dit « 404 ». Le fichier est peut-être là.
@pytest.mark.parametrize("nom", ["NoSuchBucket", "InvalidAccessKeyId", ""])
@pytest.mark.anyio
async def test_un_refus_donne_sa_raison(service: FauxStockage, source: Path, nom: str) -> None:
    service.panne = (404 if nom in {"NoSuchBucket", ""} else 403, nom)
    stockage = Stockage(service.acces)
    for travail in (
        stockage.ranger(CLIENT, ID, source),
        stockage.rendre(CLIENT, ID, {}),
        stockage.effacer(CLIENT, ID),
    ):
        with pytest.raises(RangementRefuseError, match=nom or "404") as refus:
            await travail
        assert not refus.value.incertain
    # Pas rangé : l'envoi décide lui-même de l'oublier.
    assert list(source.parent.iterdir()) == [source]


@pytest.mark.anyio
async def test_un_stockage_arrete_ou_coupe(service: FauxStockage, source: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as porte:
        libre = porte.getsockname()[1]
    arrete = Stockage(replace(service.acces, adresse=f"http://127.0.0.1:{libre}/kora"))
    with pytest.raises(RangementIndisponibleError, match="ne répond pas") as refus:
        await arrete.ranger(CLIENT, ID, source)
    assert not refus.value.incertain

    service.muet = True
    with pytest.raises(RangementIndisponibleError, match="a coupé") as coupure:
        await Stockage(service.acces).ranger(CLIENT, ID, source)
    # Tout est parti : il l'a peut-être gardé.
    assert coupure.value.incertain


@pytest.mark.anyio
async def test_une_erreur_du_stockage_laisse_un_doute(service: FauxStockage, source: Path) -> None:
    # Un intermédiaire peut répondre 504 pendant que le stockage finit d'écrire.
    service.panne = (504, "")
    with pytest.raises(RangementRefuseError, match="504") as doute:
        await Stockage(service.acces).ranger(CLIENT, ID, source)
    assert doute.value.incertain


@pytest.mark.anyio
async def test_un_gros_envoi_refuse_avant_la_fin(service: FauxStockage, source: Path) -> None:
    await asyncio.to_thread(source.write_bytes, CONTENU * 30)
    service.presse = True
    with pytest.raises(RangementIndisponibleError) as refus:
        await Stockage(service.acces).ranger(CLIENT, ID, source)
    # Il n'a pas tout reçu : il n'a rien pu garder.
    assert not refus.value.incertain


@pytest.mark.parametrize("cle", ["cle\n", "clé"])
@pytest.mark.anyio
async def test_une_demande_impossible_se_dit(service: FauxStockage, source: Path, cle: str) -> None:
    with pytest.raises(RangementIndisponibleError) as refus:
        await Stockage(replace(service.acces, cle=cle)).ranger(CLIENT, ID, source)
    assert not refus.value.incertain


def test_une_taille_absente_est_refusee(service: FauxStockage) -> None:
    garder(service)
    service.discret = True
    with pytest.raises(RangementIndisponibleError, match="taille"):
        ouvrir(service)


@pytest.mark.parametrize("code", [206, 302, 416])
@pytest.mark.anyio
async def test_un_envoi_qui_n_est_pas_un_succes(
    service: FauxStockage, source: Path, code: int
) -> None:
    service.panne = (code, "")
    with pytest.raises(RangementRefuseError, match=str(code)):
        await Stockage(service.acces).ranger(CLIENT, ID, source)
    assert list(source.parent.iterdir()) == [source]


def test_une_partie_sans_ses_bornes_est_refusee(service: FauxStockage) -> None:
    service.panne = (206, "")
    with pytest.raises(RangementIndisponibleError, match="partie"):
        ouvrir(service, "bytes=0-9")


@pytest.mark.anyio
async def test_un_fichier_se_copie_sur_le_serveur(service: FauxStockage, tmp_path: Path) -> None:
    garder(service)
    stockage = Stockage(service.acces)
    copie = tmp_path / "copie"
    assert await stockage.copier(CLIENT, ID, copie)
    assert await asyncio.to_thread(copie.read_bytes) == CONTENU

    absente = tmp_path / "absente"
    assert not await stockage.copier(CLIENT, uuid4(), absente)
    assert not absente.exists()


@pytest.mark.parametrize(
    ("defaut", "dit"), [("coupe", "au milieu"), ("discret", "taille"), ("muet", "a coupé")]
)
@pytest.mark.anyio
async def test_une_copie_incomplete_ne_passe_pas_pour_entiere(
    service: FauxStockage, tmp_path: Path, defaut: str, dit: str
) -> None:
    garder(service)
    setattr(service, defaut, True)
    with pytest.raises(RangementIndisponibleError, match=dit):
        await Stockage(service.acces).copier(CLIENT, ID, tmp_path / "copie")


def test_l_arret_n_attend_pas_le_stockage() -> None:
    # Il accepte la connexion, et ne répond jamais : comme SeaweedFS qui démarre.
    with socket.create_server(("127.0.0.1", 0)) as porte:
        code = f"""
import asyncio
from app.fichiers.stockage import Stockage, annoncer
from app.reglages import AccesAuStockage

async def vivre():
    acces = AccesAuStockage("http://127.0.0.1:{porte.getsockname()[1]}/kora", "cle", "secret")
    essai = asyncio.create_task(annoncer(Stockage(acces)))
    await asyncio.sleep(0.3)
    essai.cancel()

asyncio.run(vivre())
"""
        subprocess.run(  # noqa: S603
            [sys.executable, "-c", code], cwd=BACKEND, timeout=15, check=True
        )


def test_un_fichier_coupe_en_route_ne_passe_pas_pour_entier(service: FauxStockage) -> None:
    garder(service)
    service.coupe = True
    with pytest.raises(RangementIndisponibleError, match="au milieu"):
        ouvrir(service)


@pytest.mark.anyio
async def test_l_essai_du_demarrage(
    service: FauxStockage, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "app")
    await annoncer(Stockage(service.acces))
    # Toujours le même nom : un essai interrompu ne laisse pas un fichier de plus à chaque fois.
    assert service.demandes == ["PUT /kora/essai/kora", "DELETE /kora/essai/kora"]
    assert "✓ Stockage des fichiers prêt" in caplog.text
    service.panne = (403, "SignatureDoesNotMatch")
    await annoncer(Stockage(service.acces))
    assert "✗ Stockage des fichiers" in caplog.text
    assert "SignatureDoesNotMatch" in caplog.text
    assert "secret-d-essai" not in caplog.text
