"""« Mot de passe oublié ? » : le lien part par e-mail, et la réponse n'apprend rien à personne."""

import logging
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx2 import Response

from app import projet
from app.base.connexion import Base
from app.comptes.modeles import Compte, Lien
from app.comptes.oubli import OUBLI
from app.droits.modeles import ADMINISTRATEUR
from app.travaux.tables import LigneDeTravail
from tests.donnees import Horloge
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter, proteger

ADRESSE = "/api/liens/oubli"
NOUVEAU = "la mangue tombe toujours en avril"


@pytest.fixture
def visite(scene: Scene, horloge: Horloge) -> Iterator[TestClient]:
    """Ouvre l'application, qui sait envoyer des e-mails.

    Args:
        scene: L'application.
        horloge: L'heure, arrêtée.

    Yields:
        Un navigateur où personne n'est connecté.
    """
    del horloge
    with scene.ouvrir(developpement=True) as ouverte:
        yield ouverte


def oublier(visite: TestClient, email: str = EMAIL) -> Response:
    """Demande un lien.

    Args:
        visite: Le navigateur.
        email: Adresse saisie.

    Returns:
        La réponse.
    """
    return visite.post(ADRESSE, json={"email": email})


def jeton(scene: Scene, rang: int = -1) -> str:
    """Lit le jeton du lien d'un message.

    Args:
        scene: L'application.
        rang: Rang du message.

    Returns:
        Le jeton.
    """
    bouton = scene.messages()[rang].bouton
    assert bouton is not None
    debut, _, fin = bouton.chemin.partition("#")
    assert debut == "/activer/"
    return fin


def employer(visite: TestClient, jeton: str, mot_de_passe: str = NOUVEAU) -> Response:
    """Choisit un mot de passe avec un lien.

    Args:
        visite: Le navigateur.
        jeton: Le jeton du lien.
        mot_de_passe: Le mot de passe choisi.

    Returns:
        La réponse.
    """
    corps = {"jeton": jeton, "nom": "Awa", "mot_de_passe": mot_de_passe}
    return visite.post("/api/liens/emploi", json=corps)


def en_file(scene: Scene) -> list[dict[str, Any]]:
    """Lit les demandes de lien qui sont dans la file.

    Args:
        scene: L'application.

    Returns:
        Les données de chacune.
    """

    async def lire(base: Base) -> list[dict[str, Any]]:
        """Lit la file.

        Args:
            base: La base ouverte.

        Returns:
            Les données.
        """
        async with base.session(scene.acme) as session:
            voulues = sa.select(LigneDeTravail.donnees).where(LigneDeTravail.genre == OUBLI.nom)
            return [*await session.scalars(voulues.order_by(LigneDeTravail.id))]

    return scene.faire(lire)


def test_le_lien_arrive_et_change_le_mot_de_passe(scene: Scene, visite: TestClient) -> None:
    """Awa a oublié : elle reçoit un lien, choisit un mot de passe, et entre."""
    scene.inscrire(nom="Awa")
    assert visite.get(ADRESSE).json() == {"par_courriel": True}
    reponse = oublier(visite, " Awa@Exemple.ci ")
    assert (reponse.status_code, reponse.content) == (204, b"")
    scene.faire_les_travaux()
    [message] = scene.messages()
    assert message.a == EMAIL
    assert projet.NOM in message.sujet
    assert "Bonjour Awa," in message.texte
    assert "Ce n'était pas vous ?" in message.texte
    assert message.jusqu_a is not None
    # Tant que le lien n'a pas servi, l'ancien mot de passe sert.
    assert connecter(visite).status_code == 200
    assert employer(visite, jeton(scene)).json()["manque"] == "rien"
    assert connecter(visite).status_code == 401
    assert connecter(visite, mot_de_passe=NOUVEAU).status_code == 200


def test_la_reponse_n_apprend_pas_qui_a_un_compte(
    scene: Scene, visite: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Connue, inconnue, désactivée ou invitée : même réponse, et toujours un travail."""
    scene.inscrire()
    parti = scene.inscrire("parti@exemple.ci")
    scene.inscrire("invite@exemple.ci", choisi=False)

    async def desactiver(base: Base) -> None:
        """Désactive un compte.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(
                sa.update(Compte).where(Compte.id == parti.id).values(actif=False)
            )

    scene.faire(desactiver)
    adresses = [EMAIL, "personne@exemple.ci", "parti@exemple.ci", "invite@exemple.ci", "pas une"]
    with caplog.at_level(logging.INFO):
        reponses = [oublier(visite, adresse) for adresse in adresses]
    assert {(r.status_code, r.content) for r in reponses} == {(204, b"")}
    entetes = [{cle for cle in r.headers if cle != "date"} for r in reponses]
    assert all(cles == entetes[0] for cles in entetes)
    # L'adresse saisie est parfois un mot de passe : ni la file ni le journal ne la gardent.
    assert [demande["compte"] is None for demande in en_file(scene)] == [
        False,
        *[True] * 2,
        False,
        True,
    ]
    ecrits = [ligne.getMessage() for ligne in caplog.records if ligne.name == "app"]
    assert len(ecrits) == 5
    assert "@" not in str(en_file(scene)) + "".join(ecrits)
    scene.faire_les_travaux()
    assert sorted(message.a for message in scene.messages()) == [EMAIL, "invite@exemple.ci"]


def test_une_personne_invitee_demande_a_qui_l_a_invitee(scene: Scene, visite: TestClient) -> None:
    """Un compte dépanné n'a plus de double authentification : sa messagerie ne suffit pas."""
    scene.inscrire(choisi=False)
    oublier(visite)
    scene.faire_les_travaux()
    [message] = scene.messages()
    assert message.bouton is None
    assert "à la personne qui vous a invité" in message.texte


def test_la_double_authentification_reste(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    """Qui lit la messagerie d'une personne n'a pas son téléphone."""
    scene.inscrire()
    connecter(visite)
    telephone, _ = proteger(visite, horloge)
    visite.cookies.clear()
    oublier(visite)
    scene.faire_les_travaux()
    assert employer(visite, jeton(scene)).json()["manque"] == "code"
    reponse = visite.post("/api/session/code", json={"code": telephone.at(horloge.heure)})
    assert reponse.json()["manque"] == "rien"


def test_une_autre_demande_n_eteint_pas_le_lien_qu_on_ouvre(
    scene: Scene, visite: TestClient
) -> None:
    """Quelqu'un redemande pour elle : le premier message sert encore."""
    scene.inscrire()
    for _ in range(2):
        oublier(visite)
    scene.faire_les_travaux()
    premier, second = jeton(scene, 0), jeton(scene, 1)
    assert employer(visite, premier).status_code == 200
    assert employer(visite, second).status_code == 404


def test_changer_son_mot_de_passe_eteint_les_liens(scene: Scene, visite: TestClient) -> None:
    """Awa craint pour sa messagerie : ce qui y attend ne doit plus ouvrir son compte."""
    scene.inscrire()
    oublier(visite)
    scene.faire_les_travaux()
    connecter(visite)
    reponse = visite.put("/api/compte/mot-de-passe", json={"mot_de_passe": NOUVEAU})
    assert reponse.status_code == 204
    assert employer(visite, jeton(scene)).status_code == 404


def test_un_compte_desactive_entre_temps_ne_recoit_rien(scene: Scene, visite: TestClient) -> None:
    """Le travail relit le compte au moment d'écrire."""
    compte = scene.inscrire()
    oublier(visite)

    async def desactiver(base: Base) -> None:
        """Désactive le compte.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            (await session.get_one(Compte, (scene.acme, compte.id))).actif = False

    scene.faire(desactiver)
    scene.faire_les_travaux()
    assert scene.messages() == []


def test_trois_liens_par_heure_et_par_adresse_e_mail(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    """Personne n'est noyé d'e-mails, et le refus est le même pour une adresse inconnue."""
    scene.inscrire()
    for email in (EMAIL, "personne@exemple.ci"):
        assert [oublier(visite, email).status_code for _ in range(4)] == [204, 204, 204, 429]
    refus = oublier(visite)
    assert refus.headers["retry-after"] == "3600"
    assert len(en_file(scene)) == 6
    # Ces demandes ne comptent pas comme des essais de connexion.
    assert connecter(visite).status_code == 200
    horloge.avancer(timedelta(hours=1))
    assert oublier(visite).status_code == 204


def test_dix_liens_par_jour_et_les_perimes_s_effacent(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    """Un inconnu qui insiste ne remplit ni une messagerie, ni la base."""
    scene.inscrire()
    for permis in (3, 3, 3, 1):
        codes = [oublier(visite).status_code for _ in range(4)]
        assert codes == [*[204] * permis, *[429] * (4 - permis)]
        horloge.avancer(timedelta(hours=1))
    refus = oublier(visite)
    assert (refus.status_code, refus.headers["retry-after"]) == (429, "72000")
    assert "dans 20 heures" in refus.json()["detail"]
    scene.faire_les_travaux()
    horloge.avancer(timedelta(hours=24))
    assert oublier(visite).status_code == 204
    scene.faire_les_travaux()

    async def compter(base: Base) -> int:
        """Compte les liens gardés.

        Args:
            base: La base ouverte.

        Returns:
            Leur nombre.
        """
        async with base.session(scene.acme) as session:
            return len((await session.scalars(sa.select(Lien))).all())

    assert scene.faire(compter) == 1


def test_un_refus_se_voit_au_journal_du_serveur(
    visite: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Qui essaie une liste d'adresses se remarque, et l'adresse saisie n'est pas écrite."""
    with caplog.at_level(logging.WARNING, "app"):
        for _ in range(4):
            oublier(visite)
    [ligne] = [ligne.getMessage() for ligne in caplog.records if ligne.name == "app"]
    assert ligne.startswith("✗ Mot de passe oublié : demande refusée, depuis ")
    assert EMAIL not in ligne


def test_vingt_demandes_par_heure_et_par_visiteur(scene: Scene, visite: TestClient) -> None:
    """Une liste d'adresses ne se parcourt pas."""
    codes = [oublier(visite, f"p{rang}@exemple.ci").status_code for rang in range(21)]
    assert codes == [*[204] * 20, 429]
    assert len(en_file(scene)) == 20


def test_un_compte_bloque_ne_se_rouvre_qu_en_employant_le_lien(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    """Demander un lien pour une autre ne redonne pas cent essais sur son mot de passe."""
    scene.inscrire()
    for _ in range(100):
        horloge.avancer(timedelta(minutes=16))
        assert connecter(visite, mot_de_passe="faux").status_code == 401
    refus = connecter(visite)
    assert refus.status_code == 429
    assert "Mot de passe oublié ?" in refus.json()["detail"]
    oublier(visite)
    scene.faire_les_travaux()
    assert connecter(visite).status_code == 429
    assert employer(visite, jeton(scene)).status_code == 200
    assert connecter(visite, mot_de_passe=NOUVEAU).status_code == 200


@pytest.mark.parametrize("reglages", [{}, {"developpement": True, "adresse": None}])
def test_sans_boite_d_envoi_ou_sans_domaine_la_page_le_sait(
    scene: Scene, reglages: dict[str, Any]
) -> None:
    """La page dit alors de demander le lien à un administrateur.

    Args:
        scene: L'application.
        reglages: Ce qui manque.
    """
    scene.inscrire()
    with scene.ouvrir(**reglages) as visite:
        assert visite.get(ADRESSE).json() == {"par_courriel": False}
        refus = oublier(visite)
    assert refus.status_code == 409
    assert "administrateur" in refus.json()["detail"]
    assert en_file(scene) == []


def test_un_caractere_interdit_est_refuse(visite: TestClient) -> None:
    """PostgreSQL ne l'accepterait pas."""
    assert oublier(visite, "awa\x00@exemple.ci").status_code == 422


def test_un_client_n_ecrit_pas_chez_un_autre(scene: Scene, visite: TestClient) -> None:
    """La même adresse chez « globex » n'est pas le compte de ce client-ci."""
    scene.inscrire(client=scene.globex)
    oublier(visite)
    scene.faire_les_travaux()
    assert scene.messages() == scene.messages(scene.globex) == []


def test_le_journal_d_audit_le_dit(scene: Scene, visite: TestClient) -> None:
    """Un administrateur voit qu'un lien a été demandé, et n'y lit pas le lien."""
    scene.inscrire(role=ADMINISTRATEUR)
    oublier(visite)
    scene.faire_les_travaux()
    connecter(visite)
    lignes = visite.get("/api/journal", params={"source": "comptes"}).text
    assert "Lien demandé par « Mot de passe oublié ? »" in lignes
    assert jeton(scene) not in lignes
    assert MOT_DE_PASSE not in lignes
