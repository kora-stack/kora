"""Gestion des rôles par l'API, sur un vrai PostgreSQL."""

import asyncio
import logging
from collections.abc import Callable, Collection, Iterator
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

from app.audit.droits import LIRE as LIRE_LE_JOURNAL
from app.base.audit import Trace
from app.base.connexion import Base
from app.comptes import roles
from app.comptes.acces import droit
from app.comptes.droits import GERER_LES_COMPTES, GERER_LES_ROLES
from app.droits.catalogue import Droit, declarer
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, ROLES, DroitDuRole
from app.erreurs import ProblemeError
from app.principal import assembler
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
        [Droit(LIRE, "Voir les factures", lecture=True), Droit(REGLER, "Régler", membre=True)],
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
    assert [m["titre"] for m in modules] == ["Utilisateurs", "Journal", "Factures", "Autres"]
    assert modules[2]["droits"][0] == {
        "nom": LIRE,
        "phrase": "Voir les factures",
        "sensible": False,
        "permis": True,
    }
    assert all(d["sensible"] for m in modules[:2] for d in m["droits"])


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
        "comptes": 0,
        "modifiable": True,
    }
    assert liste(chef)["Administrateur"]["comptes"] == 1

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
            LIRE_LE_JOURNAL: False,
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
    lectures = [("GET", "/api/roles"), ("GET", "/api/droits")]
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

    async def echouer(session: AsyncSession, role: UUID, droits: Collection[str]) -> None:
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
