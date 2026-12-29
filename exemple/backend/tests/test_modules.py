"""Modules du projet : tous sont branchés, et chacun l'est comme il faut."""

from dataclasses import replace
from pathlib import Path
from types import ModuleType

import pytest
from fastapi import APIRouter

from app import modules
from app.comptes.acces import AccesNonDitError, connecte, droit
from app.droits.catalogue import Droit, DroitMalDeclareError
from app.droits.modeles import ADMINISTRATEUR, LECTEUR
from app.module import Module
from app.modules import registre
from app.principal import assembler, creer_api
from app.reglages import Reglages
from tests.donnees import SECRET
from tests.scene import Scene, connecter

REGLAGES = Reglages(hote="127.0.0.1", port=1, secret=SECRET, developpement=True)


def module(nom: str, *dependances: object) -> Module:
    """Fabrique un module qui a un droit et une route.

    Args:
        nom: Nom du module, comme « ventes ».
        *dependances: Ce que la route demande ; par défaut, le droit du module.

    Returns:
        Le module.
    """
    routeur = APIRouter(prefix=f"/api/{nom}")
    demande = list(dependances) or [droit(f"{nom}.lire")]
    routeur.add_api_route("", lambda: nom, dependencies=demande)  # pyright: ignore[reportArgumentType]
    return Module(nom.title(), (Droit(f"{nom}.lire", f"Voir les {nom}", lecture=True),), routeur)


def test_le_registre_nomme_chaque_dossier() -> None:
    dossiers = {fichier.parent.name for fichier in Path(modules.__path__[0]).glob("*/__init__.py")}
    inscrits = {nom for nom, valeur in vars(registre).items() if isinstance(valeur, ModuleType)}
    assert inscrits == dossiers, "lancez « kora gen »"
    assert len(registre.MODULES) == len(dossiers), "lancez « kora gen »"


def test_les_modules_du_registre_sont_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registre, "MODULES", (module("ventes"),))
    droits = [titre for titre, _ in creer_api(REGLAGES).state.droits.modules()]
    assert droits == [
        "Utilisateurs",
        "Journal",
        "Données personnelles",
        "Travaux",
        "Application",
        "Alertes",
        "Ventes",
    ]


def test_un_module_apporte_ses_routes_et_ses_droits(scene: Scene) -> None:
    scene.inscrire(role=LECTEUR)
    scene.inscrire("chef@exemple.ci", role=ADMINISTRATEUR)
    ajoutes = (module("ventes"), module("achats"))
    with (
        scene.ouvrir(modules=ajoutes, developpement=True) as visite,
        scene.ouvrir(modules=ajoutes, developpement=True) as chef,
    ):
        assert visite.get("/api/ventes").status_code == 401
        connecter(visite)
        assert visite.get("/api/ventes").json() == "ventes"
        assert visite.get("/api/achats").json() == "achats"
        connecter(chef, "chef@exemple.ci")
        # Après le socle, dans l'ordre du registre.
        titres = [groupe["titre"] for groupe in chef.get("/api/droits").json()]
    assert titres == [
        "Utilisateurs",
        "Journal",
        "Données personnelles",
        "Travaux",
        "Application",
        "Alertes",
        "Ventes",
        "Achats",
    ]


def test_une_route_qui_ne_dit_pas_qui_entre_empeche_de_demarrer() -> None:
    muet = module("ventes")
    routeur = APIRouter()
    routeur.add_api_route("/api/ventes", lambda: "tout")
    with pytest.raises(AccesNonDitError, match="GET /api/ventes"):
        assembler(creer_api(REGLAGES, modules=[replace(muet, routeur=routeur)]), REGLAGES)


def test_deux_modules_n_ont_pas_le_meme_droit() -> None:
    with pytest.raises(DroitMalDeclareError, match=r"« ventes\.lire » .* déjà déclaré"):
        creer_api(REGLAGES, modules=[module("ventes"), module("ventes", connecte())])
