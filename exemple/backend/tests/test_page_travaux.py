"""Page « Travaux » : voir ce qui se fait en arrière-plan, relancer, abandonner."""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import Base, agir_pour
from app.carnet import DOSSIER
from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from app.forme import Forme
from app.module import Module
from app.travaux.rythme import Jour
from app.travaux.suivi import ABSENT, DEJA, EN_COURS, RETIRE, REVIENT
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail, TravailRefuseError
from tests.donnees import attendre
from tests.scene import EMAIL, Scene, connecter
from tests.test_carnet import de_sorte

ADRESSE = "/api/travaux"


class Rappel(Forme):
    """Données d'un rappel.

    Attributes:
        telephone: Numéro à qui l'envoyer.
    """

    telephone: str = ""


async def rappeler(_: AsyncSession, donnees: Rappel) -> None:
    """Refuse de rappeler un numéro vide.

    Args:
        _: Session de la base.
        donnees: Le numéro.

    Raises:
        TravailRefuseError: Il est vide.
    """
    if not donnees.telephone:
        raise TravailRefuseError("Le numéro manque.")


RAPPEL = Travail("consultations.rappel", "Rappeler une consultation", Rappel, rappeler, essais=1)
BILAN = Travail("consultations.bilan", "Compter les visites", Rappel, rappeler, chaque=Jour(7))
MODULE = Module("Consultations", (), APIRouter(), travaux=(RAPPEL, BILAN))


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Ouvre la page à une administratrice.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    scene.inscrire(role=ADMINISTRATEUR, nom="Awa")
    with scene.ouvrir(modules=[MODULE], developpement=True, ouvriers=True) as visite:
        connecter(visite)
        yield visite


def poser(scene: Scene, client: UUID | None = None, **champs: Any) -> str:  # noqa: ANN401
    """Écrit un travail dans l'état voulu, sans qu'un ouvrier le fasse.

    Args:
        scene: L'application.
        client: Son client, « acme » par défaut.
        **champs: Ce qui le distingue.

    Returns:
        Son identifiant.
    """

    async def ecrire(base: Base) -> str:
        """Écrit la ligne.

        Args:
            base: La base ouverte.

        Returns:
            Son identifiant.
        """
        maintenant = horloge.maintenant()
        voulus: dict[str, Any] = {
            "genre": RAPPEL.nom,
            "donnees": {"telephone": "0708091011"},
            "etat": Etat.ECHEC,
            "a_faire_le": maintenant,
            "lance_le": maintenant,
        } | champs
        async with base.session(client or scene.acme) as session:
            ligne = LigneDeTravail(**voulus)
            session.add(ligne)
            await session.flush()
            return str(ligne.id)

    return scene.faire(ecrire)


def lire(visite: TestClient, voir: str = "a_decider", **demande: int) -> dict[str, Any]:
    """Lit une page de travaux.

    Args:
        visite: Navigateur d'une personne connectée.
        voir: Ceux à montrer.
        **demande: Page et nombre.

    Returns:
        La réponse.
    """
    reponse = visite.get(ADRESSE, params={"voir": voir, **demande})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def titres(visite: TestClient, voir: str) -> list[str]:
    """Lit les titres d'une vue.

    Args:
        visite: Navigateur d'une personne connectée.
        voir: La vue.

    Returns:
        Les titres, dans l'ordre.
    """
    return [travail["titre"] for travail in lire(visite, voir)["elements"]]


def test_un_echec_se_voit_sans_ses_donnees(chef: TestClient, scene: Scene) -> None:
    async def lancer(base: Base) -> None:
        """Lance un rappel sans numéro, au nom d'Awa.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            awa = await session.scalar(sa.text("select id from comptes"))
            await agir_pour(session, awa)
            await RAPPEL.lancer(session, Rappel())

    scene.faire(lancer)
    attendre(lambda: lire(chef)["total"] == 1)
    (travail,) = lire(chef)["elements"]
    assert travail["titre"] == "Rappeler une consultation"
    assert (travail["etat"], travail["erreur"]) == ("echec", "Le numéro manque.")
    assert (travail["essais"], travail["essais_permis"]) == (1, 1)
    assert (travail["lance_par"], travail["decide_par"]) == ("Awa", None)
    assert "telephone" not in chef.get(ADRESSE).text


def test_chaque_vue_montre_les_siens(chef: TestClient, scene: Scene) -> None:
    plus_tard = horloge.maintenant() + timedelta(days=1)
    for etat in Etat:
        poser(scene, etat=etat, genre=f"essais.{etat}", a_faire_le=plus_tard)
    assert sorted(titres(chef, "a_decider")) == ["essais.echec", "essais.retard"]
    assert sorted(titres(chef, "termines")) == ["essais.abandonne", "essais.fini"]
    # Le travail régulier du module y est aussi, avec sa prochaine fois.
    attendre(lambda: len(titres(chef, "a_venir")) == 2)
    assert sorted(titres(chef, "a_venir")) == ["Compter les visites", "essais.attente"]


def test_se_lit_page_par_page(chef: TestClient, scene: Scene) -> None:
    debut = horloge.maintenant()
    for rang in range(3):
        poser(scene, genre=f"essais.n{rang}", a_faire_le=debut - timedelta(hours=rang))
    premiere, seconde = (lire(chef, page=page, nombre=2) for page in (1, 2))
    assert (premiere["total"], premiere["pages"]) == (3, 2)
    vus = [travail["titre"] for page in (premiere, seconde) for travail in page["elements"]]
    assert vus == ["essais.n0", "essais.n1", "essais.n2"]
    assert chef.get(ADRESSE, params={"nombre": 101}).status_code == 422
    assert chef.get(ADRESSE, params={"voir": "tous"}).status_code == 422


@pytest.mark.parametrize("etat", [Etat.ECHEC, Etat.RETARD])
def test_relancer_le_fait_de_nouveau(chef: TestClient, scene: Scene, etat: Etat) -> None:
    avant = horloge.maintenant() - timedelta(days=9)
    travail = poser(scene, etat=etat, essais=1, erreur="Panne.", fini_le=avant, a_faire_le=avant)
    reponse = chef.post(f"{ADRESSE}/{travail}/relance")
    assert reponse.status_code == 200, reponse.text
    relance = reponse.json()
    assert (relance["etat"], relance["essais"], relance["erreur"]) == ("attente", 0, None)
    assert relance["decide_par"] == "Awa"
    # Neuf jours de retard : relancé à la main, il se fait quand même, et tout de suite.
    attendre(lambda: titres(chef, "termines") == ["Rappeler une consultation"])
    assert lire(chef)["total"] == 0


def test_relancer_un_travail_regulier_ne_touche_pas_au_suivant(
    chef: TestClient, scene: Scene
) -> None:
    attendre(lambda: titres(chef, "a_venir") == ["Compter les visites"])
    travail = poser(scene, genre=BILAN.nom, regulier=True)
    assert chef.post(f"{ADRESSE}/{travail}/relance").status_code == 200
    attendre(lambda: titres(chef, "termines") == ["Compter les visites"])
    (suivant,) = lire(chef, "a_venir")["elements"]
    assert suivant["regulier"]
    assert suivant["id"] != travail


@pytest.mark.parametrize("regulier", [True, False])
def test_essayer_maintenant_apres_une_erreur(
    chef: TestClient, scene: Scene, *, regulier: bool
) -> None:
    attendre(lambda: titres(chef, "a_venir") == ["Compter les visites"])
    (prochain,) = lire(chef, "a_venir")["elements"]
    # Rien n'a échoué : il attend seulement son heure.
    refus = chef.post(f"{ADRESSE}/{prochain['id']}/relance")
    assert (refus.status_code, refus.json()["detail"]) == (409, DEJA)
    travail = prochain["id"]
    if not regulier:
        travail = poser(
            scene, etat=Etat.ATTENTE, a_faire_le=horloge.maintenant() + timedelta(hours=6)
        )

    async def echouer(base: Base) -> None:
        """Lui donne une erreur, et de quoi réussir ensuite.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            ligne = await session.get_one(LigneDeTravail, (scene.acme, UUID(travail)))
            ligne.essais, ligne.erreur = 1, "Panne."
            ligne.donnees = {"telephone": "0708091011"}

    scene.faire(echouer)
    reponse = chef.post(f"{ADRESSE}/{travail}/relance")
    assert (reponse.status_code, reponse.json()["regulier"]) == (200, regulier)
    titre = "Compter les visites" if regulier else "Rappeler une consultation"
    attendre(lambda: titres(chef, "termines") == [titre])
    assert titres(chef, "a_venir") == ["Compter les visites"]


def test_abandonner(chef: TestClient, scene: Scene) -> None:
    demain = horloge.maintenant() + timedelta(days=1)
    for etat in (Etat.ECHEC, Etat.RETARD, Etat.ATTENTE):
        travail = poser(scene, etat=etat, a_faire_le=demain)
        reponse = chef.post(f"{ADRESSE}/{travail}/abandon")
        assert (reponse.status_code, reponse.json()["etat"]) == (200, "abandonne")
        assert reponse.json()["decide_par"] == "Awa"
        assert chef.post(f"{ADRESSE}/{travail}/abandon").json()["detail"] == DEJA
        assert chef.post(f"{ADRESSE}/{travail}/relance").json()["detail"] == DEJA


def test_un_travail_regle_quitte_la_console_de_diagnostic(scene: Scene, tmp_path: Path) -> None:
    scene.inscrire(role=ADMINISTRATEUR, nom="Awa")
    demain = horloge.maintenant() + timedelta(days=1)
    with scene.ouvrir(
        modules=[MODULE], developpement=True, ouvriers=True, donnees=tmp_path
    ) as visite:
        connecter(visite)
        relance, renonce = (poser(scene, erreur="Panne.", essais=1) for _ in range(2))
        jamais_rate = poser(scene, etat=Etat.ATTENTE, a_faire_le=demain)
        assert visite.post(f"{ADRESSE}/{relance}/relance").status_code == 200
        for travail in (renonce, jamais_rate):
            assert visite.post(f"{ADRESSE}/{travail}/abandon").status_code == 200

        def regles() -> set[str]:
            """Lit les travaux dont le carnet dit qu'il n'y a plus rien à regarder.

            Returns:
                Leurs identifiants.
            """
            scene.api.state.carnet.vider()
            notes = de_sorte(tmp_path / DOSSIER, "travail")
            return {note["travail.id"] for note in notes if note["raison"] == ""}

        attendre(lambda: regles() == {relance, renonce})


def test_une_decision_impossible_dit_pourquoi(chef: TestClient, scene: Scene) -> None:
    retire = poser(scene, genre="essais.retire")
    refus = chef.post(f"{ADRESSE}/{retire}/relance")
    assert (refus.status_code, refus.json()["detail"]) == (409, RETIRE)
    assert chef.post(f"{ADRESSE}/{retire}/abandon").status_code == 200

    attendre(lambda: titres(chef, "a_venir") == ["Compter les visites"])
    (regulier,) = lire(chef, "a_venir")["elements"]
    refus = chef.post(f"{ADRESSE}/{regulier['id']}/abandon")
    assert (refus.status_code, refus.json()["detail"]) == (409, REVIENT)

    absent = chef.post(f"{ADRESSE}/{scene.acme}/abandon")
    assert (absent.status_code, absent.json()["detail"]) == (404, ABSENT)


def test_un_travail_en_cours_ne_s_abandonne_pas(chef: TestClient, scene: Scene) -> None:
    travail = poser(scene, etat=Etat.ATTENTE, a_faire_le=horloge.maintenant() + timedelta(days=1))

    async def pendant(base: Base) -> tuple[int, str]:
        """Garde la ligne verrouillée, comme un ouvrier, pendant qu'une personne abandonne.

        Args:
            base: La base ouverte.

        Returns:
            Le code et la phrase de la réponse.
        """
        async with base.session(scene.acme) as session:
            await session.scalar(sa.select(LigneDeTravail.id).with_for_update())
            reponse = chef.post(f"{ADRESSE}/{travail}/abandon")
            return reponse.status_code, reponse.json()["detail"]

    assert scene.faire(pendant) == (409, EN_COURS)


def test_en_cours_se_dit(chef: TestClient, scene: Scene) -> None:
    demain: datetime = horloge.maintenant() + timedelta(days=1)
    poser(scene, etat=Etat.ATTENTE, a_faire_le=demain, commence_le=horloge.maintenant(), essais=1)
    etats = {travail["titre"]: travail["etat"] for travail in lire(chef, "a_venir")["elements"]}
    assert etats["Rappeler une consultation"] == "en_cours"


def test_un_client_ne_voit_pas_les_travaux_d_un_autre(chef: TestClient, scene: Scene) -> None:
    ailleurs = poser(scene, scene.globex)
    assert lire(chef)["total"] == 0
    for geste in ("relance", "abandon"):
        assert chef.post(f"{ADRESSE}/{ailleurs}/{geste}").status_code == 404


def test_un_test_fait_les_travaux_a_la_demande(scene: Scene) -> None:
    scene.travailler(RAPPEL, Rappel(telephone="0708091011"))
    with pytest.raises(AssertionError, match="Le numéro manque"):
        scene.travailler(RAPPEL, Rappel())
    with scene.ouvrir(modules=[MODULE]):
        travail = poser(scene, etat=Etat.ATTENTE)
        assert scene.faire_les_travaux() == 1
        assert scene.faire(lambda base: _etat(base, scene.acme, travail)) == Etat.FINI


async def _etat(base: Base, client: UUID, travail: str) -> str:
    """Lit l'état d'un travail.

    Args:
        base: La base ouverte.
        client: Son client.
        travail: Le travail.

    Returns:
        L'état.
    """
    async with base.session(client) as session:
        return (await session.get_one(LigneDeTravail, (client, UUID(travail)))).etat


def test_reserve_a_qui_en_a_le_droit(scene: Scene) -> None:
    scene.inscrire(role=MEMBRE)
    travail = poser(scene)
    with scene.ouvrir(modules=[MODULE]) as visite:
        gestes: list[Callable[[], int]] = [
            lambda: visite.get(ADRESSE).status_code,
            lambda: visite.post(f"{ADRESSE}/{travail}/relance").status_code,
            lambda: visite.post(f"{ADRESSE}/{travail}/abandon").status_code,
        ]
        assert [geste() for geste in gestes] == [401] * 3
        connecter(visite, EMAIL)
        assert [geste() for geste in gestes] == [403] * 3
