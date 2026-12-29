"""Ce que « droit », « connecte » et « publique » laissent passer, sur de vraies routes."""

from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.alertes import VOIR
from app.audit.droits import LIRE as LIRE_LE_JOURNAL
from app.comptes.acces import connecte, droit, publique
from app.comptes.droits import DROITS
from app.droits.catalogue import Droit, declarer
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.installable.droits import REGLER as ICONE
from app.personnes.droits import CHERCHER, EFFACER
from app.principal import assembler
from app.travaux.droits import SUIVRE
from tests.donnees import Horloge, creer_role, navigateur, socle
from tests.scene import EMAIL, Scene, connecter

LIRE, SAISIR, REGLER = "factures.lire", "factures.saisir", "factures.regler"
FACTURES = [
    Droit(LIRE, "Voir les factures", lecture=True, membre=True),
    Droit(SAISIR, "Saisir une facture", membre=True),
    Droit(REGLER, "Régler une facture"),
]
TOUS = {
    *(LIRE, SAISIR, REGLER, LIRE_LE_JOURNAL, CHERCHER, EFFACER, SUIVRE, ICONE, VOIR),
    *(prevu.nom for prevu in DROITS),
}


def ouvrir(scene: Scene, client: str = "acme", base: str | None = None) -> TestClient:
    """Ouvre un navigateur devant une application qui a une route par droit.

    Args:
        scene: L'application.
        client: Client visité.
        base: Adresse d'une autre base, pour un essai de panne.

    Returns:
        Le navigateur, à employer avec « with ».
    """
    reglages = replace(scene.reglages, developpement=True, base=base or scene.reglages.base)
    api: FastAPI = socle(reglages)
    declarer(api, "Factures", FACTURES)
    for nom in TOUS:
        api.add_api_route(f"/api/essai/{nom}", lambda: "fait", dependencies=[droit(nom)])
    api.add_api_route("/api/essai", lambda: "fait", dependencies=[connecte()])
    api.add_api_route("/api/accueil", lambda: "fait", dependencies=[publique()])
    api.add_api_route(
        "/api/reglement",
        lambda: "fait",
        methods=["POST"],
        dependencies=[droit(REGLER, preuve=True)],
    )
    return navigateur(assembler(api, reglages), f"{client}.exemple.ci", "https")


def permis(visite: TestClient) -> set[str]:
    """Essaie chaque droit.

    Args:
        visite: Navigateur d'une personne connectée.

    Returns:
        Ceux que l'application lui accorde. Tout autre refus qu'un droit manquant échoue.
    """
    accordes: set[str] = set()
    for nom in TOUS:
        reponse = visite.get(f"/api/essai/{nom}")
        if reponse.status_code == 200:
            accordes.add(nom)
        else:
            assert (reponse.status_code, reponse.json()["type"]) == (403, "kora:droit-necessaire")
            assert nom in reponse.json()["detail"]
    return accordes


@pytest.mark.parametrize(
    ("role", "attendus"),
    [(ADMINISTRATEUR, TOUS), (MEMBRE, {LIRE, SAISIR}), (LECTEUR, {LIRE}), ("Caisse", {REGLER})],
)
def test_chaque_droit_autorise_et_refuse(scene: Scene, role: str, attendus: set[str]) -> None:
    if role == "Caisse":
        role = scene.faire(lambda base: creer_role(base, scene.acme, "Caisse", REGLER))
    scene.inscrire(role=role)
    with ouvrir(scene) as visite:
        assert visite.get(f"/api/essai/{LIRE}").status_code == 401
        connecter(visite)
        assert permis(visite) == attendus
        assert set(visite.get("/api/session").json()["compte"]["droits"]) == attendus
        assert visite.get("/api/essai").status_code == 200


def test_le_meme_nom_de_role_chez_deux_clients(scene: Scene) -> None:
    ici = scene.faire(lambda base: creer_role(base, scene.acme, "Caisse", REGLER))
    ailleurs = scene.faire(lambda base: creer_role(base, scene.globex, "Caisse", LIRE))
    scene.inscrire(role=ici)
    scene.inscrire(role=ailleurs, client=scene.globex)
    with ouvrir(scene) as chez_acme, ouvrir(scene, "globex") as chez_globex:
        connecter(chez_acme)
        connecter(chez_globex)
        assert permis(chez_acme) == {REGLER}
        assert permis(chez_globex) == {LIRE}


def test_le_droit_passe_avant_le_mot_de_passe(scene: Scene, horloge: Horloge) -> None:
    scene.inscrire()
    scene.inscrire("chef@exemple.ci", role=ADMINISTRATEUR)
    with ouvrir(scene) as visite, ouvrir(scene) as chef:
        connecter(visite, EMAIL)
        connecter(chef, "chef@exemple.ci")
        assert chef.post("/api/reglement").status_code == 200
        horloge.avancer(timedelta(minutes=16))
        # Redonner son mot de passe ne servirait à rien à qui n'a pas le droit.
        assert visite.post("/api/reglement").json()["type"] == "kora:droit-necessaire"
        assert chef.post("/api/reglement").json()["type"] == "kora:preuve-necessaire"


def test_une_route_publique_repond_sans_base(scene: Scene) -> None:
    with ouvrir(scene, base="postgresql://personne:rien@127.0.0.1:1/kora") as visite:
        assert visite.get("/api/accueil").status_code == 200
        visite.cookies.set("__Host-session", "x" * 43)
        assert visite.get("/api/accueil").status_code == 200
        assert visite.get("/api/essai").status_code == 503
