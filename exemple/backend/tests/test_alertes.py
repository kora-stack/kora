"""Bandeau des alertes du serveur : qui peut le suivre, et le jeton que le wrapper contrôle."""

import base64
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.alertes import VOIR
from app.base import connexion
from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from app.secours import tenue
from tests.donnees import Horloge, attendre, creer_role, relais_a_part
from tests.scene import Scene, connecter

ADRESSE = "/api/alertes/acces"
CLE = "une clé d'essai, longue comme une vraie".encode()
JETON = (
    "eyJjYW5hbCI6ICJhbGVydGVzIiwgImNsaWVudCI6ICJhY21lIiwgInBsdXNpZXVycyI6IH"
    "RydWUsICJmaW4iOiAxNzY3NjAwNjAwfQ"
    ".5N_FYIYTRE2rxdMH-DkctK3d_QB-BLMU7vyQKam5Toc"
)
"""Le 5 janvier 2026 à 8 h, chez « acme », pour dix minutes. Le wrapper le lit aussi dans ses
propres tests : changer sa forme ici casserait le bandeau sans que rien d'autre le dise."""


def acces(visite: TestClient) -> tuple[int, object]:
    """Demande à suivre les alertes.

    Args:
        visite: Le navigateur.

    Returns:
        Le code de la réponse, et ce qu'elle contient.
    """
    reponse = visite.get(ADRESSE)
    return reponse.status_code, reponse.json()


def test_un_administrateur_recoit_un_jeton_que_le_wrapper_lit(
    scene: Scene, horloge: Horloge
) -> None:
    del horloge
    scene.inscrire(role=ADMINISTRATEUR)
    with scene.ouvrir(developpement=True, direct=CLE) as visite:
        assert visite.get(ADRESSE).status_code == 401
        connecter(visite)
        assert acces(visite) == (200, {"jeton": JETON})


def test_il_faut_le_droit(scene: Scene) -> None:
    scene.inscrire("membre@exemple.ci", role=MEMBRE)
    technique = scene.faire(lambda base: creer_role(base, scene.acme, "Technique", VOIR))
    scene.inscrire("koffi@exemple.ci", role=technique)
    with scene.ouvrir(developpement=True, direct=CLE) as visite:
        connecter(visite, "membre@exemple.ci")
        assert visite.get(ADRESSE).status_code == 403
        connecter(visite, "koffi@exemple.ci")
        assert visite.get(ADRESSE).status_code == 200


def test_sans_wrapper_il_n_y_a_rien_a_suivre(scene: Scene) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite)
        assert acces(visite) == (200, {"jeton": None})


def test_avec_un_seul_client_le_jeton_le_dit(scene: Scene) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    with scene.ouvrir(
        developpement=True, direct=CLE, resolution="aucune", client_par_defaut="acme"
    ) as visite:
        connecter(visite)
        jeton = str(visite.get(ADRESSE).json()["jeton"]).partition(".")[0]
        lu = json.loads(base64.urlsafe_b64decode(jeton + "=="))
        assert (lu["client"], lu["plusieurs"]) == ("acme", False)


def test_le_bandeau_marche_encore_quand_la_base_est_arretee(
    scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "ATTENTE", 1)
    monkeypatch.setattr(tenue, "_REPOS", 0.05)
    scene.inscrire(role=ADMINISTRATEUR)
    with (
        relais_a_part(scene.adresses.application) as base,
        scene.ouvrir(developpement=True, direct=CLE, base=base.adresse, donnees=tmp_path) as visite,
    ):
        connecter(visite)
        assert visite.get(ADRESSE).status_code == 200
        attendre(lambda: any(tmp_path.rglob(f"{scene.acme}.copie")))
        base.couper()
        assert visite.get("/api/session").json()["secours"]
        assert visite.get(ADRESSE).status_code == 200


def test_la_page_laissee_ouverte_ne_prolonge_pas_la_session(scene: Scene, horloge: Horloge) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    seule = {"x-kora-seule": "1"}
    with scene.ouvrir(developpement=True, direct=CLE) as visite:
        connecter(visite)
        for _ in range(3):
            horloge.avancer(timedelta(hours=2))
            assert visite.get(ADRESSE, headers=seule).status_code == 200
        # Un geste de la personne, lui, la prolonge.
        assert visite.get("/api/session").json()["compte"]
        horloge.avancer(timedelta(hours=7))
        assert visite.get(ADRESSE, headers=seule).status_code == 200
        horloge.avancer(timedelta(hours=2))
        assert visite.get(ADRESSE, headers=seule).status_code == 401


def test_un_geste_prolonge_la_session_quoi_qu_en_dise_la_page(
    scene: Scene, horloge: Horloge
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    seule = {"x-kora-seule": "1"}
    with scene.ouvrir(developpement=True, direct=CLE) as visite:
        connecter(visite)
        horloge.avancer(timedelta(minutes=10))
        assert visite.post("/api/equipes", json={"nom": "Caisse"}, headers=seule).status_code == 201
        horloge.avancer(timedelta(hours=7, minutes=55))
        assert visite.get(ADRESSE, headers=seule).status_code == 200
