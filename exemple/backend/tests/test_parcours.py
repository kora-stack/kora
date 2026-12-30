"""Parcours du socle dans un vrai navigateur : entrer, voir son compte, sortir.

« kora test --navigateur » les lance. Ceux d'un module sont à côté de ses autres tests.
"""

import pytest

from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from tests import navigateur
from tests.navigateur import Ecran


def test_entrer_voir_son_compte_et_sortir(ecran: Ecran) -> None:
    ecran.entrer(MEMBRE)
    ecran.suivre("parcours-1")
    ecran.attendre("Mon compte")
    ecran.passer_au_telephone()
    ecran.suivre("Retour à l'application")
    ecran.cliquer("Se déconnecter")
    ecran.attendre("Mot de passe")


def test_un_administrateur_active_son_telephone(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Utilisateurs")
    ecran.attendre("parcours-1@exemple.ci")
    ecran.passer_au_telephone()


def test_le_journal_dit_qui_a_fait_quoi(ecran: Ecran) -> None:
    # Ces noms ne sont pas ceux d'un métier : roles.yaml a peut-être déjà posé « Caisse » ici.
    with ecran.coulisses() as visite:
        for nom in ("Caisse (essai)", "Accueil (essai)"):
            cree = visite.post("/api/roles", json={"nom": nom, "droits": ["comptes.gerer"]})
            assert cree.status_code == 201, cree.text
        role = cree.json()["cle"]
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Journal")
    ecran.attendre("coulisses-1 a ajouté « Caisse (essai) »")
    ecran.attendre("parcours-1 : Connexion")
    ecran.passer_au_telephone()

    ecran.page.get_by_text("Filtrer").first.click()
    ecran.remplir({"Personne": "coulisses-1", "Module": "Rôles", "Geste": "Ajouts"})
    ecran.cliquer("Filtrer")
    ecran.ne_plus_voir("parcours-1 : Connexion")
    ecran.attendre("coulisses-1 a ajouté « Accueil (essai) »")

    # Une adresse gardée ou reçue ouvre l'histoire d'un seul élément.
    ecran.page.goto(f"/journal/?fiche={role}")
    ecran.attendre("Histoire de « Accueil (essai) »")
    ecran.attendre("dans « Accueil (essai) »")
    ecran.cliquer("Voir tout le journal")
    ecran.attendre("parcours-1 : Connexion")


def test_une_personne_en_remplace_une_autre(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.entrer(MEMBRE)
    ecran.attendre("parcours-2")
    ecran.ne_plus_voir("Utilisateurs")


def test_les_coulisses_s_ouvrent_plusieurs_fois(ecran: Ecran) -> None:
    for _ in range(2):
        with ecran.coulisses() as visite:
            assert visite.get("/api/utilisateurs").status_code == 200


def test_un_echec_dit_ce_qui_est_a_l_ecran(ecran: Ecran, monkeypatch: pytest.MonkeyPatch) -> None:
    ecran.entrer(MEMBRE)
    # Sur un poste occupé, la page peut finir de s'afficher après la connexion.
    ecran.attendre("Se déconnecter")
    monkeypatch.setattr(navigateur, "ATTENTE", 200)
    with pytest.raises(AssertionError, match=r"aucun bouton de ce nom\. À l'écran : .*« Se déco"):
        ecran.cliquer("Se déconnecte")
    # « Aide », et non « Accueil » : une application sans module n'a pas de menu.
    with pytest.raises(AssertionError, match=r"aucun lien de ce nom\. À l'écran : .*« Aide »"):
        ecran.suivre("Aid")
    with pytest.raises(AssertionError, match=r"aucun champ de ce nom\. À l'écran : aucun"):
        ecran.remplir({"Montant": "1"})
    with pytest.raises(AssertionError, match=r"n'est pas à l'écran\. L'écran dit : « .*Aide"):
        ecran.attendre("Un texte absent")
    with pytest.raises(AssertionError, match="est encore à l'écran"):
        ecran.ne_plus_voir("Aide")
    with pytest.raises(AssertionError, match="aucune recherche sur cette page"):
        ecran.chercher("F-1")
    ecran.page.evaluate("""document.querySelector("main").innerHTML =
        "<label for=s>Statut</label><select id=s><option>Brouillon<option>Réglée</select>" """)
    ecran.remplir({"Statut": "Réglée"})
    with pytest.raises(AssertionError, match="propose : « Brouillon », « Réglée »"):
        ecran.remplir({"Statut": "Payée"})
    ecran.page.evaluate("""document.querySelector("main").innerHTML +=
        "<label for=c>Client</label><input id=c role=combobox>\
        <ul role=listbox aria-label=Propositions><li role=option>Koné</ul>" """)
    with pytest.raises(
        AssertionError, match=r"« Yao » n'est pas proposé\. La page propose : « Koné »$"
    ):
        ecran.remplir({"Client": "Yao"})
    ecran.remplir({"Client": "Koné"})
    # Rien n'est à choisir dans la liste pour vider un lien facultatif.
    ecran.remplir({"Client": ""})
    # Une case peut porter le nom d'un champ : elle se coche par le titre de son groupe.
    ecran.page.evaluate("""document.querySelector("main").innerHTML =
        "<fieldset><legend>Allergies</legend>\
        <label><input type=checkbox name='allergies=lait'>Lait</label>\
        <label><input type=checkbox name='allergies=autre'>Autre</label></fieldset>\
        <label for=a>Autre</label><input id=a name=autre>" """)
    ecran.remplir({"Allergies": "Autre", "Autre": "Noix de cajou"})
    assert ecran.page.locator("#a").input_value() == "Noix de cajou"
    assert ecran.page.locator("input:checked").get_attribute("name") == "allergies=autre"
    ecran.page.evaluate("""document.querySelector("main").innerHTML =
        "<dl><div><dt>Quantité :</dt> <dd>12</dd></div></dl>" """)
    ecran.lire({"Quantité": "12"})
    with pytest.raises(AssertionError, match="« 1 » attendu, la liste montre « 12 »"):
        ecran.lire({"Quantité": "1"})
    with pytest.raises(AssertionError, match="la liste montre rien"):
        ecran.lire({"Prix": "12"})
    ecran.page.evaluate("document.body.style.width = '500px'")
    with pytest.raises(AssertionError, match="la page dépasse de 140 points"):
        ecran.passer_au_telephone()
    with pytest.raises(AssertionError, match="la page dépasse de 140 points"):
        ecran.attendre("Quantité")
