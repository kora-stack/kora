"""Gestion des utilisateurs par l'API, sur un vrai PostgreSQL."""

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.alertes import VOIR
from app.audit.droits import LIRE as LIRE_LE_JOURNAL
from app.base.connexion import Base
from app.base.portees import EQUIPE, SIENNES, Limites, Portee
from app.comptes import administration, double, gestion, limites
from app.comptes.administration import Auteur
from app.comptes.droits import GERER_LES_COMPTES, GERER_LES_EQUIPES, GERER_LES_ROLES
from app.comptes.modeles import Compte, Echecs, RoleDuCompte
from app.droits.catalogue import Catalogue, Droit, declarer
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, VersionDesDroits
from app.droits.politique import composer
from app.installable.droits import REGLER as ICONE
from app.personnes.droits import CHERCHER, EFFACER
from app.principal import assembler
from app.travaux.droits import SUIVRE
from tests.donnees import Horloge, creer_role, ouverte, socle
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter

CHEF = "chef@exemple.ci"
KOFFI = "koffi@exemple.ci"
ADRESSE = "/api/utilisateurs"


@pytest.fixture
def chef(scene: Scene, horloge: Horloge) -> Iterator[TestClient]:
    """Connecte un administrateur chez « acme », sans double authentification exigée.

    Args:
        scene: L'application.
        horloge: L'heure, arrêtée avant la connexion.

    Yields:
        Son navigateur.
    """
    del horloge
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite, CHEF)
        yield visite


def creer(
    scene: Scene,
    nom: str,
    *droits: str,
    client: UUID | None = None,
    limites: Limites | None = None,
) -> str:
    """Crée un rôle chez un client.

    Args:
        scene: L'application.
        nom: Nom du rôle.
        *droits: Ses droits.
        client: Le client, « acme » par défaut.
        limites: Portée de ceux qui ne valent pas pour tous les éléments.

    Returns:
        La clé du rôle.
    """
    return scene.faire(
        lambda base: creer_role(base, client or scene.acme, nom, *droits, limites=limites)
    )


def relire(scene: Scene, compte: Compte) -> Compte:
    """Relit un compte dans la base.

    Args:
        scene: L'application.
        compte: Le compte.

    Returns:
        Le compte, tel qu'il est maintenant.
    """

    async def lire(base: Base) -> Compte:
        """Lit le compte.

        Args:
            base: La base ouverte.

        Returns:
            Le compte.
        """
        async with base.session(compte.tenant_id) as session:
            return await session.get_one(Compte, (compte.tenant_id, compte.id))

    return scene.faire(lire)


def liste(visite: TestClient, recherche: str = "") -> dict[str, dict[str, Any]]:
    """Demande la liste des utilisateurs.

    Args:
        visite: Navigateur d'une personne qui en a le droit.
        recherche: Ce qui est cherché.

    Returns:
        Les utilisateurs, par adresse e-mail.
    """
    reponse = visite.get(ADRESSE, params={"recherche": recherche})
    assert reponse.status_code == 200, reponse.text
    return {u["email"]: u for u in reponse.json()["elements"]}


def gestes(compte: UUID) -> list[tuple[str, str, object]]:
    """Donne tous les gestes possibles sur un compte.

    Args:
        compte: Le compte.

    Returns:
        Méthode, adresse et corps de chacun.
    """
    return [
        ("PUT", f"{ADRESSE}/{compte}/roles", {"roles": [LECTEUR]}),
        ("PUT", f"{ADRESSE}/{compte}/actif", {"actif": False}),
        ("POST", f"{ADRESSE}/{compte}/lien", None),
        ("POST", f"{ADRESSE}/{compte}/depannage", None),
    ]


def employer(visite: TestClient, lien: dict[str, str]) -> Response:
    """Choisit un mot de passe avec un lien.

    Args:
        visite: Navigateur de la personne.
        lien: Lien rendu par l'API.

    Returns:
        La réponse.
    """
    debut, _, jeton = lien["chemin"].partition("#")
    assert debut == "/activer/"
    return visite.post(
        "/api/liens/emploi", json={"jeton": jeton, "nom": "Koffi", "mot_de_passe": MOT_DE_PASSE}
    )


def test_inviter_une_personne_qui_entre_avec_son_role(
    scene: Scene, chef: TestClient, horloge: Horloge
) -> None:
    reponse = chef.post(ADRESSE, json={"email": " Koffi@Exemple.ci ", "roles": [MEMBRE]})
    assert reponse.status_code == 201
    lien = reponse.json()
    assert lien["email"] == KOFFI
    assert lien["expire_le"] == (horloge.heure + timedelta(hours=24)).isoformat().replace(
        "+00:00", "Z"
    )
    invite = liste(chef)[KOFFI]
    assert (invite["etat"], invite["nom"]) == ("invite", "")
    assert invite["roles"] == [{"cle": MEMBRE, "nom": "Membre"}]

    with scene.ouvrir(developpement=True) as visite:
        assert employer(visite, lien).json()["compte"]["roles"] == ["Membre"]
        refus = visite.get(ADRESSE)
        assert (refus.status_code, refus.json()["type"]) == (403, "kora:droit-necessaire")
        assert "« Voir les utilisateurs, en inviter et gérer leur accès »" in refus.json()["detail"]
        assert GERER_LES_COMPTES in refus.json()["detail"]
    assert liste(chef)[KOFFI]["etat"] == "actif"


def test_le_lien_part_aussi_par_e_mail(scene: Scene, chef: TestClient) -> None:
    """La page montre le même lien, au cas où le message n'arriverait pas.

    Celui de « Téléphone perdu » n'est que montré : la double authentification vient d'être retirée,
    et la messagerie de la personne suffirait à entrer.
    """
    invitation = chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]}).json()
    koffi = liste(chef)[KOFFI]["id"]
    refaite = chef.post(f"{ADRESSE}/{koffi}/lien").json()
    assert employer(chef, refaite).status_code == 200
    connecter(chef, CHEF)
    nouveau = chef.post(f"{ADRESSE}/{koffi}/lien").json()
    assert chef.post(f"{ADRESSE}/{koffi}/depannage").json()["envoye"] is False
    rendus = [invitation, refaite, nouveau]
    assert all(lien["envoye"] for lien in rendus)
    messages = scene.messages()
    assert [m.bouton and m.bouton.chemin for m in messages] == [lien["chemin"] for lien in rendus]
    assert {m.a for m in messages} == {KOFFI}
    assert all(m.jusqu_a is not None for m in messages)
    attendus = ("ouvert un accès", "ouvert un accès", "préparé un lien")
    for message, phrase in zip(messages, attendus, strict=True):
        assert f"{CHEF.partition('@')[0]} vous a {phrase}" in message.texte


def test_sans_domaine_le_lien_reste_a_envoyer(scene: Scene, horloge: Horloge) -> None:
    """Le bouton du message ne saurait pas où mener."""
    del horloge
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with scene.ouvrir(developpement=True, adresse=None) as visite:
        connecter(visite, CHEF)
        rendu = visite.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]})
    assert (rendu.status_code, rendu.json()["envoye"]) == (201, False)
    assert scene.messages() == []


def test_l_invitation_se_refait_et_les_refus_le_disent(scene: Scene, chef: TestClient) -> None:
    premier = chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]}).json()
    second = chef.post(ADRESSE, json={"email": KOFFI, "roles": [LECTEUR]}).json()
    assert liste(chef)[KOFFI]["roles"] == [{"cle": LECTEUR, "nom": "Lecteur"}]
    with scene.ouvrir() as visite:
        assert employer(visite, premier).status_code == 404
        assert employer(visite, second).status_code == 200

    deja = chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]})
    assert deja.status_code == 409
    assert "nouveau lien" in deja.json()["detail"]
    assert "kora-wrapper" not in deja.text

    chef.put(f"{ADRESSE}/{liste(chef)[KOFFI]['id']}/actif", json={"actif": False})
    parti = chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]})
    assert parti.status_code == 409
    assert "réactivez" in parti.json()["detail"]


@pytest.mark.parametrize(
    ("envoye", "champ"),
    [
        ({"email": "koffi", "roles": [MEMBRE]}, "body.email"),
        ({"email": "kof\0fi@exemple.ci", "roles": [MEMBRE]}, "body.email"),
        ({"email": KOFFI, "roles": ["chef"]}, "body.roles"),
        ({"email": KOFFI, "roles": [str(uuid7())]}, "body.roles"),
    ],
    ids=["adresse", "caractère interdit", "rôle", "rôle supprimé"],
)
def test_une_invitation_incorrecte_nomme_le_champ(
    chef: TestClient, envoye: dict[str, str], champ: str
) -> None:
    refus = chef.post(ADRESSE, json=envoye)
    assert refus.status_code == 422
    assert [erreur["champ"] for erreur in refus.json()["erreurs"]] == [champ]


def test_sans_le_droit_rien_ne_se_fait(scene: Scene) -> None:
    koffi = scene.inscrire(KOFFI)
    for numero, role in enumerate((MEMBRE, LECTEUR, creer(scene, "Rôles", GERER_LES_ROLES))):
        email = f"awa{numero}@exemple.ci"
        scene.inscrire(email, role=role)
        with scene.ouvrir(developpement=True) as visite:
            connecter(visite, email)
            demandes = [
                ("GET", ADRESSE, None),
                ("GET", f"{ADRESSE}/roles", None),
                ("POST", ADRESSE, {"email": "x@exemple.ci", "roles": [LECTEUR]}),
                *gestes(koffi.id),
            ]
            for methode, adresse, corps in demandes:
                refus = visite.request(methode, adresse, json=corps)
                assert (refus.status_code, refus.json()["type"]) == (403, "kora:droit-necessaire")
    with scene.ouvrir() as inconnu:
        assert inconnu.get(ADRESSE).status_code == 401
    apres = relire(scene, koffi)
    assert (apres.roles, apres.actif) == ([MEMBRE], True)


def test_un_gestionnaire_doit_proteger_son_compte(scene: Scene) -> None:
    # La règle suit le droit, pas le nom du rôle.
    scene.inscrire(role=creer(scene, "Accueil", GERER_LES_COMPTES))
    with scene.ouvrir() as visite:
        assert connecter(visite).json()["manque"] == "protection"
        assert visite.get(ADRESSE).json()["type"] == "kora:protection-necessaire"
        assert visite.delete("/api/compte/double-authentification").status_code == 403


def test_chaque_geste_redemande_le_mot_de_passe(
    scene: Scene, chef: TestClient, horloge: Horloge
) -> None:
    koffi = scene.inscrire(KOFFI)
    horloge.avancer(timedelta(minutes=16))
    invitation = ("POST", ADRESSE, {"email": "x@exemple.ci", "roles": [LECTEUR]})
    for methode, adresse, corps in [invitation, *gestes(koffi.id)]:
        refus = chef.request(methode, adresse, json=corps)
        assert (refus.status_code, refus.json()["type"]) == (403, "kora:preuve-necessaire")
    # Lire ne le demande pas.
    assert KOFFI in liste(chef)


def test_changer_de_role_vaut_tout_de_suite(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    accueil = creer(scene, "Accueil", GERER_LES_COMPTES)
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite, KOFFI)
        assert visite.get(ADRESSE).status_code == 403
        reponse = chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [accueil]})
        assert reponse.status_code == 204
        assert [r["nom"] for r in liste(visite)[KOFFI]["roles"]] == ["Accueil"]
        assert visite.get("/api/session").json()["compte"]["droits"] == [GERER_LES_COMPTES]
        chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [MEMBRE]})
        assert visite.get(ADRESSE).status_code == 403


def test_desactiver_deconnecte_et_reactiver_rend_l_acces(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    with scene.ouvrir() as visite:
        connecter(visite, KOFFI)
        lien = chef.post(f"{ADRESSE}/{koffi.id}/lien").json()
        assert chef.put(f"{ADRESSE}/{koffi.id}/actif", json={"actif": False}).status_code == 204
        assert visite.get("/api/essai").status_code == 401
        assert connecter(visite, KOFFI).status_code == 401
        assert employer(visite, lien).status_code == 404
        assert liste(chef)[KOFFI]["etat"] == "desactive"
        for geste in ("lien", "depannage"):
            assert chef.post(f"{ADRESSE}/{koffi.id}/{geste}").status_code == 409

        chef.put(f"{ADRESSE}/{koffi.id}/actif", json={"actif": True})
        # Le lien d'avant ne revient pas ; le mot de passe, si.
        assert employer(visite, lien).status_code == 404
        assert connecter(visite, KOFFI).status_code == 200


def proteger_directement(scene: Scene, compte: Compte) -> None:
    """Active la double authentification d'un compte, sans téléphone.

    Args:
        scene: L'application.
        compte: Le compte.
    """

    async def activer(base: Base) -> None:
        """Écrit un secret et des codes.

        Args:
            base: La base ouverte.
        """
        async with base.session(compte.tenant_id) as session:
            lu = await session.get_one(Compte, (compte.tenant_id, compte.id))
            lu.secret_du_code = b"secret"
            await double.refaire_les_codes(session, compte.id)

    scene.faire(activer)


def test_un_nouveau_lien_garde_la_double_authentification(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    proteger_directement(scene, koffi)

    lien = chef.post(f"{ADRESSE}/{koffi.id}/lien").json()

    with scene.ouvrir() as visite:
        # L'ancien mot de passe marche tant que le lien n'a pas servi.
        assert connecter(visite, KOFFI).json()["manque"] == "code"
        assert employer(visite, lien).json()["manque"] == "code"
    assert liste(chef)[KOFFI]["double_active"]


def test_depanner_remet_tout_a_zero(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    with scene.ouvrir() as visite:
        connecter(visite, KOFFI)
        proteger_directement(scene, koffi)
        lien = chef.post(f"{ADRESSE}/{koffi.id}/depannage").json()

        assert visite.get("/api/essai").status_code == 401
        assert connecter(visite, KOFFI).status_code == 401
        apres = liste(chef)[KOFFI]
        assert (apres["etat"], apres["double_active"]) == ("invite", False)
        assert employer(visite, lien).json()["manque"] == "rien"


def test_un_compte_bloque_se_voit_et_un_lien_le_debloque(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)

    async def bloquer(base: Base) -> None:
        """Compte un échec, puis en écrit cent.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await limites.compter(session, KOFFI, "192.0.2.1")
            await session.execute(
                sa.update(Echecs).where(Echecs.sorte == "compte").values(nombre=100)
            )

    scene.faire(bloquer)
    etats = liste(chef)
    assert (etats[KOFFI]["etat"], etats[CHEF]["etat"]) == ("bloque", "actif")
    chef.post(f"{ADRESSE}/{koffi.id}/lien")
    assert liste(chef)[KOFFI]["etat"] == "actif"


def test_on_n_agit_pas_sur_plus_puissant_que_soi(scene: Scene, chef: TestClient) -> None:
    accueil = creer(scene, "Accueil", GERER_LES_COMPTES)
    scene.inscrire(role=accueil)
    directeur = scene.inscrire("directeur@exemple.ci", role=ADMINISTRATEUR)
    chef.post(ADRESSE, json={"email": "futur@exemple.ci", "roles": [ADMINISTRATEUR]})
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite)
        vus = liste(visite)
        assert not vus["directeur@exemple.ci"]["modifiable"]
        assert vus[EMAIL]["modifiable"]
        assert [r["cle"] for r in visite.get(f"{ADRESSE}/roles").json()] == [
            MEMBRE,
            LECTEUR,
            accueil,
        ]
        for methode, adresse, corps in gestes(directeur.id):
            refus = visite.request(methode, adresse, json=corps)
            assert refus.status_code == 403, adresse
            assert "que vous n'avez pas" in refus.json()["detail"]
        # Refaire l'invitation d'un administrateur donnerait son lien.
        for role in (ADMINISTRATEUR, MEMBRE):
            refait = visite.post(ADRESSE, json={"email": "futur@exemple.ci", "roles": [role]})
            assert refait.status_code == 403
        moi = vus[EMAIL]["id"]
        promu = visite.put(f"{ADRESSE}/{moi}/roles", json={"roles": [ADMINISTRATEUR]})
        assert promu.status_code == 403
    apres = relire(scene, directeur)
    assert (apres.roles, apres.actif, apres.mot_de_passe is None) == ([ADMINISTRATEUR], True, False)
    assert [r["cle"] for r in liste(chef)["futur@exemple.ci"]["roles"]] == [ADMINISTRATEUR]


@pytest.mark.parametrize("portee", [SIENNES, EQUIPE])
def test_un_lien_ne_fait_pas_voir_ce_que_la_portee_cache(
    scene: Scene, chef: TestClient, portee: Portee
) -> None:
    # Les mêmes droits, avec les mêmes mots, mais pas les mêmes éléments.
    voir = creer(scene, "Voir", "essai.lire", limites={"essai.lire": portee})
    tout_voir = creer(scene, "Tout voir", "essai.lire")
    gestion = creer(scene, "Accueil", GERER_LES_COMPTES)
    awa = scene.inscrire(role=[gestion, voir])
    koffi = scene.inscrire(KOFFI, role=voir)
    invitation = {"email": "mariam@exemple.ci", "roles": [voir]}

    def brancher(api: FastAPI) -> None:
        """Ajoute un droit dont la portée se règle.

        Args:
            api: L'API.
        """
        declarer(api, "Essai", [Droit("essai.lire", "Voir l'essai", portee=True)])

    with scene.ouvrir(ajouter=brancher, developpement=True) as visite:
        connecter(visite)
        for geste in ("lien", "depannage"):
            refus = visite.post(f"{ADRESSE}/{koffi.id}/{geste}")
            assert refus.status_code == 403, refus.text
            assert "à la place de cette personne" in refus.json()["detail"]
        # Une personne qui n'est jamais entrée n'a rien ajouté.
        assert visite.post(ADRESSE, json=invitation).status_code == 201
        assert visite.post(ADRESSE, json=invitation).status_code == 201
        # Qui voit tout n'apprend rien.
        change = chef.put(f"{ADRESSE}/{awa.id}/roles", json={"roles": [gestion, tout_voir]})
        assert change.status_code == 204, change.text
        assert visite.post(f"{ADRESSE}/{koffi.id}/lien").status_code == 201
        assert visite.post(f"{ADRESSE}/{koffi.id}/depannage").status_code == 201


def test_les_droits_de_plusieurs_roles_s_ajoutent(scene: Scene, chef: TestClient) -> None:
    accueil = creer(scene, "Accueil", GERER_LES_COMPTES)
    audit = creer(scene, "Audit", LIRE_LE_JOURNAL)
    lien = chef.post(ADRESSE, json={"email": KOFFI, "roles": [accueil, MEMBRE, accueil]})
    assert lien.status_code == 201, lien.text
    koffi = liste(chef)[KOFFI]
    # Demandé deux fois, un rôle n'est donné qu'une.
    assert [r["nom"] for r in koffi["roles"]] == ["Accueil", "Membre"]
    with scene.ouvrir(developpement=True) as visite:
        compte = employer(visite, lien.json()).json()["compte"]
        assert compte["roles"] == ["Accueil", "Membre"]
        assert GERER_LES_COMPTES in compte["droits"]
        assert visite.get("/api/journal").status_code == 403

        change = chef.put(f"{ADRESSE}/{koffi['id']}/roles", json={"roles": [MEMBRE, audit]})
        assert change.status_code == 204, change.text

        # Dès la demande suivante : un rôle reçu ouvre, un rôle retiré ferme.
        assert visite.get("/api/journal").status_code == 200
        assert visite.get(ADRESSE).status_code == 403
    assert [r["nom"] for r in liste(chef)[KOFFI]["roles"]] == ["Membre", "Audit"]


def test_un_role_donne_par_un_collegue_ne_se_perd_pas(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    caisse = creer(scene, "Caisse")
    adresse = f"{ADRESSE}/{koffi.id}/roles"
    # Mariam ajoute « Caisse ». Awa, dont la page date d'avant, ajoute « Lecteur ».
    chef.put(adresse, json={"roles": [MEMBRE, caisse], "avant": [MEMBRE]})
    refus = chef.put(adresse, json={"roles": [MEMBRE, LECTEUR], "avant": [MEMBRE]})
    assert refus.status_code == 409
    assert "vient de changer" in refus.json()["detail"]
    assert relire(scene, koffi).roles == [MEMBRE, caisse]
    # Déjà fait : recommencer après une coupure du réseau ne se plaint pas. L'ordre ne compte pas.
    assert chef.put(adresse, json={"roles": [caisse, MEMBRE], "avant": []}).status_code == 204
    voulu = {"roles": [MEMBRE, caisse, LECTEUR], "avant": [caisse, MEMBRE]}
    assert chef.put(adresse, json=voulu).status_code == 204
    assert relire(scene, koffi).roles == [MEMBRE, caisse, LECTEUR]


def test_un_second_role_sensible_exige_la_double_authentification(
    scene: Scene, chef: TestClient
) -> None:
    koffi = scene.inscrire(KOFFI)
    accueil = creer(scene, "Accueil", GERER_LES_COMPTES)
    with scene.ouvrir() as visite:
        assert connecter(visite, KOFFI).json()["manque"] == "rien"
        chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [MEMBRE, accueil]})
        # Dès la demande suivante, sans se reconnecter.
        assert visite.get("/api/session").json()["manque"] == "protection"
        assert visite.get(ADRESSE).json()["type"] == "kora:protection-necessaire"


def test_un_compte_garde_au_moins_un_role(scene: Scene, chef: TestClient) -> None:
    koffi = scene.inscrire(KOFFI)
    assert chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": []}).status_code == 422
    assert chef.post(ADRESSE, json={"email": "x@exemple.ci", "roles": []}).status_code == 422
    # Un seul rôle inconnu, et aucun n'est donné.
    refus = chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [LECTEUR, str(uuid7())]})
    assert refus.status_code == 422
    assert relire(scene, koffi).roles == [MEMBRE]


def test_un_seul_role_trop_puissant_suffit_a_refuser(scene: Scene) -> None:
    accueil = creer(scene, "Accueil", GERER_LES_COMPTES)
    scene.inscrire(role=[accueil, MEMBRE])
    koffi = scene.inscrire(KOFFI)
    chef_aussi = scene.inscrire("chef2@exemple.ci", role=[MEMBRE, ADMINISTRATEUR])
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite)
        promu = visite.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [MEMBRE, ADMINISTRATEUR]})
        assert promu.status_code == 403
        assert "« Administrateur »" in promu.json()["detail"]
        retire = visite.put(f"{ADRESSE}/{chef_aussi.id}/roles", json={"roles": [MEMBRE]})
        assert retire.status_code == 403
    assert relire(scene, koffi).roles == [MEMBRE]


def test_l_administrateur_a_plusieurs_roles_reste_le_dernier(
    scene: Scene, chef: TestClient
) -> None:
    moi = liste(chef)[CHEF]["id"]
    ajout = chef.put(f"{ADRESSE}/{moi}/roles", json={"roles": [LECTEUR, ADMINISTRATEUR]})
    assert ajout.status_code == 204
    assert chef.put(f"{ADRESSE}/{moi}/roles", json={"roles": [LECTEUR]}).status_code == 409
    scene.inscrire("autre@exemple.ci", role=[MEMBRE, ADMINISTRATEUR])
    assert chef.put(f"{ADRESSE}/{moi}/roles", json={"roles": [LECTEUR]}).status_code == 204


def test_le_dernier_administrateur_reste(scene: Scene, chef: TestClient) -> None:
    moi = liste(chef)[CHEF]["id"]
    # Un administrateur invité ou désactivé ne peut pas prendre le relais.
    chef.post(ADRESSE, json={"email": "futur@exemple.ci", "roles": [ADMINISTRATEUR]})
    absent = scene.inscrire("absent@exemple.ci", role=ADMINISTRATEUR)
    assert chef.put(f"{ADRESSE}/{absent.id}/actif", json={"actif": False}).status_code == 204
    refus = chef.put(f"{ADRESSE}/{moi}/roles", json={"roles": [MEMBRE]})
    assert refus.status_code == 409
    assert "dernier administrateur" in refus.json()["detail"]
    # Qui a tous les droits sans être administrateur ne le retire pas non plus.
    tout = creer(
        scene,
        "Tout",
        GERER_LES_COMPTES,
        GERER_LES_ROLES,
        GERER_LES_EQUIPES,
        LIRE_LE_JOURNAL,
        CHERCHER,
        EFFACER,
        SUIVRE,
        ICONE,
        VOIR,
    )
    scene.inscrire(role=tout)
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite)
        assert visite.put(f"{ADRESSE}/{moi}/actif", json={"actif": False}).status_code == 409

    chef.put(f"{ADRESSE}/{absent.id}/actif", json={"actif": True})
    assert chef.put(f"{ADRESSE}/{moi}/roles", json={"roles": [MEMBRE]}).status_code == 204
    assert chef.get(ADRESSE).status_code == 403


def test_on_ne_se_coupe_pas_l_acces_soi_meme(scene: Scene, chef: TestClient) -> None:
    scene.inscrire("autre@exemple.ci", role=ADMINISTRATEUR)
    moi = liste(chef)[CHEF]
    assert moi["moi"]
    assert chef.put(f"{ADRESSE}/{moi['id']}/actif", json={"actif": False}).status_code == 409
    depannage = chef.post(f"{ADRESSE}/{moi['id']}/depannage")
    assert depannage.status_code == 409
    assert "Mon compte" in depannage.json()["detail"]
    assert chef.get(ADRESSE).status_code == 200


def test_un_autre_client_n_existe_pas(scene: Scene, chef: TestClient) -> None:
    ailleurs = scene.inscrire(KOFFI, client=scene.globex)
    role = creer(scene, "Ailleurs", client=scene.globex)
    for compte in (ailleurs.id, uuid7()):
        for methode, adresse, corps in gestes(compte):
            assert chef.request(methode, adresse, json=corps).status_code == 404
    assert KOFFI not in liste(chef)
    assert role not in [r["cle"] for r in chef.get(f"{ADRESSE}/roles").json()]
    assert chef.post(ADRESSE, json={"email": KOFFI, "roles": [role]}).status_code == 422
    # La même adresse s'invite ici : ce sont deux comptes.
    assert chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]}).status_code == 201


def test_chercher_un_utilisateur(scene: Scene, chef: TestClient) -> None:
    async def remplir(base: Base) -> None:
        """Ajoute cent comptes d'un coup.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            for numero in range(100):
                id = uuid7()
                session.add(Compte(id=id, email=f"n{numero:03}@exemple.ci", cree_le=sa.func.now()))
                session.add(RoleDuCompte(compte_id=id, role=MEMBRE))

    scene.faire(remplir)
    scene.inscrire("zoe_a@exemple.ci")
    scene.inscrire("zoexa@exemple.ci")

    premiere = chef.get(ADRESSE).json()
    assert (premiere["total"], premiere["pages"], len(premiere["elements"])) == (103, 3, 50)
    # Personne ne manque, ni ne paraît deux fois.
    vues = [
        u["email"]
        for page in range(1, 7)
        for u in chef.get(ADRESSE, params={"page": page, "nombre": 20}).json()["elements"]
    ]
    assert len(vues) == len(set(vues)) == 103
    assert chef.get(ADRESSE, params={"page": 7, "nombre": 20}).json()["elements"] == []
    for faux in ({"page": 0}, {"nombre": 0}, {"nombre": 101}):
        assert chef.get(ADRESSE, params=faux).status_code == 422
    assert set(liste(chef, " ZOE ")) == {"zoe_a@exemple.ci", "zoexa@exemple.ci"}
    # « _ » et « % » ne sont que des caractères.
    assert set(liste(chef, "zoe_a")) == {"zoe_a@exemple.ci"}
    assert liste(chef, "%") == {}
    assert liste(chef, "introuvable") == {}
    # Sans accents, et les mots dans n'importe quel ordre.
    scene.inscrire("therese@exemple.ci", nom="Thérèse Koné")
    assert set(liste(chef, "kone THERESE")) == {"therese@exemple.ci"}


def test_le_journal_dit_qui_a_fait_quoi_sans_jeton(
    scene: Scene, chef: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    koffi = scene.inscrire(KOFFI)
    moi = liste(chef)[CHEF]["id"]
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app"):
        jetons = [
            chef.post(ADRESSE, json={"email": "x@exemple.ci", "roles": [MEMBRE]}).json(),
            chef.post(f"{ADRESSE}/{koffi.id}/lien").json(),
            chef.post(f"{ADRESSE}/{koffi.id}/depannage").json(),
        ]
        chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [LECTEUR]})
        chef.put(f"{ADRESSE}/{koffi.id}/actif", json={"actif": False})
        # Sans changement, rien à dire.
        chef.put(f"{ADRESSE}/{koffi.id}/actif", json={"actif": False})
        chef.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [LECTEUR]})
    lignes = [ligne.getMessage() for ligne in caplog.records if ligne.name == "app"]
    assert len(lignes) == 5
    assert all(ligne.startswith(f"Compte {moi}, client {scene.acme} : ") for ligne in lignes)
    assert all(f"compte {koffi.id}" in ligne for ligne in lignes[1:])
    assert "« Membre » remplacés par « Lecteur »" in lignes[3]
    for lien in jetons:
        assert lien["chemin"].partition("#")[2] not in caplog.text
    assert "exemple.ci" not in "\n".join(lignes)


@pytest.mark.anyio
async def test_deux_administrateurs_qui_se_retirent_le_role_ensemble(scene: Scene) -> None:
    reglages = replace(scene.reglages, developpement=True)
    comptes: list[Compte] = []
    for email in (EMAIL, KOFFI):
        comptes.append(await asyncio.to_thread(scene.inscrire, email, role=ADMINISTRATEUR))
    api = socle(reglages)
    entree = ASGITransport(assembler(api, reglages))
    async with ouverte(scene.adresses.application) as base:
        api.state.base = base
        origine = "https://acme.exemple.ci"
        for _ in range(3):
            async with (
                AsyncClient(transport=entree, base_url=origine, headers={"origin": origine}) as a,
                AsyncClient(transport=entree, base_url=origine, headers={"origin": origine}) as b,
            ):
                for visite, email in ((a, EMAIL), (b, KOFFI)):
                    recu = {"email": email, "mot_de_passe": MOT_DE_PASSE}
                    assert (await visite.post("/api/session", json=recu)).status_code == 200
                reponses = await asyncio.gather(
                    a.put(f"{ADRESSE}/{comptes[1].id}/roles", json={"roles": [MEMBRE]}),
                    b.put(f"{ADRESSE}/{comptes[0].id}/roles", json={"roles": [MEMBRE]}),
                )
            # Le second a perdu le droit entre-temps.
            assert sorted(r.status_code for r in reponses) == [204, 403]
            async with base.session(scene.acme) as session:
                relus = (await session.scalars(sa.select(Compte))).all()
                assert sorted(relu.roles for relu in relus) == [[ADMINISTRATEUR], [MEMBRE]]
                await session.execute(sa.update(RoleDuCompte).values(role=ADMINISTRATEUR))


@pytest.mark.anyio
async def test_un_auteur_desactive_pendant_sa_demande(scene: Scene) -> None:
    moi = await asyncio.to_thread(scene.inscrire, role=ADMINISTRATEUR)
    koffi = await asyncio.to_thread(scene.inscrire, KOFFI)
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
        await visite.post("/api/session", json={"email": EMAIL, "mot_de_passe": MOT_DE_PASSE})
        async with base.session(scene.acme) as session, asyncio.TaskGroup() as groupe:
            session.add(VersionDesDroits(version=1))
            await session.flush()
            demande = groupe.create_task(
                visite.put(f"{ADRESSE}/{koffi.id}/roles", json={"roles": [LECTEUR]})
            )
            # La demande a passé le contrôle de la route, et attend notre travail.
            async with asyncio.timeout(10):
                while not await session.scalar(
                    sa.text("select count(*) from pg_locks where not granted")
                ):
                    await session.execute(sa.text("select pg_sleep(0.02)"))
            await session.execute(sa.update(Compte).where(Compte.id == moi.id).values(actif=False))
            await session.commit()
        assert demande.result().status_code == 401
        async with base.session(scene.acme) as session:
            assert (await session.get_one(Compte, (scene.acme, koffi.id))).roles == [MEMBRE]


def test_la_liste_supporte_un_role_cree_au_meme_instant(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    lister = administration.lister

    async def lister_apres_un_autre(
        session: AsyncSession, recherche: str, nombre: int, page: int
    ) -> tuple[int, list[Compte]]:
        """Crée un rôle et le donne, une fois les règles lues, puis liste.

        Args:
            session: Session de la base.
            recherche: Ce qui est cherché.
            nombre: Nombre de comptes d'une page.
            page: Numéro de la page.

        Returns:
            Ce que « lister » rend.
        """
        neuf = await asyncio.to_thread(creer, scene, "Tout neuf", GERER_LES_COMPTES)
        await asyncio.to_thread(scene.inscrire, KOFFI, role=neuf)
        return await lister(session, recherche, nombre, page)

    monkeypatch.setattr(administration, "lister", lister_apres_un_autre)
    assert [r["nom"] for r in liste(chef)[KOFFI]["roles"]] == ["Tout neuf"]


def test_l_invitation_refaite_voit_le_mot_de_passe_choisi_au_meme_instant(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    lien = chef.post(ADRESSE, json={"email": KOFFI, "roles": [MEMBRE]}).json()
    inviter = gestion.inviter

    async def inviter_trop_tard(session: AsyncSession, email: str, roles: list[str]) -> Any:  # noqa: ANN401
        """Laisse la personne employer son lien juste avant l'invitation.

        Args:
            session: Session de la base, où son compte est déjà lu.
            email: Adresse invitée.
            roles: Rôles donnés.

        Returns:
            Ce que « inviter » rend.
        """

        def employer_le_lien() -> None:
            """Choisit le mot de passe, dans un autre navigateur."""
            with scene.ouvrir() as visite:
                assert employer(visite, lien).status_code == 200

        await asyncio.to_thread(employer_le_lien)
        return await inviter(session, email, roles)

    monkeypatch.setattr(gestion, "inviter", inviter_trop_tard)
    refus = chef.post(ADRESSE, json={"email": KOFFI, "roles": [LECTEUR]})
    assert refus.status_code == 409, refus.text
    assert [r["cle"] for r in liste(chef)[KOFFI]["roles"]] == [MEMBRE]


def test_une_recherche_avec_un_caractere_interdit_est_refusee(chef: TestClient) -> None:
    refus = chef.get(ADRESSE, params={"recherche": "a\0b"})
    assert (refus.status_code, refus.json()["erreurs"][0]["champ"]) == (422, "query.recherche")


@pytest.mark.anyio
async def test_le_journal_ne_dit_que_ce_qui_est_enregistre(
    scene: Scene, caplog: pytest.LogCaptureFixture
) -> None:
    compte = await asyncio.to_thread(scene.inscrire, role=ADMINISTRATEUR)
    droits = composer(Catalogue(), scene.acme, 0, [])
    caplog.set_level(logging.INFO, logger="app")
    async with ouverte(scene.adresses.application) as base:
        for fait, fin in (("geste perdu", "rollback"), ("geste gardé", "commit")):
            async with base.session(scene.acme) as session:
                await session.execute(sa.select(1))
                Auteur(session, compte, droits).noter(fait)
                assert fait not in caplog.text
                await getattr(session, fin)()
    assert "geste perdu" not in caplog.text
    assert caplog.text.count("geste gardé") == 1
