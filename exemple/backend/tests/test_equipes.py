"""Gestion des équipes par l'API, sur un vrai PostgreSQL."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from uuid import uuid7

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.base.connexion import Base
from app.comptes.droits import GERER_LES_COMPTES, GERER_LES_EQUIPES
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, Equipe, MembreDeLEquipe
from app.principal import assembler
from tests.donnees import Horloge, creer_role, navigateur, socle
from tests.scene import Scene, connecter

CHEF = "chef@exemple.ci"


def ouvrir(scene: Scene) -> TestClient:
    """Ouvre un navigateur chez « acme », sans double authentification.

    Args:
        scene: L'application.

    Returns:
        Le navigateur, à employer avec « with ».
    """
    reglages = replace(scene.reglages, developpement=True)
    return navigateur(assembler(socle(reglages), reglages), "acme.exemple.ci", "https")


@pytest.fixture
def chef(scene: Scene, horloge: Horloge) -> Iterator[TestClient]:
    """Connecte un administrateur chez « acme ».

    Args:
        scene: L'application.
        horloge: L'heure, arrêtée avant la connexion.

    Yields:
        Son navigateur.
    """
    del horloge
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    with ouvrir(scene) as visite:
        connecter(visite, CHEF)
        yield visite


def creer(visite: TestClient, nom: str) -> str:
    """Crée une équipe.

    Args:
        visite: Navigateur d'une personne qui en a le droit.
        nom: Son nom.

    Returns:
        L'adresse de l'équipe dans l'API.
    """
    cree = visite.post("/api/equipes", json={"nom": nom})
    assert cree.status_code == 201, cree.text
    return f"/api/equipes/{cree.json()['id']}"


def noms(visite: TestClient, adresse: str) -> list[str]:
    """Donne les noms d'une liste de personnes ou d'équipes.

    Args:
        visite: Navigateur d'une personne qui en a le droit.
        adresse: Adresse de la liste.

    Returns:
        Les noms, dans l'ordre.
    """
    return [element["nom"] for element in visite.get(adresse).json()["elements"]]


def test_creer_renommer_et_supprimer_une_equipe(chef: TestClient) -> None:
    creer(chef, "Korhogo")
    bouake = creer(chef, "  Bouaké ")
    creer(chef, "abidjan")
    assert noms(chef, "/api/equipes") == ["abidjan", "Bouaké", "Korhogo"]
    page = chef.get("/api/equipes", params={"nombre": 2, "page": 2}).json()
    assert (page["total"], page["pages"], len(page["elements"])) == (3, 2, 1)
    assert noms(chef, "/api/equipes?recherche=OUA") == ["Bouaké"]
    assert noms(chef, "/api/equipes?recherche=bouake") == ["Bouaké"]

    assert chef.put(bouake, json={"nom": "Bouaké nord"}).status_code == 204
    # Le même nom, écrit autrement, reste le sien.
    assert chef.put(bouake, json={"nom": "BOUAKÉ NORD"}).status_code == 204
    assert chef.delete(bouake).status_code == 204
    assert noms(chef, "/api/equipes") == ["abidjan", "Korhogo"]
    for refus in (chef.put(bouake, json={"nom": "X"}), chef.delete(bouake)):
        assert refus.status_code == 404


@pytest.mark.parametrize(
    ("nom", "code"),
    [("  ", 422), ("a" * 61, 422), ("Bou\u200baké", 422), ("BOUAKÉ", 409), ("Bouake\u0301", 409)],
    ids=["vide", "trop long", "invisible", "majuscules", "accent à part"],
)
def test_un_nom_d_equipe_refuse_dit_pourquoi(chef: TestClient, nom: str, code: int) -> None:
    creer(chef, "Bouaké")
    refus = chef.post("/api/equipes", json={"nom": nom})
    assert (refus.status_code, refus.json()["erreurs"][0]["champ"]) == (code, "body.nom")
    assert noms(chef, "/api/equipes") == ["Bouaké"]


def test_composer_une_equipe(scene: Scene, chef: TestClient) -> None:
    awa, koffi = (scene.inscrire(f"{nom.lower()}@exemple.ci", nom=nom) for nom in ("Awa", "Koffi"))
    adresse = creer(chef, "Bouaké")
    assert noms(chef, f"{adresse}/candidats?recherche=OFF") == ["Koffi"]
    assert noms(chef, f"{adresse}/candidats?recherche=awa@") == ["Awa"]
    assert noms(chef, f"{adresse}/candidats?recherche=koff%C3%AF") == ["Koffi"]
    reste = chef.get(f"{adresse}/candidats", params={"nombre": 2, "page": 2}).json()
    assert (reste["total"], len(reste["elements"])) == (3, 1)
    for compte in (koffi, awa, koffi):
        assert chef.put(f"{adresse}/membres/{compte.id}").status_code == 204
    assert noms(chef, f"{adresse}/membres") == ["Awa", "Koffi"]
    page = chef.get(f"{adresse}/membres", params={"nombre": 1}).json()
    assert (page["total"], page["pages"]) == (2, 2)
    [equipe] = chef.get("/api/equipes").json()["elements"]
    assert equipe["membres"] == 2
    assert not {"Awa", "Koffi"} & set(noms(chef, f"{adresse}/candidats"))

    for _ in range(2):
        assert chef.delete(f"{adresse}/membres/{koffi.id}").status_code == 204
    assert noms(chef, f"{adresse}/membres") == ["Awa"]
    # Une équipe se supprime avec des personnes dedans : elles gardent leur compte.
    assert chef.delete(adresse).status_code == 204
    assert "Awa" in noms(chef, "/api/utilisateurs")


def test_un_compte_desactive_reste_mais_n_entre_pas(scene: Scene, chef: TestClient) -> None:
    awa, koffi = (scene.inscrire(f"{nom.lower()}@exemple.ci", nom=nom) for nom in ("Awa", "Koffi"))
    adresse = creer(chef, "Bouaké")
    chef.put(f"{adresse}/membres/{awa.id}")
    for compte in (awa, koffi):
        chef.put(f"/api/utilisateurs/{compte.id}/actif", json={"actif": False})
    [membre] = chef.get(f"{adresse}/membres").json()["elements"]
    assert (membre["nom"], membre["actif"]) == ("Awa", False)
    assert "Koffi" not in noms(chef, f"{adresse}/candidats")
    refus = chef.put(f"{adresse}/membres/{koffi.id}")
    assert (refus.status_code, "désactivé" in refus.json()["detail"]) == (409, True)
    # Déjà dedans : il n'y a rien à faire, donc rien à refuser.
    assert chef.put(f"{adresse}/membres/{awa.id}").status_code == 204


def test_un_autre_client_garde_ses_equipes(scene: Scene, chef: TestClient) -> None:
    async def preparer(base: Base) -> str:
        """Ajoute une équipe chez un autre client.

        Args:
            base: La base ouverte.

        Returns:
            Son identifiant.
        """
        equipe = Equipe(nom="Bouaké")
        async with base.session(scene.globex) as session:
            session.add(equipe)
        return str(equipe.id)

    ailleurs = scene.faire(preparer)
    mienne = creer(chef, "Bouaké")
    etranger = scene.inscrire("kofi@globex.gh", client=scene.globex)
    awa = scene.inscrire("awa@exemple.ci")
    assert noms(chef, "/api/equipes") == ["Bouaké"]
    adresse = f"/api/equipes/{ailleurs}"
    refus = [
        chef.put(adresse, json={"nom": "X"}),
        chef.delete(adresse),
        chef.get(f"{adresse}/membres"),
        chef.get(f"{adresse}/candidats"),
        chef.put(f"{adresse}/membres/{awa.id}"),
        chef.delete(f"{adresse}/membres/{awa.id}"),
        chef.put(f"{mienne}/membres/{etranger.id}"),
        chef.put(f"{mienne}/membres/{uuid7()}"),
    ]
    assert [r.status_code for r in refus] == [404] * 8


def test_sans_le_droit_ou_sans_preuve_rien_ne_se_fait(
    scene: Scene, chef: TestClient, horloge: Horloge
) -> None:
    adresse = creer(chef, "Bouaké")
    awa = scene.inscrire("awa@exemple.ci")
    lectures = [
        ("GET", "/api/equipes"),
        ("GET", f"{adresse}/membres"),
        ("GET", f"{adresse}/candidats"),
    ]
    ecritures = [
        ("POST", "/api/equipes"),
        ("PUT", adresse),
        ("DELETE", adresse),
        ("PUT", f"{adresse}/membres/{awa.id}"),
        ("DELETE", f"{adresse}/membres/{awa.id}"),
    ]

    def demander(visite: TestClient, methode: str, chemin: str) -> str:
        """Fait une demande.

        Args:
            visite: Le navigateur.
            methode: La méthode HTTP.
            chemin: L'adresse.

        Returns:
            Le type du refus.
        """
        corps = {"nom": "X"} if chemin in ("/api/equipes", adresse) else None
        envoye = None if methode in ("GET", "DELETE") else corps
        return visite.request(methode, chemin, json=envoye).json()["type"]

    accueil = scene.faire(lambda base: creer_role(base, scene.acme, "Accueil", GERER_LES_COMPTES))
    for numero, role in enumerate((MEMBRE, LECTEUR, accueil)):
        scene.inscrire(f"p{numero}@exemple.ci", role=role)
        with ouvrir(scene) as visite:
            connecter(visite, f"p{numero}@exemple.ci")
            for demande in lectures + ecritures:
                assert demander(visite, *demande) == "kora:droit-necessaire"
    horloge.avancer(timedelta(minutes=16))
    for demande in ecritures:
        assert demander(chef, *demande) == "kora:preuve-necessaire"
    assert noms(chef, "/api/equipes") == ["Bouaké"]


def test_un_role_peut_ne_donner_que_les_equipes(scene: Scene) -> None:
    role = scene.faire(lambda base: creer_role(base, scene.acme, "Équipes", GERER_LES_EQUIPES))
    awa = scene.inscrire("awa@exemple.ci", role=role)
    with ouvrir(scene) as visite:
        connecter(visite, "awa@exemple.ci")
        adresse = creer(visite, "Bouaké")
        assert visite.put(f"{adresse}/membres/{awa.id}").status_code == 204
        assert visite.get("/api/utilisateurs").status_code == 403


def test_le_journal_nomme_l_equipe_et_la_personne(scene: Scene, chef: TestClient) -> None:
    awa = scene.inscrire("awa@exemple.ci", nom="Awa")
    adresse = creer(chef, "Bouaké")
    chef.put(f"{adresse}/membres/{awa.id}")
    chef.put(adresse, json={"nom": "Korhogo"})
    chef.delete(adresse)
    lignes = chef.get("/api/journal", params={"source": "membres_des_equipes"}).json()["elements"]
    assert [(li["geste"], li["nom"], li["fiche"]) for li in lignes] == [
        ("supprime", "Korhogo", "Awa"),
        ("ajoute", "Bouaké", "Awa"),
    ]


def test_supprimer_une_equipe_ne_laisse_personne_dedans(scene: Scene, chef: TestClient) -> None:
    awa = scene.inscrire("awa@exemple.ci")
    adresse = creer(chef, "Bouaké")
    chef.put(f"{adresse}/membres/{awa.id}")
    chef.delete(adresse)

    async def compter(base: Base) -> int:
        """Compte les personnes mises dans une équipe.

        Args:
            base: La base ouverte.

        Returns:
            Leur nombre.
        """
        async with base.session(scene.acme) as session:
            compte = sa.select(sa.func.count()).select_from(MembreDeLEquipe)
            return await session.scalar(compte) or 0

    assert scene.faire(compter) == 0
