"""Notes de la console de diagnostic : ce qui y entre, et surtout ce qui n'y entre jamais."""

import io
import json
import logging
import os
import re
import threading
from collections.abc import Buffer
from datetime import timedelta
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import quote

import pytest
from fastapi import FastAPI, Header, Request
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.types import Receive, Scope, Send

from app import carnet as module
from app.base.client import SessionDuClient
from app.base.connexion import BaseIndisponibleError
from app.carnet import Carnet
from app.comptes.acces import publique
from app.diagnostic import Endroit, raconter
from app.principal import assembler
from app.reglages import RACINE, Reglages
from tests.donnees import SECRET, Horloge, socle
from tests.scene import Scene

NOM, MOT_DE_PASSE, JETON = "Awa Koné", "Soleil-2026", "jeton-4f9a7c"
"""Ce qui ne doit entrer dans aucune note."""

ICI = {"origin": "http://testserver"}
"""En-tête d'une demande qui vient de l'application elle-même."""

SECRETS = (NOM, "Awa", "Kon", MOT_DE_PASSE, "Soleil", JETON, "4f9a7c")
"""Les mêmes, et leurs morceaux : une note coupée en garderait un."""


class RefusDeLaBaseError(Exception):
    """Refus qui cite une valeur dans son message et dans son détail, comme ceux de PostgreSQL.

    Attributes:
        detail: La ligne « Key (email)=(…) already exists ».
    """

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(f"valeur en double : {NOM}")
        self.detail = f"Key (email)=({NOM}) already exists."


def lire(dossier: Path) -> list[dict[str, Any]]:
    """Lit toutes les notes, comme le fera le wrapper : une ligne illisible est passée.

    Args:
        dossier: Dossier du carnet.

    Returns:
        Les notes, dans l'ordre des fichiers.
    """
    notes: list[dict[str, Any]] = []
    for fichier in sorted(dossier.glob("notes-*.jsonl")):
        for ligne in fichier.read_text(encoding="utf-8").split("\n"):
            try:
                notes.append(json.loads(ligne))
            except ValueError:
                continue
    return notes


def de_sorte(dossier: Path, sorte: str) -> list[dict[str, Any]]:
    """Lit les notes d'une sorte.

    Args:
        dossier: Dossier du carnet.
        sorte: Comme « demande ».

    Returns:
        Les notes.
    """
    return [note for note in lire(dossier) if note["sorte"] == sorte]


def tout(dossier: Path) -> str:
    """Rend tout ce qui est écrit sous un dossier, noms de fichiers compris.

    Args:
        dossier: Le dossier.

    Returns:
        Le texte, tel quel puis avec les lettres accentuées, que le JSON écrit en codes.
    """
    brut = "\n".join(
        f"{f}\n{f.read_bytes().decode('utf-8', 'replace')}"
        for f in dossier.rglob("*")
        if f.is_file()
    )
    return brut + "\n" + json.dumps(lire(dossier), ensure_ascii=False)


def ouvrir(front: Path, donnees: Path, version: str = "1.4.0") -> tuple[FastAPI, TestClient]:
    """Ouvre une application qui tient un carnet, sans base.

    Args:
        front: Front compilé.
        donnees: Dossier de l'application.
        version: Version de l'application.

    Returns:
        Son API, à compléter, et un navigateur simulé.
    """
    reglages = Reglages(
        hote="127.0.0.1", port=1, secret=SECRET, front=front, donnees=donnees, version=version
    )
    api = socle(reglages)

    @api.get("/api/ordonnances/{patient}/papier", dependencies=[publique()])
    def imprimer(patient: str) -> str:  # pyright: ignore[reportUnusedFunction]
        """Cherche un patient qui n'existe pas.

        Args:
            patient: Son nom.

        Returns:
            Rien : la recherche échoue.
        """
        return {"Koffi": "ok"}[patient]

    return api, TestClient(assembler(api, reglages), raise_server_exceptions=False)


# --- Les secrets, d'abord ---------------------------------------------------------------------


def test_aucun_secret_n_entre_dans_le_carnet(front: Path, tmp_path: Path) -> None:
    api, visite = ouvrir(front, tmp_path / "donnees")

    @api.post("/api/dossiers/{patient}", dependencies=[publique()])
    async def ranger(  # pyright: ignore[reportUnusedFunction]
        patient: str, demande: Request, authorization: str = Header()
    ) -> None:
        """Échoue en citant tout ce qu'elle a reçu, dans l'erreur et dans sa cause.

        Args:
            patient: Nom dans l'adresse.
            demande: La demande, pour sa recherche et ses cookies.
            authorization: Un jeton.

        Raises:
            LookupError: Toujours, à la place de RefusDeLaBaseError.
            RefusDeLaBaseError: Jamais jusqu'au bout : c'est la cause.
        """
        corps = await demande.body()
        recu = f"{patient} {demande.url} {demande.cookies} {authorization}"
        try:
            raise RefusDeLaBaseError
        except RefusDeLaBaseError as refus:
            raise LookupError(f"{recu} {corps!r}") from refus

    async def brut(scope: Scope, receive: Receive, send: Send) -> None:
        """Échoue, quelle que soit la méthode.

        Args:
            scope: La demande.
            receive: Peu importe.
            send: Peu importe.

        Raises:
            LookupError: Toujours.
        """
        raise LookupError(f"{scope['method']} {scope['path']}")

    api.mount("/api/brut", brut)

    reponse = visite.post(
        f"/api/dossiers/{quote(NOM)}?q={quote(NOM)}&mot={MOT_DE_PASSE}",
        headers={"authorization": f"Bearer {JETON}", **ICI, "cookie": f"session={JETON}"},
        files={"fichier": (f"{NOM}.pdf", f"{NOM} {MOT_DE_PASSE}".encode())},
    )
    # Une méthode est aussi un texte que le visiteur choisit.
    visite.request(JETON, f"/api/brut/{quote(NOM)}", headers=ICI)
    visite.get(f"/api/ordonnances/{quote(NOM)}/papier")
    api.state.carnet.vider()

    assert reponse.status_code == 500
    ecrit = tout(tmp_path / "donnees" / module.DOSSIER)
    notees = de_sorte(tmp_path / "donnees" / module.DOSSIER, "demande")
    assert [(note["http.request.method"], note["exception.type"]) for note in notees] == [
        ("POST", "LookupError"),
        ("_OTHER", "LookupError"),
        ("GET", "KeyError"),
    ], "tout n'est pas noté : ce test ne prouverait rien"
    assert "RefusDeLaBaseError" in ecrit
    for secret in SECRETS:
        assert secret not in ecrit


def test_un_refus_de_postgresql_ne_laisse_pas_sa_valeur(scene: Scene, tmp_path: Path) -> None:
    def ajouter(api: FastAPI) -> None:
        """Ajoute une route dont la base refuse une valeur, en la citant.

        Args:
            api: L'API.
        """

        async def ranger(session: SessionDuClient) -> None:
            """Fait lever « Key (email)=(Awa Koné) already exists ».

            Args:
                session: Session de la base.
            """
            refus = f"message = 'double : {NOM}', detail = 'Key (email)=({NOM}) already exists.'"
            await session.execute(
                text(f"do $$ begin raise exception unique_violation using {refus}; end $$")
            )

        api.add_api_route("/api/essai/double", ranger, dependencies=[publique()])

    with scene.ouvrir(ajouter=ajouter, donnees=tmp_path) as visite:
        reponse = visite.get("/api/essai/double")
        scene.api.state.carnet.vider()

    assert reponse.status_code == 500
    [note] = de_sorte(tmp_path / module.DOSSIER, "demande")
    assert "UniqueViolation" in json.dumps(note)
    assert note["client"] == "acme"
    for secret in SECRETS:
        assert secret not in tout(tmp_path / module.DOSSIER)


# --- La note d'une demande ratée --------------------------------------------------------------


def test_note_une_erreur_avec_la_reference_donnee(front: Path, tmp_path: Path) -> None:
    api, visite = ouvrir(front, tmp_path)

    reponse = visite.get("/api/ordonnances/7/papier")
    api.state.carnet.vider()

    [note] = de_sorte(tmp_path / module.DOSSIER, "demande")
    assert note["reference"] == reponse.json()["reference"]
    assert note["service.version"] == "1.4.0"
    assert note["http.request.method"] == "GET"
    assert note["http.route"] == "/api/ordonnances/{patient}/papier"
    assert note["http.response.status_code"] == 500
    assert note["duree_ms"] >= 0
    assert note["exception.type"] == "KeyError"
    assert note["code.function.name"] == "imprimer"
    assert note["code.file.path"] == "backend/tests/test_carnet.py"
    assert note["code.line.number"] > 0


def test_la_page_porte_le_nom_que_les_gens_connaissent(front: Path, tmp_path: Path) -> None:
    api, visite = ouvrir(front, tmp_path)
    api.state.titres["ordonnances"] = "Ordonnances"

    visite.get("/api/ordonnances/7/papier")
    api.state.carnet.vider()

    [note] = de_sorte(tmp_path / module.DOSSIER, "demande")
    assert note["page"] == "Ordonnances"


def test_ce_qui_n_est_pas_un_defaut_du_code_n_est_pas_note(front: Path, tmp_path: Path) -> None:
    api, visite = ouvrir(front, tmp_path)

    @api.get("/api/sans-base", dependencies=[publique()])
    def sans_base() -> None:  # pyright: ignore[reportUnusedFunction]
        """Trouve la base arrêtée.

        Raises:
            BaseIndisponibleError: Toujours.
        """
        raise BaseIndisponibleError

    @api.post("/api/age", dependencies=[publique()])
    def dire_l_age(age: int) -> int:  # pyright: ignore[reportUnusedFunction]
        """Rend l'âge reçu.

        Args:
            age: Un nombre.

        Returns:
            Le même.
        """
        return age

    codes = [
        visite.get("/api/sans-base").status_code,
        visite.get("/api/inconnue").status_code,
        visite.post("/api/age?age=douze", headers=ICI).status_code,
        visite.get("/api/ordonnances/Koffi/papier").status_code,
    ]
    api.state.carnet.vider()

    assert codes == [503, 404, 422, 200]
    assert de_sorte(tmp_path / module.DOSSIER, "demande") == []


def test_un_carnet_casse_ne_change_pas_la_reponse(
    front: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def echouer(*_: object) -> dict[str, object]:
        """Échoue toujours.

        Args:
            *_: Peu importe.

        Raises:
            RuntimeError: Toujours.
        """
        raise RuntimeError("le carnet a un défaut")

    monkeypatch.setattr("app.erreurs.raconter", echouer)
    _, visite = ouvrir(front, tmp_path)

    reponse = visite.get("/api/ordonnances/7/papier")

    assert reponse.status_code == 500
    assert re.fullmatch(r"[2-9A-Z]{8}", reponse.json()["reference"])


# --- Où l'erreur s'est produite ---------------------------------------------------------------


def lever(chemin: Path | str, code: str) -> Exception:
    """Exécute du code comme s'il venait d'un fichier, et rend l'erreur qu'il lève.

    Args:
        chemin: Le fichier. Hors du vrai projet : la mesure de la couverture chercherait un fichier
            de ``app`` qui n'existe pas, et afficherait un avertissement à chaque « kora test ».
        code: Le code, dont la fonction « agir » est appelée.

    Returns:
        L'erreur.
    """
    espace: dict[str, Any] = {}
    exec(compile(code, str(chemin), "exec"), espace)  # noqa: S102
    with pytest.raises(Exception) as attrapee:  # noqa: PT011
        espace["agir"]()
    return attrapee.value


def test_montre_la_ligne_du_module_plutot_que_celle_du_socle(tmp_path: Path) -> None:
    socle_ = tmp_path / "backend/app/base/connexion.py"
    module_ = tmp_path / "backend/app/modules/ordonnances/impression.py"
    interne = compile("def agir():\n    {}['x']\n", str(socle_), "exec")
    espace: dict[str, Any] = {}
    exec(interne, espace)  # noqa: S102
    code = "def imprimer(suite):\n    suite()\n"
    dedans: dict[str, Any] = {}
    exec(compile(code, str(module_), "exec"), dedans)  # noqa: S102

    with pytest.raises(KeyError) as attrapee:
        dedans["imprimer"](espace["agir"])
    dit = raconter(attrapee.value, tmp_path)

    assert dit["code.file.path"] == "backend/app/modules/ordonnances/impression.py"
    assert (dit["code.line.number"], dit["code.function.name"]) == (2, "imprimer")
    # Le chemin complet reste lisible, dans l'ordre.
    assert [ligne["code.function.name"] for ligne in dit["lignes"][-2:]] == ["imprimer", "agir"]


@pytest.mark.parametrize(
    "ecrit",
    [
        "backend/app/modules/billets/metier.py",
        # Un paquet construit sous Windows.
        r"backend\app\modules\billets\metier.py",
    ],
)
def test_un_paquet_installe_donne_les_memes_lignes(ecrit: str) -> None:
    # Le code y est compilé d'avance, avec des chemins qui partent du projet.
    dit = raconter(lever(ecrit, "def agir():\n    1 / 0\n"), Path("/opt/kora/cinema/application"))
    attendu = ("backend/app/modules/billets/metier.py", 2)
    assert (dit["code.file.path"], dit["code.line.number"]) == attendu
    assert dit["lignes"][-1]["code.file.path"] == attendu[0]


@pytest.mark.parametrize(
    ("bibliotheque", "attendu"),
    [
        (
            "python/lib/python3.14/site-packages/sqlalchemy/engine/base.py",
            "sqlalchemy/engine/base.py",
        ),
        (r"python\Lib\site-packages\sqlalchemy\engine\base.py", "sqlalchemy/engine/base.py"),
        # Une bibliothèque écrite en C donne son chemin sans début, même sous « kora dev ».
        ("asyncpg/protocol/protocol.pyx", "protocol.pyx"),
        # Une bibliothèque de Python lui-même.
        ("python/lib/python3.14/json/decoder.py", "decoder.py"),
        ("/opt/kora/cinema/application/python/lib/python3.14/json/decoder.py", "decoder.py"),
    ],
)
def test_un_paquet_installe_n_accuse_pas_une_bibliotheque(bibliotheque: str, attendu: str) -> None:
    # Python et ses bibliothèques y sont livrés à côté du code, dans le même dossier. Un billet en
    # double, refusé par la base, doit mener au module, et non à SQLAlchemy.
    fournie: dict[str, Any] = {}
    exec(compile("def agir():\n    1 / 0\n", bibliotheque, "exec"), fournie)  # noqa: S102
    socle_: dict[str, Any] = {}
    code = "def poser(suite):\n    suite()\n"
    exec(compile(code, "backend/app/journal.py", "exec"), socle_)  # noqa: S102

    with pytest.raises(ZeroDivisionError) as attrapee:
        socle_["poser"](fournie["agir"])
    dit = raconter(attrapee.value, Path("/opt/kora/cinema/application"))

    assert (dit["code.file.path"], dit["code.line.number"]) == ("backend/app/journal.py", 2)
    assert dit["lignes"][-1]["code.file.path"] == attendu


def test_un_paquet_installe_connait_la_route_demandee() -> None:
    dit = raconter(
        lever("/opt/python/lib/python3.14/site-packages/x.py", "def agir():\n    1 / 0\n"),
        Path("/opt/kora/cinema/application"),
        Endroit("backend/app/modules/billets/routes.py", 12, "ajouter"),
    )
    assert dit["code.file.path"] == "backend/app/modules/billets/routes.py"


def test_un_code_sans_fichier_n_accuse_pas_le_projet() -> None:
    dit = raconter(lever("<string>", "def agir():\n    1 / 0\n"), RACINE)
    assert dit["code.file.path"] != "<string>"


def test_ne_montre_jamais_ou_le_serveur_range_ses_programmes(tmp_path: Path) -> None:
    dit = raconter(lever(tmp_path / "Awa" / "secret.py", "def agir():\n    1 / 0\n"), RACINE)
    assert str(tmp_path) not in json.dumps(dit)

    ailleurs = tmp_path / "lib" / "site-packages" / "fournisseur" / "envoi.py"
    dit = raconter(lever(ailleurs, "def agir():\n    1 / 0\n"), RACINE)
    assert dit["lignes"][-1]["code.file.path"] == "fournisseur/envoi.py"


def test_une_erreur_sans_fin_garde_vingt_lignes(tmp_path: Path) -> None:
    chemin = tmp_path / "backend/app/modules/boucle.py"
    dit = raconter(lever(chemin, "def agir():\n    agir()\n"), tmp_path)
    assert dit["exception.type"] == "RecursionError"
    assert len(dit["lignes"]) == 20


def test_la_premiere_cause_est_gardee_sans_son_message(tmp_path: Path) -> None:
    code = (
        "def agir():\n"
        "    try:\n"
        "        {}['Awa']\n"
        "    except KeyError as e:\n"
        "        raise ValueError('Awa') from e\n"
    )
    dit = raconter(lever(tmp_path / "backend/app/modules/tarifs.py", code), tmp_path)
    assert dit["exception.type"] == "ValueError"
    assert dit["cause"]["exception.type"] == "KeyError"
    assert dit["cause"]["code.line.number"] == 3
    assert "Awa" not in json.dumps(dit)


# --- Le carnet lui-même -----------------------------------------------------------------------


def test_sans_dossier_rien_ne_se_passe() -> None:
    carnet = Carnet(None)
    carnet.demarrer()
    carnet.noter({"sorte": "demande"})
    carnet.vider()
    carnet.arreter()


def test_la_version_se_note_chaque_jour_meme_sans_erreur(tmp_path: Path, horloge: Horloge) -> None:
    carnet = Carnet(tmp_path, "1.3.0")
    carnet.demarrer()
    carnet.vider()
    horloge.avancer(timedelta(days=1))
    carnet.veiller()
    carnet.veiller()
    carnet.arreter()
    assert [(n["heure"][:10], n["service.version"]) for n in de_sorte(tmp_path, "version")] == [
        ("2026-01-05", "1.3.0"),
        ("2026-01-06", "1.3.0"),
    ]


def test_une_ligne_coupee_ne_gache_pas_la_suivante(tmp_path: Path, horloge: Horloge) -> None:
    jour = tmp_path / f"notes-{horloge.heure:%Y-%m-%d}.jsonl"
    jour.write_text('{"sorte": "demande", "http.rou', encoding="utf-8")
    carnet = Carnet(tmp_path)
    carnet.noter({"sorte": "demande", "reference": "K7F3M2QX"})
    carnet.vider()
    assert [note["reference"] for note in de_sorte(tmp_path, "demande")] == ["K7F3M2QX"]


def test_un_disque_qui_refuse_se_dit_une_fois_puis_tout_reprend(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    dossier = tmp_path / "diagnostic"
    # Un fichier à la place du dossier : l'écriture échoue sous tous les systèmes, même en root.
    dossier.write_text("", encoding="utf-8")
    carnet = Carnet(dossier)
    with caplog.at_level(logging.WARNING, "app"):
        for _ in range(3):
            carnet.noter({"sorte": "demande"})
        carnet.vider()
        assert len(caplog.records) == 1
        dossier.unlink()
        carnet.noter({"sorte": "demande", "reference": "K7F3M2QX"})
        carnet.arreter()
    assert len(caplog.records) == 1
    assert len(de_sorte(dossier, "demande")) == 1
    assert sum(note["nombre"] for note in de_sorte(dossier, "perdues")) == 3


def test_un_disque_presque_plein_ne_laisse_pas_croire_la_note_gardee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Presque(io.FileIO):
        """Fichier d'un disque qui n'a plus que vingt octets."""

        def write(self, donnees: Buffer) -> int:
            """N'écrit que le début.

            Args:
                donnees: Ce qu'il faudrait écrire.

            Returns:
                Les octets écrits.
            """
            return super().write(memoryview(donnees)[:20])

    carnet = Carnet(tmp_path)
    with monkeypatch.context() as plein, caplog.at_level(logging.WARNING, "app"):
        plein.setattr(module, "_ouvrir", lambda chemin: Presque(chemin, "ab"))  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
        carnet.noter({"sorte": "demande"})
        carnet.vider()
    carnet.arreter()
    assert "ne s'écrivent pas" in caplog.text
    assert [note["nombre"] for note in de_sorte(tmp_path, "perdues")] == [1]


def test_une_note_mal_faite_n_arrete_pas_les_suivantes(tmp_path: Path) -> None:
    carnet = Carnet(tmp_path)
    carnet.noter({"sorte": "demande", "duree_ms": object()})
    carnet.noter({"sorte": "demande", "reference": "K7F3M2QX"})
    carnet.arreter()
    assert [note["reference"] for note in de_sorte(tmp_path, "demande")] == ["K7F3M2QX"]
    assert [note["nombre"] for note in de_sorte(tmp_path, "perdues")] == [1]


def test_au_dela_de_la_place_les_notes_sont_comptees(tmp_path: Path) -> None:
    carnet = Carnet(tmp_path, par_jour=2_000)
    for _ in range(50):
        carnet.noter({"sorte": "demande", "http.route": "/api/ordonnances/{id}"})
    carnet.arreter()
    gardees = len(de_sorte(tmp_path, "demande"))
    assert 5 < gardees < 50
    assert gardees + sum(note["nombre"] for note in de_sorte(tmp_path, "perdues")) == 50


def retenir(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Bloque le disque, comme un partage réseau qui ne répond plus.

    Args:
        monkeypatch: Outil de pytest.

    Returns:
        Ce qui le libère.
    """
    libre, vrai = threading.Event(), module._ouvrir  # pyright: ignore[reportPrivateUsage]

    def attendre(chemin: Path) -> BinaryIO:
        """Ouvre le fichier une fois le disque libre.

        Args:
            chemin: Le fichier.

        Returns:
            Le fichier ouvert.
        """
        libre.wait(30)
        return vrai(chemin)

    monkeypatch.setattr(module, "_ouvrir", attendre)
    return libre


def test_chaque_jour_a_sa_place_et_son_compte(
    tmp_path: Path, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    carnet = Carnet(tmp_path, par_jour=1_000)
    retenue = retenir(monkeypatch)
    # Quarante notes d'hier attendent encore quand le jour change.
    for _ in range(40):
        carnet.noter({"sorte": "demande", "reference": "HIER"})
    horloge.avancer(timedelta(days=1))
    carnet.noter({"sorte": "demande", "reference": "AUJOURDHUI"})
    retenue.set()
    carnet.arreter()

    par_jour: dict[str, list[dict[str, Any]]] = {}
    for fichier in tmp_path.glob("notes-*.jsonl"):
        seul = tmp_path / fichier.stem
        seul.mkdir()
        (seul / fichier.name).write_bytes(fichier.read_bytes())
        par_jour[fichier.stem.removeprefix("notes-")] = lire(seul)
    hier, aujourd_hui = par_jour["2026-01-05"], par_jour["2026-01-06"]
    assert {n.get("reference") for n in hier if n["sorte"] == "demande"} == {"HIER"}
    perdues = sum(n["nombre"] for n in hier if n["sorte"] == "perdues")
    assert perdues + sum(n["sorte"] == "demande" for n in hier) == 40
    assert [n["reference"] for n in aujourd_hui if n["sorte"] == "demande"] == ["AUJOURDHUI"]
    assert not [n for n in aujourd_hui if n["sorte"] == "perdues"]


def test_un_disque_lent_ne_retient_aucune_demande(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    carnet = Carnet(tmp_path)
    retenue = retenir(monkeypatch)
    # « noter » ne rendrait jamais la main s'il attendait l'écriture : rien ne la libère encore.
    for _ in range(module.EN_ATTENTE + 500):
        carnet.noter({"sorte": "demande"})
    retenue.set()
    carnet.arreter()
    gardees = len(de_sorte(tmp_path, "demande"))
    assert gardees >= module.EN_ATTENTE
    perdues = sum(note["nombre"] for note in de_sorte(tmp_path, "perdues"))
    assert gardees + perdues == module.EN_ATTENTE + 500


def test_garde_sept_jours_et_celui_qui_commence(tmp_path: Path, horloge: Horloge) -> None:
    (tmp_path / "autre.txt").write_text("à garder", encoding="utf-8")
    carnet = Carnet(tmp_path)
    for _ in range(12):
        carnet.noter({"sorte": "demande"})
        carnet.vider()
        horloge.avancer(timedelta(days=1))
    carnet.arreter()
    gardes = sorted(fichier.name for fichier in tmp_path.glob("notes-*"))
    # Le dernier jour est celui de l'arrêt, sans note à écrire.
    assert len(gardes) == module.JOURS + 1
    assert gardes[-1] == "notes-2026-01-16.jsonl"
    assert (tmp_path / "autre.txt").exists()


def test_une_horloge_en_avance_ne_fait_rien_perdre(tmp_path: Path, horloge: Horloge) -> None:
    carnet = Carnet(tmp_path)
    for _ in range(3):
        carnet.noter({"sorte": "demande"})
        carnet.vider()
        horloge.avancer(timedelta(days=1))
    horloge.avancer(timedelta(days=3650))
    carnet.noter({"sorte": "demande"})
    carnet.vider()
    horloge.avancer(timedelta(days=-3650))
    carnet.noter({"sorte": "demande"})
    carnet.arreter()
    assert len(de_sorte(tmp_path, "demande")) == 5


def test_l_arret_ecrit_ce_qui_attend(tmp_path: Path) -> None:
    carnet = Carnet(tmp_path)
    for _ in range(200):
        carnet.noter({"sorte": "demande"})
    carnet.arreter()
    assert len(de_sorte(tmp_path, "demande")) == 200


@pytest.mark.skipif(os.name == "nt", reason="Windows donne au fichier les droits de son dossier")
def test_personne_d_autre_ne_lit_le_carnet(tmp_path: Path) -> None:
    dossier = tmp_path / "diagnostic"
    carnet = Carnet(dossier)
    carnet.noter({"sorte": "demande"})
    carnet.arreter()
    assert dossier.stat().st_mode & 0o777 == 0o700
    [fichier] = dossier.iterdir()
    assert fichier.stat().st_mode & 0o777 == 0o600
