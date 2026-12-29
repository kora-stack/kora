"""Personne de l'application désignée par un champ, sur un vrai PostgreSQL."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.base.connexion import Base
from app.base.liens import lire_les_noms, verifier
from app.comptes import personnes
from app.comptes.modeles import Compte
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.module import Module
from app.saisie import SaisieRefuseeError
from tests.scene import Scene, connecter

ADRESSE = "/api/personnes-a-choisir"
CHEF = "chef@exemple.ci"
DROITS = (
    Droit("voitures.lire", "Voir les voitures", lecture=True, membre=True),
    Droit("voitures.ajouter", "Ajouter des voitures", membre=True),
)
MODULES = (Module("Voitures", DROITS, APIRouter()),)
LIENS = {"mecanicien": personnes.LIEN}


class Voiture(BaseModel):
    """Une voiture, et la personne qui s'en charge.

    Attributes:
        mecanicien: La personne.
    """

    mecanicien: UUID | None


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Connecte un administrateur chez « acme ».

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Zoé Chef")
    with scene.ouvrir("acme", modules=MODULES, developpement=True) as visite:
        connecter(visite, CHEF)
        yield visite


def chercher(visite: TestClient, recherche: str = "", **page: int) -> dict[str, Any]:
    """Cherche des personnes.

    Args:
        visite: Navigateur d'une personne connectée.
        recherche: Ce qu'elle tape.
        **page: Page et nombre, si besoin.

    Returns:
        La réponse.
    """
    reponse = visite.get(ADRESSE, params={"recherche": recherche, **page})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def changer(scene: Scene, compte: Compte, **valeurs: object) -> None:
    """Change un compte.

    Args:
        scene: L'application.
        compte: Le compte.
        **valeurs: Ses nouvelles valeurs, comme « actif=False » pour un compte désactivé.
    """

    async def agir(base: Base) -> None:
        """Le change dans la base.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(sa.update(Compte).where(Compte.id == compte.id).values(**valeurs))

    scene.faire(agir)


def test_seules_les_personnes_qui_entrent_sont_proposees(scene: Scene, chef: TestClient) -> None:
    moussa = scene.inscrire("moussa@exemple.ci", nom="Moussa Koné")
    # Invitée, elle n'a pas encore donné son nom.
    changer(scene, scene.inscrire("invite@exemple.ci", choisi=False), nom="")
    changer(scene, scene.inscrire("parti@exemple.ci", nom="Moussa Koné Parti"), actif=False)
    scene.inscrire("ailleurs@exemple.ci", nom="Moussa Koné Ailleurs", client=scene.globex)
    trouvees = chercher(chef, "kone moussa")
    assert trouvees == {
        "total": 1,
        "pages": 1,
        "elements": [{"id": str(moussa.id), "nom": "Moussa Koné", "precision": None}],
    }
    assert [e["nom"] for e in chercher(chef)["elements"]] == ["Moussa Koné", "Zoé Chef"]
    # L'adresse n'est pas montrée : la chercher ne doit pas la faire deviner.
    assert chercher(chef, "exemple.ci")["total"] == 0
    assert [e["nom"] for e in chercher(chef, page=2, nombre=1)["elements"]] == ["Zoé Chef"]


def test_l_adresse_distingue_deux_personnes_du_meme_nom(scene: Scene, chef: TestClient) -> None:
    scene.inscrire("awa.1@exemple.ci", nom="Awa Koné")
    seconde = scene.inscrire("awa.2@exemple.ci", nom="awa kone")
    assert [e["precision"] for e in chercher(chef)["elements"]] == [
        "awa.1@exemple.ci",
        "awa.2@exemple.ci",
        None,
    ]
    # Une page qui n'en montre qu'une le dit aussi.
    assert chercher(chef, "awa", nombre=1)["elements"][0]["precision"] == "awa.1@exemple.ci"
    changer(scene, seconde, actif=False)
    assert [e["precision"] for e in chercher(chef)["elements"]] == [None, None]


def test_il_faut_pouvoir_ecrire_quelque_part(scene: Scene) -> None:
    scene.inscrire("lit@exemple.ci", role=LECTEUR)
    with scene.ouvrir("acme", modules=MODULES, developpement=True) as visite:
        assert visite.get(ADRESSE).status_code == 401
        connecter(visite, "lit@exemple.ci")
        reponse = visite.get(ADRESSE)
        assert reponse.status_code == 403
        assert "ajouter ou modifier" in reponse.json()["detail"]


def test_un_compte_desactive_garde_son_nom_et_sa_place(scene: Scene) -> None:
    moussa = scene.inscrire("moussa@exemple.ci", nom="Moussa", role=MEMBRE)
    awa = scene.inscrire("awa@exemple.ci", nom="Awa")
    ailleurs = scene.inscrire("ailleurs@exemple.ci", nom="Ailleurs", client=scene.globex)
    changer(scene, moussa, actif=False)

    async def agir(base: Base) -> None:
        """Nomme, choisit et cherche ces personnes.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            voitures = [Voiture(mecanicien=id) for id in (moussa.id, awa.id, None)]
            noms = await lire_les_noms(session, LIENS, voitures)
            assert [n["mecanicien"] for n in noms] == ["Moussa (compte désactivé)", "Awa", None]
            assert await personnes.nommer(session, []) == {}

            def peut(_droit: str) -> bool:
                """Donne tous les droits.

                Args:
                    _droit: Non lu.

                Returns:
                    Vrai.
                """
                return True

            await verifier(session, peut, LIENS, voitures[1])
            # Sa fiche se corrige sans avoir à changer la personne.
            await verifier(session, peut, LIENS, voitures[0], {"mecanicien": moussa.id})
            for refuse in (moussa.id, ailleurs.id, uuid7()):
                with pytest.raises(SaisieRefuseeError) as refus:
                    await verifier(session, peut, LIENS, Voiture(mecanicien=refuse))
                assert refus.value.refus == {"mecanicien": personnes.ABSENTE}
            assert await personnes.designer(session, ["AWA", "Moussa", "Ailleurs"]) == {
                "AWA": [awa.id]
            }

    scene.faire(agir)
