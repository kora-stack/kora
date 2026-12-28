"""Avis : l'e-mail à qui doit valider, un seul pour tout ce qui arrive en dix minutes."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app import projet
from app.base.audit import cacher_au_journal
from app.circuits.avis import prochain_depart
from app.courriel.boite import Boite
from app.courriel.message import Message
from app.droits.modeles import MEMBRE
from tests.donnees import Adresses, Horloge, creer_role
from tests.scene import Scene
from tests.test_circuits_routes import (
    DEMANDES,
    LIRE,
    TABLE,
    Clinique,
    etape,
    ouvrir_la_clinique,
    poser,
    tranche,
)
from tests.test_remplacants import choisir

BOITE = Boite(serveur="smtp.exemple.ci", port=587, expediteur="clinique@exemple.ci")


@contextmanager
def clinique_qui_ecrit(
    adresses: Adresses, scene: Scene, horloge: Horloge, *, personnel: bool = False
) -> Generator[Clinique]:
    """Prépare une clinique qui a une boîte d'envoi.

    Args:
        adresses: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.
        personnel: Vrai si l'objet d'une dépense parle d'une personne.

    Yields:
        La clinique. Awa valide d'abord, puis Mariam au-delà de 100 000 F.
    """

    def tables() -> None:
        """Fait ce que ferait la migration du module."""
        poser()
        if personnel:
            cacher_au_journal(TABLE, "objet")

    scene.reglages = replace(scene.reglages, boite=BOITE)
    with ouvrir_la_clinique(adresses, scene, horloge, tables=tables) as prete:
        prete.accueillir("fatou", MEMBRE)
        prete.regler()
        yield prete


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare la clinique des autres tests.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique.
    """
    with clinique_qui_ecrit(base_a_jour, scene, horloge) as prete:
        yield prete


def partir(c: Clinique) -> list[Message]:
    """Attend dix minutes, puis fait partir les avis.

    Args:
        c: La clinique.

    Returns:
        Les messages partis depuis la dernière fois.
    """
    avant = len(c.scene.messages())
    c.horloge.avancer(timedelta(minutes=10))
    c.scene.faire_les_travaux()
    return c.scene.messages()[avant:]


def envoyer(c: Clinique, montant: int = 5_000, qui: str = "koffi") -> str:
    """Saisit une dépense et l'envoie pour validation.

    Args:
        c: La clinique.
        montant: Son montant.
        qui: Prénom de qui le fait.

    Returns:
        La demande.
    """
    rendu = c.envoyer(qui, c.saisir(qui, montant))
    assert rendu.status_code == 201, rendu.text
    return rendu.json()["id"]


def test_chaque_etape_previent_qui_decide(c: Clinique) -> None:
    """Awa reçoit la dépense de Koffi, puis Mariam une fois qu'Awa a validé."""
    demande = envoyer(c, 800_000)
    c.scene.faire_les_travaux()
    assert c.scene.messages() == []
    [message] = partir(c)
    assert message.a == "awa@acme.ci"
    assert message.sujet == "À valider : Groupe électrogène, de Koffi"
    assert message.texte == (
        "Bonjour Awa,\n\nUn élément attend votre décision :\n\n"
        "• Dépenses : Groupe électrogène, de Koffi"
    )
    assert message.bouton is not None
    assert message.bouton.chemin == "/validation/"
    assert c.decider("awa", demande).status_code == 200
    [message] = partir(c)
    assert message.a == "mariam@acme.ci"
    assert c.decider("mariam", demande, numero=2).status_code == 200
    assert partir(c) == []


def test_un_seul_message_pour_ce_qui_arrive_ensemble(c: Clinique) -> None:
    """Koffi envoie douze dépenses : Awa ouvre un message, qui en nomme dix."""
    for _ in range(12):
        envoyer(c)
    [message] = partir(c)
    assert message.sujet == f"À valider : 12 éléments, {projet.NOM}"
    assert "12 éléments attendent votre décision :" in message.texte
    assert message.texte.count("• Dépenses") == 10
    assert message.texte.endswith("• et 2 autres")
    # Prises ensemble, elles ne laissent rien dans la file.
    assert partir(c) == []


def test_ce_qui_n_attend_plus_n_est_pas_annonce(c: Clinique) -> None:
    """Awa a déjà validé, et Koffi a repris l'autre : personne n'est dérangé pour rien."""
    validee, reprise = envoyer(c), envoyer(c)
    assert c.decider("awa", validee).status_code == 200
    assert c["koffi"].post(f"{DEMANDES}/{reprise}/reprise").status_code == 200
    assert partir(c) == []


def test_une_demande_passee_a_l_etape_suivante_ne_previent_que_la_suivante(c: Clinique) -> None:
    """Awa a validé avant le départ du message : seule Mariam est attendue."""
    demande = envoyer(c, 800_000)
    assert c.decider("awa", demande).status_code == 200
    assert [message.a for message in partir(c)] == ["mariam@acme.ci"]


def test_le_message_va_a_qui_remplace(c: Clinique) -> None:
    """Mariam est en congé : Fatou reçoit le message, et Mariam ne reçoit rien."""
    choisir(c, "mariam", "fatou", heures=48)
    demande = envoyer(c, 800_000)
    assert c.decider("awa", demande).status_code == 200
    assert [message.a for message in partir(c)] == ["fatou@acme.ci"]


@pytest.mark.parametrize(
    ("designees", "absentes", "prevenues"),
    [
        (("mariam", "fatou"), ("mariam",), ["fatou"]),
        (("mariam", "awa"), ("mariam", "awa"), ["fatou"]),
        (("mariam", "awa"), ("mariam",), ["awa", "fatou"]),
    ],
    ids=["un collègue de la même étape", "une pour deux", "une présente"],
)
def test_une_personne_remplacee_n_est_pas_derangee(
    c: Clinique, designees: tuple[str, ...], absentes: tuple[str, ...], prevenues: list[str]
) -> None:
    """Fatou les remplace, que l'étape la désigne déjà ou non.

    Args:
        c: La clinique.
        designees: Prénoms de qui l'étape désigne.
        absentes: Prénoms de qui Fatou remplace.
        prevenues: Prénoms de qui reçoit le message.
    """
    c.regler(tranche(etape("Accord", *(c.comptes[qui] for qui in designees))), version=1)
    for qui in absentes:
        choisir(c, qui, "fatou", heures=48)
    envoyer(c)
    assert [message.a for message in partir(c)] == [f"{qui}@acme.ci" for qui in prevenues]


def test_deux_personnes_qui_se_remplacent_recoivent_le_message(c: Clinique) -> None:
    """Chacune compte sur l'autre : n'écrire à aucune ferait attendre Koffi pour rien."""
    c.regler(tranche(etape("Accord", c.comptes["mariam"], c.comptes["awa"])), version=1)
    choisir(c, "mariam", "awa", heures=48)
    choisir(c, "awa", "mariam", heures=48)
    envoyer(c)
    assert {message.a for message in partir(c)} == {"awa@acme.ci", "mariam@acme.ci"}


def test_personne_n_est_prevenu_de_sa_propre_saisie(c: Clinique) -> None:
    """Koffi et Fatou valident les dépenses des membres, jamais la leur."""
    c.regler(tranche(etape("Un collègue", roles=(MEMBRE,))), version=1)
    envoyer(c, qui="koffi")
    assert [message.a for message in partir(c)] == ["fatou@acme.ci"]


def test_qui_ne_voit_pas_l_element_n_est_pas_prevenu(c: Clinique) -> None:
    """Yao tient le même rôle qu'un valideur, mais ne voit que ses propres dépenses."""
    c.regler(tranche(etape("Accord", c.comptes["yao"], c.comptes["awa"])), version=1)
    envoyer(c)
    assert [message.a for message in partir(c)] == ["awa@acme.ci"]


def test_un_nom_personnel_ne_part_pas(
    base_a_jour: Adresses, scene: Scene, horloge: Horloge
) -> None:
    """Le nom d'un patient resterait chez le fournisseur de la messagerie."""
    with clinique_qui_ecrit(base_a_jour, scene, horloge, personnel=True) as c:
        envoyer(c)
        [message] = partir(c)
    assert message.sujet == "À valider : un élément, de Koffi"
    assert "électrogène" not in message.texte


def test_sans_boite_d_envoi_rien_n_entre_dans_la_file(
    base_a_jour: Adresses, scene: Scene, horloge: Horloge
) -> None:
    """Des avis qui ne partiront jamais encombreraient la page « Travaux »."""
    with ouvrir_la_clinique(base_a_jour, scene, horloge) as c:
        c.regler()
        envoyer(c)
        assert c.scene.faire_les_travaux() == 0
        horloge.avancer(timedelta(minutes=10))
        assert c.scene.faire_les_travaux() == 0


def test_un_role_retire_entre_temps_ne_recoit_rien(c: Clinique) -> None:
    """Les droits sont ceux du départ du message, pas ceux de l'envoi."""
    envoyer(c)
    autre = c.scene.faire(lambda base: creer_role(base, c.scene.acme, "Accueil", LIRE))
    rendu = c["mariam"].put(
        f"/api/utilisateurs/{c.comptes['awa'].id}/roles", json={"roles": [autre]}
    )
    assert rendu.status_code == 204, rendu.text
    assert partir(c) == []


@pytest.mark.parametrize(("minute", "attendue"), [(0, 10), (4, 10), (9, 10), (10, 20), (59, 60)])
def test_les_messages_partent_a_chaque_dizaine_de_minutes(
    horloge: Horloge, minute: int, attendue: int
) -> None:
    """Toutes les arrivées d'un même moment ont la même date.

    Args:
        horloge: L'heure du test.
        minute: Minute de l'arrivée.
        attendue: Minute du départ, comptée depuis la même heure.
    """
    huit_heures = datetime(2026, 1, 5, 8, tzinfo=UTC)
    horloge.avancer(huit_heures + timedelta(minutes=minute, seconds=30) - horloge.heure)
    assert prochain_depart() == huit_heures + timedelta(minutes=attendue)
