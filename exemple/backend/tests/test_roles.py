"""Gestion des rôles par l'API, sur un vrai PostgreSQL."""

import asyncio
import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.alertes import VOIR
from app.audit.droits import LIRE as LIRE_LE_JOURNAL
from app.base.audit import Trace
from app.base.connexion import Base
from app.base.portees import Limites
from app.comptes import roles
from app.comptes.acces import droit
from app.comptes.departs import RolePose
from app.comptes.droits import GERER_LES_COMPTES, GERER_LES_EQUIPES, GERER_LES_ROLES
from app.droits.catalogue import Droit, declarer
from app.droits.modeles import (
    ADMINISTRATEUR,
    LECTEUR,
    MEMBRE,
    ROLES,
    DroitDuRole,
    VersionDuRole,
)
from app.droits.politique import Politique
from app.erreurs import ProblemeError
from app.horloge import maintenant
from app.installable.droits import REGLER as ICONE
from app.personnes.droits import CHERCHER, EFFACER
from app.principal import assembler
from app.travaux.droits import SUIVRE
from tests.donnees import Horloge, creer_role, navigateur, ouverte, socle
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter

CHEF = "chef@exemple.ci"
LIRE, REGLER = "factures.lire", "factures.regler"


def avec_des_factures(scene: Scene, *droits: Droit) -> FastAPI:
    """Crée l'API avec un module de factures.

    Args:
        scene: L'application.
        *droits: Droits à y ajouter.

    Returns:
        L'API, où la double authentification n'est pas exigée.
    """
    api = socle(replace(scene.reglages, developpement=True))
    declarer(
        api,
        "Factures",
        [
            Droit(LIRE, "Voir les factures", lecture=True, portee=True),
            Droit(REGLER, "Régler", membre=True),
        ],
    )
    declarer(api, "Autres", droits)
    api.add_api_route("/api/factures-de-test", lambda: "lues", dependencies=[droit(LIRE)])
    return api


def ouvrir(scene: Scene, api: FastAPI) -> TestClient:
    """Ouvre un navigateur devant une API.

    Args:
        scene: L'application.
        api: L'API rendue par « avec_des_factures ».

    Returns:
        Le navigateur, à employer avec « with ».
    """
    return navigateur(
        assembler(api, replace(scene.reglages, developpement=True)), "acme.exemple.ci", "https"
    )


@pytest.fixture
def chef(scene: Scene, horloge: Horloge) -> Iterator[TestClient]:
    """Connecte un administrateur chez « acme », avec un module de factures.

    Args:
        scene: L'application.
        horloge: L'heure, arrêtée avant la connexion.

    Yields:
        Son navigateur.
    """
    del horloge
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite, CHEF)
        yield visite


def liste(visite: TestClient) -> dict[str, dict[str, Any]]:
    """Demande la liste des rôles.

    Args:
        visite: Navigateur d'une personne qui en a le droit.

    Returns:
        Les rôles, par nom.
    """
    reponse = visite.get("/api/roles")
    assert reponse.status_code == 200, reponse.text
    return {role["nom"]: role for role in reponse.json()}


def test_les_droits_se_lisent_par_module(chef: TestClient) -> None:
    modules = chef.get("/api/droits").json()
    assert [m["titre"] for m in modules] == [
        "Utilisateurs",
        "Journal",
        "Données personnelles",
        "Travaux",
        "Application",
        "Alertes",
        "Factures",
        "Autres",
    ]
    assert modules[6]["droits"][0] == {
        "nom": LIRE,
        "phrase": "Voir les factures",
        "sensible": False,
        "permis": True,
        "portee": "toutes",
    }
    assert all(d["sensible"] for m in modules[:3] for d in m["droits"])


def test_creer_modifier_et_supprimer_un_role(scene: Scene, chef: TestClient) -> None:
    creation = chef.post("/api/roles", json={"nom": " Comptable ", "droits": [LIRE, LIRE]})
    assert creation.status_code == 201
    cle = creation.json()["cle"]
    assert list(liste(chef)) == ["Administrateur", "Membre", "Lecteur", "Comptable"]
    assert liste(chef)["Comptable"] == {
        "cle": cle,
        "nom": "Comptable",
        "fourni": False,
        "droits": [LIRE],
        "limites": [],
        "comptes": 0,
        "modifiable": True,
        "version": 1,
        "propose": None,
    }
    assert liste(chef)["Administrateur"]["comptes"] == 1
    assert liste(chef)["Administrateur"]["version"] == 0

    scene.inscrire(role=cle)
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        assert visite.get("/api/factures-de-test").json() == "lues"
        # Un autre processus que « chef » : le numéro lu dans la base suffit à le prévenir.
        change = {"nom": "Comptable en chef", "droits": [REGLER]}
        assert chef.put(f"/api/roles/{cle}", json=change).status_code == 204
        assert visite.get("/api/factures-de-test").status_code == 403
        compte = visite.get("/api/session").json()["compte"]
        assert (compte["roles"], compte["droits"]) == (["Comptable en chef"], [REGLER])
        chef.put(f"/api/roles/{cle}", json={"nom": "Comptable", "droits": [LIRE]})
        assert visite.get("/api/factures-de-test").status_code == 200

        occupe = chef.delete(f"/api/roles/{cle}")
        assert occupe.status_code == 409
        assert "Une personne a encore ce rôle" in occupe.json()["detail"]
        moi = chef.get("/api/utilisateurs", params={"recherche": EMAIL}).json()["elements"][0]
        chef.put(f"/api/utilisateurs/{moi['id']}/roles", json={"roles": [LECTEUR]})
    assert chef.delete(f"/api/roles/{cle}").status_code == 204
    assert "Comptable" not in liste(chef)
    assert chef.delete(f"/api/roles/{cle}").status_code == 404

    async def restes(base: Base) -> int:
        """Compte les droits de rôles encore dans la base.

        Args:
            base: La base ouverte.

        Returns:
            Leur nombre.
        """
        async with base.session(scene.acme) as session:
            return len((await session.scalars(sa.select(DroitDuRole))).all())

    assert scene.faire(restes) == 0


def test_l_apercu_dit_qui_perd_quoi(scene: Scene, chef: TestClient) -> None:
    caisse = chef.post("/api/roles", json={"nom": "Caisse", "droits": [LIRE, REGLER]}).json()["cle"]
    adresse = f"/api/roles/{caisse}/apercu"

    def perdus(*droits: str) -> list[dict[str, Any]]:
        """Demande l'aperçu.

        Args:
            *droits: Droits que « Caisse » garderait.

        Returns:
            Les droits perdus.
        """
        reponse = chef.post(adresse, json={"nom": "Caisse", "droits": droits})
        assert reponse.status_code == 200, reponse.text
        return reponse.json()

    # Personne n'a encore ce rôle : personne ne perd rien.
    assert perdus() == []
    scene.inscrire("awa@exemple.ci", role=caisse, nom="Awa")
    # « Lecteur » lui laisse voir les factures, et « Membre » lui laisse aussi les régler.
    scene.inscrire("koffi@exemple.ci", role=[LECTEUR, caisse], nom="Koffi")
    scene.inscrire("issa@exemple.ci", role=[caisse, MEMBRE], nom="Issa")
    assert perdus(LIRE, REGLER) == []
    assert perdus(REGLER) == [
        {
            "phrase": "Voir les factures",
            "reste": "rien",
            "noms": ["Awa", "Issa"],
            "nombre": 2,
            "moi": False,
            "administrateurs_seuls": False,
        }
    ]
    voir, regler = perdus()
    assert (voir["noms"], regler["noms"]) == (["Awa", "Issa"], ["Awa", "Koffi"])
    # Rien n'a changé.
    assert liste(chef)["Caisse"]["droits"] == [LIRE, REGLER]


def test_l_apercu_compte_au_dela_de_cinq_et_previent_du_dernier(
    scene: Scene, chef: TestClient
) -> None:
    caisse = chef.post("/api/roles", json={"nom": "Caisse", "droits": [REGLER]}).json()["cle"]
    for nom in ("Zoé", "awa", "Bintou", "Chantal", "David", "Éva"):
        scene.inscrire(f"{ord(nom[0])}@exemple.ci", role=caisse, nom=nom)
    scene.inscrire("sans-nom@exemple.ci", role=[caisse, LECTEUR], nom="")
    parti = scene.inscrire("parti@exemple.ci", role=caisse, nom="Aaron")
    assert chef.put(f"/api/utilisateurs/{parti.id}/actif", json={"actif": False}).status_code == 204

    demande: dict[str, object] = {"nom": "Caisse", "droits": []}
    [regler] = chef.post(f"/api/roles/{caisse}/apercu", json=demande).json()

    assert regler["noms"] == ["awa", "Bintou", "Chantal", "David", "Éva"]
    assert regler["nombre"] == 7
    # Le rôle « Membre » le permet aussi, mais personne ne l'a.
    assert regler["administrateurs_seuls"] is True


def test_l_apercu_previent_qui_se_retire_un_droit(scene: Scene) -> None:
    gerant = scene.faire(lambda base: creer_role(base, scene.acme, "Gérant", GERER_LES_ROLES))
    scene.inscrire(role=gerant, nom="Awa")
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        demande: dict[str, object] = {"nom": "Gérant", "droits": []}
        [perdu] = visite.post(f"/api/roles/{gerant}/apercu", json=demande).json()
        assert (perdu["moi"], perdu["noms"]) == (True, ["Awa"])


def test_les_versions_d_un_role_et_le_retour(chef: TestClient) -> None:
    cle = chef.post("/api/roles", json={"nom": "Caisse", "droits": [REGLER, LIRE]}).json()["cle"]
    adresse = f"/api/roles/{cle}"
    assert chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE]}).status_code == 204
    # Rien de changé : pas de version de plus.
    assert chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE]}).status_code == 204
    chef.put(adresse, json={"nom": "Caisse du soir", "droits": [LIRE]})

    versions = chef.get(f"{adresse}/versions").json()

    assert [(v["numero"], v["nom"], v["droits"]) for v in versions] == [
        (3, "Caisse du soir", [LIRE]),
        (2, "Caisse", [LIRE]),
        (1, "Caisse", [LIRE, REGLER]),
    ]
    moi = chef.get("/api/session").json()["compte"]["nom"]
    assert {v["auteur"] for v in versions} == {moi}
    assert all(v["le"] for v in versions)
    # Y revenir en fait une de plus.
    premiere = {"nom": versions[2]["nom"], "droits": versions[2]["droits"], "version": 3}
    assert chef.put(adresse, json=premiere).status_code == 204
    caisse = liste(chef)["Caisse"]
    assert (caisse["version"], caisse["droits"]) == (4, [LIRE, REGLER])
    # Un rôle supprimé emporte ses versions.
    assert chef.delete(adresse).status_code == 204
    assert chef.get(f"{adresse}/versions").status_code == 404


def test_un_role_change_par_un_collegue_ne_s_ecrase_pas(chef: TestClient) -> None:
    cle = chef.post("/api/roles", json={"nom": "Caisse", "droits": []}).json()["cle"]
    adresse = f"/api/roles/{cle}"
    chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE], "version": 1})
    refus = chef.put(adresse, json={"nom": "Caisse", "droits": [REGLER], "version": 1})
    assert (refus.status_code, "vient de changer" in refus.json()["detail"]) == (409, True)
    assert liste(chef)["Caisse"]["droits"] == [LIRE]
    # La même demande, refaite après une coupure du réseau, est déjà faite.
    encore = chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE], "version": 1})
    assert encore.status_code == 204


def test_l_application_propose_des_droits_sans_rien_changer(scene: Scene) -> None:
    gerant = scene.faire(lambda base: creer_role(base, scene.acme, "Gérant", GERER_LES_ROLES))
    siens = scene.faire(lambda base: creer_role(base, scene.acme, "Caisse", REGLER))
    ailleurs = scene.faire(lambda base: creer_role(base, scene.globex, "Caisse", REGLER))

    async def poser(base: Base) -> None:
        """Note chez les deux clients que l'application connaît leur rôle « Caisse ».

        Args:
            base: La base ouverte.
        """
        for client, role in ((scene.acme, siens), (scene.globex, ailleurs)):
            async with base.session(client) as session:
                session.add(RolePose(nom="Caisse", role_id=UUID(role), pose_le=maintenant()))

    scene.faire(poser)
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    api = avec_des_factures(scene)
    with ouvrir(scene, api) as visite:
        connecter(visite, CHEF)
        assert liste(visite)["Caisse"]["propose"] is None
        api.state.roles_de_depart = {"Caisse": {LIRE: "siennes", REGLER: "toutes"}}

        lus = visite.get("/api/roles")
        caisse = liste(visite)["Caisse"]

        assert caisse["droits"] == [REGLER]
        assert caisse["propose"] == {
            "droits": [LIRE, REGLER],
            "limites": [{"droit": LIRE, "portee": "siennes"}],
            "nouveau": True,
        }
        assert ailleurs not in lus.text
        assert liste(visite)["Gérant"]["propose"] is None
        # Le reprendre est une modification ordinaire. Un collègue passé avant n'est pas écrasé.
        adresse = f"/api/roles/{siens}"
        depuis = caisse["version"]
        visite.put(adresse, json={"nom": "Caisse", "droits": [], "version": depuis})
        voulu = {"nom": "Caisse", **caisse["propose"], "version": depuis}
        del voulu["nouveau"]
        assert visite.put(adresse, json=voulu).status_code == 409
        assert visite.put(adresse, json={**voulu, "version": depuis + 1}).status_code == 204
        assert liste(visite)["Caisse"]["propose"] is None
    # Un gérant ne règle pas les factures : il ne peut pas modifier ce rôle, et n'en apprend rien.
    api.state.roles_de_depart = {"Caisse": {REGLER: "toutes"}}
    scene.inscrire("ada@exemple.ci", role=gerant)
    with ouvrir(scene, api) as visite:
        connecter(visite, "ada@exemple.ci")
        caisse = liste(visite)["Caisse"]
        assert (caisse["modifiable"], caisse["propose"]) == (False, None)
    # Qui ne gère pas les rôles n'en apprend rien.
    scene.inscrire("koffi@exemple.ci", role=siens)
    with ouvrir(scene, api) as visite:
        connecter(visite, "koffi@exemple.ci")
        assert visite.get("/api/roles").status_code == 403


def test_la_liste_ne_melange_pas_deux_versions(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un collègue enregistre pendant que la liste se lit : elle dit tout l'ancien état."""
    cle = chef.post("/api/roles", json={"nom": "Caisse", "droits": [LIRE, REGLER]}).json()["cle"]
    compter = roles.compter

    async def compter_apres_un_collegue(session: AsyncSession) -> dict[str, int]:
        """Compte, juste après le changement du collègue.

        Args:
            session: Session de la base.

        Returns:
            Le nombre de personnes de chaque rôle.
        """
        await session.execute(sa.delete(DroitDuRole).where(DroitDuRole.droit == REGLER))
        session.add(VersionDuRole(role_id=UUID(cle), numero=2, nom="Caisse", droits=[LIRE]))
        await session.flush()
        return await compter(session)

    monkeypatch.setattr(roles, "compter", compter_apres_un_collegue)
    lue = liste(chef)["Caisse"]
    assert (lue["droits"], lue["version"]) == ([LIRE, REGLER], 1)
    # L'enregistrer telle quelle est donc refusé, au lieu de rendre « Régler ».
    saisi = {"nom": "Caisse du soir", "droits": lue["droits"], "version": lue["version"]}
    assert chef.put(f"/api/roles/{cle}", json=saisi).status_code == 409


def test_l_apercu_ne_demande_rien_a_casbin_pour_chaque_groupe(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sinon, avec beaucoup de rôles, l'application entière attend pendant des secondes."""
    caisse = chef.post("/api/roles", json={"nom": "Caisse", "droits": [LIRE]}).json()["cle"]
    for numero, autres in enumerate(([], [MEMBRE], [LECTEUR], [MEMBRE, LECTEUR])):
        scene.inscrire(f"{numero}@exemple.ci", role=[caisse, *autres])
    questions: list[str] = []
    permet = Politique.permet

    def compter(politique: Politique, siens: list[str], voulu: str) -> bool:
        """Compte les questions posées.

        Args:
            politique: La politique.
            siens: Clés des rôles.
            voulu: Le droit.

        Returns:
            La réponse de Casbin.
        """
        questions.append(voulu)
        return permet(politique, siens, voulu)

    monkeypatch.setattr(Politique, "permet", compter)
    demande: dict[str, object] = {"nom": "Caisse", "droits": []}
    [perdu] = chef.post(f"/api/roles/{caisse}/apercu", json=demande).json()
    assert perdu["nombre"] == 2
    # Celle de la route, et rien d'autre.
    assert questions == [GERER_LES_ROLES]


def test_l_apercu_refuse_deja_un_nom_pris(chef: TestClient) -> None:
    cle = chef.post("/api/roles", json={"nom": "Caisse", "droits": [LIRE]}).json()["cle"]
    refus = chef.post(f"/api/roles/{cle}/apercu", json={"nom": "Membre", "droits": []})
    assert refus.status_code == 409
    assert [erreur["champ"] for erreur in refus.json()["erreurs"]] == ["body.nom"]


def test_les_versions_et_l_apercu_ont_les_memes_refus(scene: Scene, chef: TestClient) -> None:
    saisi = {"nom": "Fort", "droits": [GERER_LES_COMPTES]}
    fort = chef.post("/api/roles", json=saisi).json()["cle"]
    gerant = scene.faire(lambda base: creer_role(base, scene.acme, "Gérant", GERER_LES_ROLES))
    scene.inscrire(role=gerant)
    vide: dict[str, object] = {"nom": "x", "droits": []}
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        for cle, code in ((fort, 403), (ADMINISTRATEUR, 409), ("invente", 404)):
            assert visite.get(f"/api/roles/{cle}/versions").status_code == code
            assert visite.post(f"/api/roles/{cle}/apercu", json=vide).status_code == code
        trop = {"nom": "x", "droits": [LIRE]}
        assert visite.post(f"/api/roles/{gerant}/apercu", json=trop).status_code == 403


def test_un_role_limite_un_droit(chef: TestClient) -> None:
    """La limite se pose, reste si l'on n'en parle pas, se garde dans les versions, et s'enlève."""
    siennes = [{"droit": LIRE, "portee": "siennes"}]
    saisi = {"nom": "Caisse", "droits": [LIRE, REGLER], "limites": siennes}
    cle = chef.post("/api/roles", json=saisi).json()["cle"]
    adresse = f"/api/roles/{cle}"
    assert liste(chef)["Caisse"]["limites"] == siennes
    # Un programme d'avant les portées n'en dit rien : il ne doit pas tout ouvrir sans le savoir.
    chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE]})
    assert liste(chef)["Caisse"]["limites"] == siennes
    chef.put(adresse, json={"nom": "Caisse", "droits": [LIRE], "limites": []})
    assert liste(chef)["Caisse"]["limites"] == []
    versions = chef.get(f"{adresse}/versions").json()
    assert [version["limites"] for version in versions] == [[], siennes, siennes]


def test_un_droit_sans_portee_ne_se_limite_pas(chef: TestClient) -> None:
    limites = [{"droit": REGLER, "portee": "siennes"}]
    refus = chef.post("/api/roles", json={"nom": "A", "droits": [REGLER], "limites": limites})
    assert (refus.status_code, refus.json()["erreurs"][0]["champ"]) == (422, "body.limites")
    portees = {d["nom"]: d["portee"] for m in chef.get("/api/droits").json() for d in m["droits"]}
    assert (portees[LIRE], portees[REGLER]) == ("toutes", "fixe")


def test_on_ne_donne_pas_plus_large_que_soi(scene: Scene, chef: TestClient) -> None:
    equipe = [{"droit": LIRE, "portee": "equipe"}]
    saisi = {"nom": "Gérant", "droits": [GERER_LES_ROLES, LIRE], "limites": equipe}
    gerant = chef.post("/api/roles", json=saisi).json()["cle"]
    chef.post("/api/roles", json={"nom": "Large", "droits": [LIRE]})
    scene.inscrire(role=gerant)
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        assert visite.get("/api/session").json()["compte"]["limites"] == equipe
        assert not liste(visite)["Large"]["modifiable"]
        for nom, limites, code in (
            ("A", [], 403),
            ("B", equipe, 201),
            ("C", [{"droit": LIRE, "portee": "siennes"}], 201),
        ):
            nouveau = {"nom": nom, "droits": [LIRE], "limites": limites}
            assert visite.post("/api/roles", json=nouveau).status_code == code


def test_deux_roles_donnent_la_portee_la_plus_large(scene: Scene, chef: TestClient) -> None:
    crees = [
        chef.post(
            "/api/roles",
            json={"nom": portee, "droits": [LIRE], "limites": [{"droit": LIRE, "portee": portee}]},
        ).json()["cle"]
        for portee in ("siennes", "equipe")
    ]
    scene.inscrire("un@exemple.ci", role=crees)
    scene.inscrire("deux@exemple.ci", role=[*crees, LECTEUR])
    attendues: dict[str, list[dict[str, str]]] = {
        "un@exemple.ci": [{"droit": LIRE, "portee": "equipe"}],
        "deux@exemple.ci": [],
    }
    for email, limites in attendues.items():
        with ouvrir(scene, avec_des_factures(scene)) as visite:
            connecter(visite, email)
            assert visite.get("/api/session").json()["compte"]["limites"] == limites


def test_l_apercu_dit_une_portee_reduite(scene: Scene, chef: TestClient) -> None:
    caisse = chef.post("/api/roles", json={"nom": "Caisse", "droits": [LIRE]}).json()["cle"]
    equipe = chef.post(
        "/api/roles",
        json={"nom": "Équipe", "droits": [LIRE], "limites": [{"droit": LIRE, "portee": "equipe"}]},
    ).json()["cle"]
    scene.inscrire("awa@exemple.ci", role=caisse, nom="Awa")
    scene.inscrire("koffi@exemple.ci", role=[caisse, equipe], nom="Koffi")
    scene.inscrire("issa@exemple.ci", role=[caisse, LECTEUR], nom="Issa")

    def apercu(**plus: object) -> list[tuple[str, list[str]]]:
        """Demande qui y perd.

        Args:
            **plus: Ce qui change dans le rôle.

        Returns:
            Ce qui reste, et les noms.
        """
        saisi = {"nom": "Caisse", "droits": [LIRE], "limites": []} | plus
        lues = chef.post(f"/api/roles/{caisse}/apercu", json=saisi).json()
        return [(perte["reste"], perte["noms"]) for perte in lues]

    assert apercu() == []
    siennes = [{"droit": LIRE, "portee": "siennes"}]
    assert apercu(limites=siennes) == [("siennes", ["Awa"]), ("equipe", ["Koffi"])]
    assert apercu(droits=[]) == [("rien", ["Awa"]), ("equipe", ["Koffi"])]


def test_modifier_un_role_ne_note_que_ce_qui_change(scene: Scene, chef: TestClient) -> None:
    role = {"nom": "Comptable", "droits": [LIRE, REGLER]}
    cle = chef.post("/api/roles", json=role).json()["cle"]
    assert chef.put(f"/api/roles/{cle}", json=role | {"droits": [LIRE]}).status_code == 204

    async def gestes(base: Base) -> list[tuple[str, str | None]]:
        """Lit dans le journal ce qui est arrivé aux droits des rôles.

        Args:
            base: La base ouverte.

        Returns:
            Chaque geste et le droit concerné.
        """
        demande = sa.select(Trace.geste, Trace.nom).where(Trace.source == "droits_des_roles")
        async with base.session(scene.acme) as session:
            return [(geste, nom) for geste, nom in await session.execute(demande)]

    # Sans quoi « Régler » retiré s'y lirait comme « tout retiré, puis Voir redonné ».
    assert sorted(scene.faire(gestes)) == [
        ("ajoute", LIRE),
        ("ajoute", REGLER),
        ("supprime", REGLER),
    ]


@pytest.mark.parametrize(
    ("nom", "code"),
    [
        ("comptable", 409),
        ("COMPTABLE ", 409),
        ("membre", 409),
        ("Administrateur", 409),
        ("  ", 422),
        ("a" * 61, 422),
        ("Chef\0", 422),
        ("Chef\nde rang", 422),
        # Un nom qui se lit comme un autre ferait donner le mauvais rôle.
        ("Membre\u200b", 422),
        ("\u202eertem", 422),
    ],
)
def test_un_nom_de_role_refuse_dit_pourquoi(chef: TestClient, nom: str, code: int) -> None:
    chef.post("/api/roles", json={"nom": "Comptable", "droits": []})
    refus = chef.post("/api/roles", json={"nom": nom, "droits": []})
    assert refus.status_code == code
    assert [erreur["champ"] for erreur in refus.json()["erreurs"]] == ["body.nom"]
    assert len(liste(chef)) == 4


def test_deux_ecritures_du_meme_accent_font_le_meme_nom(chef: TestClient) -> None:
    chef.post("/api/roles", json={"nom": "Écriture", "droits": []})
    refus = chef.post("/api/roles", json={"nom": "E\u0301criture", "droits": []})
    assert refus.status_code == 409


def test_un_role_garde_son_nom_en_changeant_la_casse(chef: TestClient) -> None:
    cle = chef.post("/api/roles", json={"nom": "école", "droits": []}).json()["cle"]
    reponse = chef.put(f"/api/roles/{cle}", json={"nom": "École", "droits": []})
    assert reponse.status_code == 204
    assert "École" in liste(chef)


def test_un_droit_inconnu_est_refuse(chef: TestClient) -> None:
    refus = chef.post("/api/roles", json={"nom": "Stock", "droits": ["stocks.lire", LIRE]})
    assert refus.status_code == 422
    assert "stocks.lire" in refus.json()["detail"]
    # Les droits que Kora emploie lui-même ne se donnent pas non plus.
    assert (
        chef.post("/api/roles", json={"nom": "A", "droits": ["kora.connecte"]}).status_code == 422
    )


def test_un_role_fourni_ne_se_modifie_pas(chef: TestClient) -> None:
    for cle in ROLES:
        refus = chef.put(f"/api/roles/{cle}", json={"nom": "X", "droits": []})
        assert refus.status_code == 409
        assert "Copiez-le" in refus.json()["detail"]
        assert chef.delete(f"/api/roles/{cle}").status_code == 409
    for cle in ("inconnu", str(uuid7())):
        assert chef.put(f"/api/roles/{cle}", json={"nom": "X", "droits": []}).status_code == 404


def test_un_autre_client_garde_ses_roles(scene: Scene, chef: TestClient) -> None:
    ailleurs = scene.faire(lambda base: creer_role(base, scene.globex, "Comptable", LIRE))
    assert "Comptable" not in liste(chef)
    assert chef.delete(f"/api/roles/{ailleurs}").status_code == 404
    assert chef.put(f"/api/roles/{ailleurs}", json={"nom": "X", "droits": []}).status_code == 404
    vide: dict[str, object] = {"nom": "X", "droits": []}
    assert chef.post(f"/api/roles/{ailleurs}/apercu", json=vide).status_code == 404
    assert chef.get(f"/api/roles/{ailleurs}/versions").status_code == 404
    # Le même nom ne gêne pas d'un client à l'autre.
    assert chef.post("/api/roles", json={"nom": "Comptable", "droits": []}).status_code == 201


def test_on_ne_donne_pas_un_droit_que_l_on_n_a_pas(scene: Scene, chef: TestClient) -> None:
    del chef
    puissant = scene.faire(lambda base: creer_role(base, scene.acme, "Puissant", REGLER))
    mien = scene.faire(lambda base: creer_role(base, scene.acme, "Rôles", GERER_LES_ROLES, LIRE))
    scene.inscrire(role=mien)
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        permis = {
            d["nom"]: d["permis"] for m in visite.get("/api/droits").json() for d in m["droits"]
        }
        assert permis == {
            GERER_LES_COMPTES: False,
            GERER_LES_ROLES: True,
            GERER_LES_EQUIPES: False,
            LIRE_LE_JOURNAL: False,
            CHERCHER: False,
            EFFACER: False,
            SUIVRE: False,
            ICONE: False,
            VOIR: False,
            LIRE: True,
            REGLER: False,
        }
        assert not liste(visite)["Puissant"]["modifiable"]
        refus = [
            visite.post("/api/roles", json={"nom": "A", "droits": [REGLER]}),
            visite.put(f"/api/roles/{mien}", json={"nom": "Rôles", "droits": [REGLER]}),
            visite.put(f"/api/roles/{puissant}", json={"nom": "Puissant", "droits": []}),
            visite.delete(f"/api/roles/{puissant}"),
        ]
        assert [r.status_code for r in refus] == [403] * 4
        assert visite.post("/api/roles", json={"nom": "A", "droits": [LIRE]}).status_code == 201

        # S'ôter un droit agit tout de suite, sur soi aussi.
        moins = visite.put(f"/api/roles/{mien}", json={"nom": "Rôles", "droits": [LIRE]})
        assert moins.status_code == 204
        assert visite.get("/api/roles").json()["type"] == "kora:droit-necessaire"
        assert visite.get("/api/factures-de-test").status_code == 200


def sans_tirets(cle: str) -> str:
    """Écrit un identifiant d'une autre façon, que Python lit aussi.

    Args:
        cle: L'identifiant.

    Returns:
        Le même, sans tirets.
    """
    return cle.replace("-", "")


@pytest.mark.parametrize("ecrire", [str.upper, sans_tirets], ids=["majuscules", "sans tirets"])
def test_l_ecriture_de_la_cle_ne_change_pas_les_controles(
    scene: Scene, chef: TestClient, ecrire: Callable[[str], str]
) -> None:
    fort = scene.faire(lambda base: creer_role(base, scene.acme, "Fort", GERER_LES_COMPTES))
    mien = scene.faire(lambda base: creer_role(base, scene.acme, "Rôles", GERER_LES_ROLES))
    scene.inscrire(role=mien)
    with ouvrir(scene, avec_des_factures(scene)) as visite:
        connecter(visite)
        adresse = f"/api/roles/{ecrire(fort)}"
        assert visite.put(adresse, json={"nom": "Fort", "droits": []}).status_code == 403
        assert visite.delete(adresse).status_code == 403
        assert visite.delete(f"/api/roles/{ecrire(mien)}").status_code == 409
    assert liste(chef)["Fort"]["droits"] == [GERER_LES_COMPTES]


def test_sans_le_droit_ou_sans_preuve_rien_ne_se_fait(
    scene: Scene, chef: TestClient, horloge: Horloge
) -> None:
    cle = chef.post("/api/roles", json={"nom": "Comptable", "droits": []}).json()["cle"]
    lectures = [
        ("GET", "/api/roles"),
        ("GET", "/api/droits"),
        ("GET", f"/api/roles/{cle}/versions"),
        ("POST", f"/api/roles/{cle}/apercu"),
    ]
    ecritures = [
        ("POST", "/api/roles"),
        ("PUT", f"/api/roles/{cle}"),
        ("DELETE", f"/api/roles/{cle}"),
    ]
    corps = {"nom": "Autre", "droits": [LIRE]}
    accueil = scene.faire(lambda base: creer_role(base, scene.acme, "Accueil", GERER_LES_COMPTES))
    for numero, role in enumerate((MEMBRE, LECTEUR, accueil)):
        scene.inscrire(f"awa{numero}@exemple.ci", role=role)
        with ouvrir(scene, avec_des_factures(scene)) as visite:
            connecter(visite, f"awa{numero}@exemple.ci")
            for methode, adresse in lectures + ecritures:
                refus = visite.request(
                    methode, adresse, json=None if methode in ("GET", "DELETE") else corps
                )
                assert (refus.status_code, refus.json()["type"]) == (403, "kora:droit-necessaire")
    horloge.avancer(timedelta(minutes=16))
    for methode, adresse in ecritures:
        refus = chef.request(methode, adresse, json=None if methode == "DELETE" else corps)
        assert refus.json()["type"] == "kora:preuve-necessaire"
    assert set(liste(chef)) == {*ROLES.values(), "Comptable", "Accueil"}


def test_un_nouveau_droit_n_entre_pas_dans_un_role_cree(scene: Scene, chef: TestClient) -> None:
    chef.post("/api/roles", json={"nom": "Comptable", "droits": [LIRE]})
    # L'application est mise à jour : un module apporte un droit.
    api = avec_des_factures(scene, Droit("stocks.lire", "Voir les stocks", lecture=True))
    with ouvrir(scene, api) as visite:
        connecter(visite, CHEF)
        droits = {nom: role["droits"] for nom, role in liste(visite).items()}
    assert droits["Comptable"] == [LIRE]
    assert "stocks.lire" in droits["Lecteur"]
    assert "stocks.lire" in droits["Administrateur"]
    assert "stocks.lire" not in droits["Membre"]


def test_un_droit_retire_du_code_disparait(scene: Scene, chef: TestClient) -> None:
    cle = scene.faire(lambda base: creer_role(base, scene.acme, "Ancien", LIRE, "stocks.lire"))
    assert liste(chef)["Ancien"]["droits"] == [LIRE]
    assert liste(chef)["Ancien"]["modifiable"]
    chef.put(f"/api/roles/{cle}", json={"nom": "Ancien", "droits": [LIRE]})

    async def droits(base: Base) -> list[str]:
        """Lit les droits gardés dans la base.

        Args:
            base: La base ouverte.

        Returns:
            Leurs noms.
        """
        async with base.session(scene.acme) as session:
            return list(await session.scalars(sa.select(DroitDuRole.droit)))

    assert scene.faire(droits) == [LIRE]


def test_un_droit_sensible_exige_le_telephone_tout_de_suite(scene: Scene) -> None:
    cle = scene.faire(lambda base: creer_role(base, scene.acme, "Accueil"))
    scene.inscrire(role=cle)
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with scene.ouvrir() as visite, scene.ouvrir(developpement=True) as chef:
        connecter(visite)
        connecter(chef, CHEF)
        assert visite.get("/api/essai").status_code == 200
        chef.put(f"/api/roles/{cle}", json={"nom": "Accueil", "droits": [GERER_LES_COMPTES]})
        assert visite.get("/api/essai").json()["type"] == "kora:protection-necessaire"
        assert visite.get("/api/session").json()["manque"] == "protection"


def test_un_changement_manque_ne_reste_pas_en_memoire(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cle = chef.post("/api/roles", json={"nom": "Comptable", "droits": [LIRE]}).json()["cle"]

    donner = roles._donner  # pyright: ignore[reportPrivateUsage]

    async def echouer(session: AsyncSession, role: UUID, droits: Limites) -> None:
        """Échoue une fois les droits et le nouveau numéro écrits, avant leur validation.

        Args:
            session: Session de la base.
            role: Le rôle.
            droits: Ses droits.

        Raises:
            ProblemeError: Toujours.
        """
        await donner(session, role, droits)
        raise ProblemeError(409, "Panne d'essai.")

    monkeypatch.setattr(roles, "_donner", echouer)
    refus = chef.put(f"/api/roles/{cle}", json={"nom": "Autre", "droits": [REGLER]})
    assert refus.status_code == 409
    assert liste(chef)["Comptable"]["droits"] == [LIRE]


def test_le_journal_dit_ce_que_le_role_permet(
    chef: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="app"):
        cle = chef.post("/api/roles", json={"nom": "Comptable", "droits": [REGLER, LIRE]}).json()[
            "cle"
        ]
        chef.put(f"/api/roles/{cle}", json={"nom": "Comptable", "droits": []})
        chef.delete(f"/api/roles/{cle}")
    lignes = [ligne.getMessage() for ligne in caplog.records if "rôle" in ligne.getMessage()]
    assert [ligne.partition(f"({cle}) ")[2] for ligne in lignes] == [
        f"créé : {LIRE}, {REGLER}",
        "modifié : aucun droit",
        "supprimé",
    ]


@pytest.mark.anyio
async def test_deux_creations_du_meme_nom_ensemble(scene: Scene) -> None:
    await asyncio.to_thread(scene.inscrire, CHEF, role=ADMINISTRATEUR)
    reglages = replace(scene.reglages, developpement=True)
    api = socle(reglages)
    origine = "https://acme.exemple.ci"
    async with (
        ouverte(scene.adresses.application) as base,
        AsyncClient(
            transport=ASGITransport(assembler(api, reglages)),
            base_url=origine,
            headers={"origin": origine},
        ) as visite,
    ):
        api.state.base = base
        await visite.post("/api/session", json={"email": CHEF, "mot_de_passe": MOT_DE_PASSE})
        reponses = await asyncio.gather(
            *(visite.post("/api/roles", json={"nom": "Comptable", "droits": []}) for _ in range(4))
        )
    assert sorted(r.status_code for r in reponses) == [201, 409, 409, 409]
