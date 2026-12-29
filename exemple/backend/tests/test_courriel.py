"""E-mails : ce qu'ils disent, la file, et la boîte d'envoi."""

import json
import smtplib
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app import projet
from app.base.connexion import Base
from app.contacts import est_un_email
from app.courriel import boite as module_de_la_boite
from app.courriel import expedition, poste
from app.courriel import message as module_du_message
from app.courriel.__main__ import executer
from app.courriel.boite import AccesMicrosoft, Boite, BoiteInvalideError
from app.courriel.expedition import EntreeRefuseeError, Jeton, demander_un_jeton, expedier
from app.courriel.message import Bouton, Message, rediger
from app.courriel.poste import (
    ADRESSE_FAUSSE,
    ILLISIBLE,
    PERIME,
    SANS_ADRESSE,
    SANS_BOITE,
    Poste,
)
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from app.secret import SecretIllisibleError
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail, TravailRefuseError
from tests.boite import FausseBoite, fausse_boite
from tests.donnees import Horloge, attendre
from tests.scene import Scene, connecter, proteger

LE = datetime(2026, 1, 5, 8, tzinfo=UTC)
AWA = "awa@exemple.ci"


def un_message(**changements: object) -> Message:
    """Écrit un message de théâtre.

    Args:
        **changements: Ce qui le distingue.

    Returns:
        Le message.
    """
    champs = {"numero": uuid7(), "a": AWA, "sujet": "Votre place", "texte": "Rang C, place 12."}
    return Message.model_validate(champs | changements)


def une_boite(fausse: FausseBoite, **changements: object) -> Boite:
    """Décrit la boîte d'un faux serveur.

    Args:
        fausse: Le faux serveur.
        **changements: Ce qui la distingue.

    Returns:
        La boîte.
    """
    champs = {"serveur": "localhost", "port": fausse.port, "expediteur": "theatre@exemple.ci"}
    return Boite.model_validate(champs | changements)


def corps(courriel: EmailMessage, genre: str) -> str:
    """Lit une des deux versions d'un message.

    Args:
        courriel: Le message.
        genre: « plain » ou « html ».

    Returns:
        Son contenu.
    """
    partie = courriel.get_body((genre,))
    assert partie is not None
    return partie.get_content()


# --- La boîte ---


@pytest.mark.parametrize("adresse", [AWA, "awa@serveur", "a.b+c@exemple.ci"])
def test_une_adresse_est_reconnue(adresse: str) -> None:
    """Une adresse ordinaire passe.

    Args:
        adresse: L'adresse.
    """
    assert est_un_email(adresse)


@pytest.mark.parametrize(
    "faux", ["", "awa", "awa@", "@exemple.ci", "a@b@c", "awa @a.ci", "a@a.ci,b@b.ci", "a@a.ci\nBcc"]
)
def test_une_faute_de_frappe_est_ecartee(faux: str) -> None:
    """Deux adresses dans un champ, ou un saut de ligne, ne passent pas.

    Args:
        faux: La saisie.
    """
    assert not est_un_email(faux)


def test_sans_reglage_il_n_y_a_pas_de_boite() -> None:
    """Une application sans boîte démarre quand même."""
    assert Boite.lire({}) is None
    assert Boite.lire({"KORA_COURRIEL": ""}) is None


@pytest.mark.parametrize(
    "ecart",
    [
        {"serveur": "smtp exemple"},
        {"port": 0},
        {"expediteur": "theatre"},
        {"compte": "theatre"},
        {"mot_de_passe": "s3cr3t-visible"},
        {"inconnu": 1},
        {
            "compte": "t",
            "mot_de_passe": "s3cr3t-visible",
            "microsoft": {"locataire": "a", "application": "b", "secret": "s3cr3t-visible"},
        },
        {"compte": "t", "microsoft": {"locataire": "../x", "application": "b", "secret": "s"}},
    ],
)
def test_une_boite_mal_reglee_est_refusee_sans_citer_de_secret(ecart: dict[str, object]) -> None:
    """Le message finit dans un journal : aucune valeur n'y est.

    Args:
        ecart: Ce qui ne va pas.
    """
    boite = {"serveur": "smtp.exemple.ci", "port": 587, "expediteur": "theatre@exemple.ci"} | ecart
    with pytest.raises(BoiteInvalideError, match="kora-wrapper courriel regler") as refus:
        Boite.lire({"KORA_COURRIEL": json.dumps(boite)})
    assert "s3cr3t" not in str(refus.value)


def test_les_secrets_ne_s_affichent_pas_avec_la_boite() -> None:
    """Une boîte écrite par erreur dans un journal ne livre pas son mot de passe."""
    acces = AccesMicrosoft(locataire="a", application="b", secret="s3cr3t")
    boites = (
        Boite(serveur="s", port=587, expediteur=AWA, compte="t", mot_de_passe="s3cr3t"),
        Boite(serveur="s", port=587, expediteur=AWA, compte="t", microsoft=acces),
    )
    assert "s3cr3t" not in repr(boites)


# --- Le message ---


def test_un_message_part_en_texte_et_en_page() -> None:
    """Les deux versions disent la même chose, au nom de l'application."""
    message = un_message(
        texte="Bonjour Awa,\n\nRang C,\nplace 12.",
        bouton=Bouton(texte="Voir ma place", chemin="/places/"),
    )
    courriel = rediger(message, "theatre@exemple.ci", LE, "https://acme.exemple.ci/places/?a=1&b=2")
    assert courriel["To"] == AWA
    # L'en-tête met un nom entre guillemets quand il en contient : on compare donc le nom relu.
    (expediteur,) = courriel["From"].addresses
    assert (expediteur.display_name, expediteur.addr_spec) == (projet.NOM, "theatre@exemple.ci")
    assert courriel["Message-ID"] == f"<{message.numero}@exemple.ci>"
    assert courriel["Auto-Submitted"] == "auto-generated"
    texte, page = corps(courriel, "plain"), corps(courriel, "html")
    assert "Rang C,\nplace 12." in texte
    assert "Voir ma place :\nhttps://acme.exemple.ci/places/?a=1&b=2" in texte
    assert "Rang C,<br>place 12." in page
    assert page.count("<p ") == 5
    assert 'href="https://acme.exemple.ci/places/?a=1&amp;b=2"' in page


def test_un_message_part_en_ascii() -> None:
    """Un serveur ancien prend le message sans l'abîmer, et les accents se relisent."""
    texte = "À bientôt, Koné ɛɔŋ."
    courriel = rediger(un_message(texte=texte, sujet="Séance du soir"), AWA, LE)
    assert courriel.as_bytes().isascii()
    assert texte in corps(courriel, "plain")
    assert texte in corps(courriel, "html")


def test_une_saisie_ne_devient_pas_du_code() -> None:
    """Un nom écrit par un visiteur reste du texte."""
    courriel = rediger(un_message(texte="<script>x</script>", sujet="<b>Awa</b>"), AWA, LE)
    assert "<script>" not in corps(courriel, "html")
    assert "<b>Awa" not in corps(courriel, "html")


def test_une_saisie_n_ajoute_pas_d_en_tete() -> None:
    """Un saut de ligne dans l'objet n'ajoute pas un destinataire."""
    courriel = rediger(un_message(sujet="Bonjour\r\nBcc: tous@exemple.ci"), AWA, LE)
    assert courriel["Subject"] == "Bonjour Bcc: tous@exemple.ci"
    assert courriel["Bcc"] is None


@pytest.mark.parametrize(
    "ecart",
    [
        {"sujet": "  "},
        {"texte": ""},
        {"jusqu_a": datetime(2026, 1, 5)},  # noqa: DTZ001 : c'est l'essai.
        {"bouton": {"texte": "Voir", "chemin": "//ailleurs.example"}},
        {"bouton": {"texte": "Voir", "chemin": "https://ailleurs.example"}},
    ],
)
def test_un_message_qui_ne_partirait_pas_est_refuse(ecart: dict[str, object]) -> None:
    """L'erreur sort dans le code qui l'écrit, pas une heure après.

    Args:
        ecart: Ce qui ne va pas.
    """
    with pytest.raises(ValidationError):
        un_message(**ecart)


@pytest.mark.parametrize(("fond", "encre"), [("#ffe066", "#000000"), ("#0b6e4f", "#ffffff")])
def test_le_bouton_se_lit_sur_sa_couleur(
    fond: str, encre: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un jaune clair prend un texte noir, un vert foncé un texte blanc.

    Args:
        fond: Couleur du projet.
        encre: Couleur du texte attendue.
        monkeypatch: Change la couleur du projet.
    """
    monkeypatch.setattr(module_du_message, "COULEUR", fond)
    message = un_message(bouton=Bouton(texte="Voir", chemin="/"))
    page = corps(rediger(message, AWA, LE, "https://exemple.ci/"), "html")
    assert f"background:{fond};color:{encre}" in page


def test_une_couleur_mal_ecrite_se_dit_au_demarrage(monkeypatch: pytest.MonkeyPatch) -> None:
    """« vert » ne se comprend pas partout.

    Args:
        monkeypatch: Change la couleur du projet.
    """
    monkeypatch.setattr(projet, "COULEUR", "vert", raising=False)
    with pytest.raises(ValueError, match="vaut « vert »"):
        module_du_message._lire_la_couleur()  # pyright: ignore[reportPrivateUsage]


# --- La boîte d'envoi ---


def test_un_message_arrive_dans_la_boite() -> None:
    """Il arrive entier, accents compris, après avoir donné le mot de passe."""
    with fausse_boite() as fausse:
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        expedier(boite, rediger(un_message(texte="À bientôt, Koné ɛɔŋ."), boite.expediteur, LE))
    assert fausse.entrees == ["\0theatre\0secret"]
    [recu] = fausse.recus
    assert "À bientôt, Koné ɛɔŋ." in corps(recu, "plain")


def test_la_connexion_se_chiffre(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hors de cette machine, le mot de passe ne passe qu'en chiffré.

    Args:
        tmp_path: Dossier du certificat.
        monkeypatch: Fait passer cette machine pour une autre.
    """
    monkeypatch.setattr(module_de_la_boite, "_ICI", ())
    with fausse_boite(tmp_path) as fausse:
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        expedier(boite, rediger(un_message(), boite.expediteur, LE), contexte=fausse.chiffre)
        with pytest.raises(TravailRefuseError, match="certificat"):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert fausse.chiffrees == len(fausse.recus) == len(fausse.entrees) == 1


def test_un_serveur_distant_sans_chiffrement_est_refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le mot de passe ne part pas en clair.

    Args:
        monkeypatch: Fait passer cette machine pour une autre.
    """
    monkeypatch.setattr(module_de_la_boite, "_ICI", ())
    with fausse_boite() as fausse:
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        with pytest.raises(TravailRefuseError, match="connexion chiffrée"):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert fausse.entrees == []


@pytest.mark.parametrize(
    ("ordre", "reponse", "phrase", "definitif"),
    [
        ("AUTH", "535 5.7.8 non", "refuse ce compte", False),
        ("AUTH", "535 5.7.139 non", "Microsoft 365 refuse les mots de passe", False),
        ("AUTH", "454 trop", "pour le moment", False),
        ("MAIL", "550 non", "adresse de l'expéditeur", False),
        ("RCPT", "550 inconnu", "n'existe sans doute pas", True),
        ("RCPT", "450 plus tard", "maintenant", False),
        ("DATA", "452 quota", "quota", False),
    ],
)
def test_un_refus_se_dit_en_clair(
    ordre: str, reponse: str, phrase: str, *, definitif: bool
) -> None:
    """La phrase dit quoi faire, sans nommer personne.

    Args:
        ordre: Ce que le serveur refuse.
        reponse: Sa réponse.
        phrase: Ce que la page dira.
        definitif: Vrai si recommencer ne sert à rien.
    """
    with fausse_boite() as fausse:
        fausse.refus[ordre] = reponse
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        with pytest.raises(TravailRefuseError, match=phrase) as refus:
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert refus.value.definitif is definitif
    assert AWA not in str(refus.value)


@pytest.mark.parametrize(
    ("serveur", "google"), [("smtp.gmail.com", True), ("smtp.exemple.ci", False)]
)
def test_le_conseil_de_google_ne_va_qu_a_google(serveur: str, *, google: bool) -> None:
    """Ailleurs, il enverrait la personne chercher un réglage qui n'existe pas.

    Args:
        serveur: Celui qui refuse.
        google: Vrai si c'est Google.
    """
    refus = smtplib.SMTPAuthenticationError(535, b"5.7.8 non")
    phrase = expedition._conseiller(refus, serveur)  # pyright: ignore[reportPrivateUsage]
    assert ("mot de passe d'application" in " ".join(phrase.split())) is google


@pytest.mark.parametrize(
    ("entree", "phrase"),
    [("", "ne demande pas de compte"), ("AUTH NTLM", "n'accepte pas l'entrée")],
)
def test_une_boite_mal_reglee_se_dit(entree: str, phrase: str) -> None:
    """Un compte réglé là où il n'en faut pas n'est pas un défaut de chiffrement.

    Args:
        entree: Ce que le serveur annonce.
        phrase: Ce que la page dira.
    """
    with fausse_boite() as fausse:
        fausse.entree = entree
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        with pytest.raises(EntreeRefuseeError, match=phrase):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))


def test_un_mot_de_passe_avec_un_accent_ouvre_la_boite() -> None:
    """« smtplib » ne sait pas l'écrire."""
    with fausse_boite() as fausse:
        boite = une_boite(fausse, compte="théâtre", mot_de_passe="Été-2026")
        expedier(boite, rediger(un_message(), boite.expediteur, LE))
        assert fausse.entrees == ["\0théâtre\0Été-2026"]
        fausse.refus["AUTH"] = "535 non"
        with pytest.raises(EntreeRefuseeError, match="refuse ce compte"):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
        fausse.entree = "AUTH LOGIN"
        with pytest.raises(EntreeRefuseeError, match="n'accepte pas l'entrée"):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert len(fausse.recus) == 1


def test_un_serveur_lent_ne_recoit_le_message_qu_une_fois(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Il cherche un virus avant de répondre : il a déjà le message.

    Args:
        monkeypatch: Raccourcit les attentes d'avant.
    """
    monkeypatch.setattr(expedition, "ATTENTE", 0.3)
    with fausse_boite() as fausse:
        fausse.lenteur = 0.6
        boite = une_boite(fausse)
        expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert len(fausse.recus) == 1


def test_un_adieu_de_travers_ne_renvoie_pas_le_message() -> None:
    """Le message est déjà pris."""
    with fausse_boite() as fausse:
        fausse.refus["QUIT"] = "421 au revoir"
        boite = une_boite(fausse)
        expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert len(fausse.recus) == 1


def test_le_port_de_google_chiffre_d_emblee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le port 465 n'attend pas « STARTTLS », et contrôle aussi le certificat.

    Args:
        tmp_path: Où ranger le certificat.
        monkeypatch: Fait passer le port du test pour 465.
    """
    with fausse_boite(tmp_path, d_emblee=True) as fausse:
        monkeypatch.setattr(expedition, "TLS_DIRECT", fausse.port)
        boite = une_boite(fausse, compte="theatre", mot_de_passe="secret")
        expedier(boite, rediger(un_message(), boite.expediteur, LE), contexte=fausse.chiffre)
        with pytest.raises(TravailRefuseError, match="certificat"):
            expedier(boite, rediger(un_message(), boite.expediteur, LE))
    assert fausse.chiffrees == len(fausse.recus) == 1
    with fausse_boite() as fausse:
        monkeypatch.setattr(expedition, "TLS_DIRECT", fausse.port)
        with pytest.raises(TravailRefuseError, match="Vérifiez le port"):
            expedier(une_boite(fausse), rediger(un_message(), AWA, LE))


@pytest.mark.parametrize(
    ("nom", "juste"),
    [
        ("smtp.exemple.ci", True),
        ("192.168.1.4", True),
        ("::1", True),
        ("smtp.exemple.ci:587", False),
        (":", False),
        ("", False),
        ("a b", False),
    ],
)
def test_le_nom_du_serveur_ne_porte_pas_son_port(nom: str, *, juste: bool) -> None:
    """Le wrapper dit la même chose : voir internal/courriel.

    Args:
        nom: Ce qui est réglé.
        juste: Vrai s'il convient.
    """
    lu = json.dumps({"serveur": nom, "port": 587, "expediteur": AWA})
    if juste:
        assert Boite.lire({"KORA_COURRIEL": lu}) is not None
        return
    with pytest.raises(BoiteInvalideError, match="serveur"):
        Boite.lire({"KORA_COURRIEL": lu})


def test_un_serveur_eteint_se_dit() -> None:
    """Personne n'écoute à cette porte."""
    with fausse_boite() as fausse:
        boite = une_boite(fausse)
    with pytest.raises(TravailRefuseError, match="ne répond pas"):
        expedier(boite, rediger(un_message(), boite.expediteur, LE))


@contextmanager
def faux_microsoft(code: int, reponse: str) -> Generator[tuple[str, list[str]]]:
    """Lance un faux service de connexion.

    Args:
        code: Code de sa réponse.
        reponse: Son contenu.

    Yields:
        Son adresse, et ce qu'il a reçu.
    """
    recus: list[str] = []

    class Service(BaseHTTPRequestHandler):
        """Répond toujours la même chose."""

        def do_POST(self) -> None:
            """Lit la demande et répond."""
            contenu = self.rfile.read(int(self.headers["content-length"])).decode()
            recus.append(f"{self.path} {contenu}")
            self.send_response(code)
            self.end_headers()
            self.wfile.write(reponse.encode())

        def log_message(self, format: str, *args: object) -> None:
            """N'écrit rien.

            Args:
                format: Ce qu'il aurait écrit.
                *args: Ses valeurs.
            """

    with HTTPServer(("127.0.0.1", 0), Service) as serveur:
        fil = threading.Thread(target=serveur.serve_forever, kwargs={"poll_interval": 0.02})
        fil.start()
        try:
            yield f"http://127.0.0.1:{serveur.server_address[1]}", recus
        finally:
            serveur.shutdown()
            fil.join()


ACCES = AccesMicrosoft(locataire="annuaire", application="appli", secret="cle")


def test_microsoft_donne_un_jeton_contre_la_cle() -> None:
    """Le jeton ouvre ensuite la boîte, à la place du mot de passe."""
    with faux_microsoft(200, '{"access_token": "jeton", "expires_in": 3599}') as (adresse, recus):
        jeton = demander_un_jeton(ACCES, adresse=adresse)
    assert (jeton.texte, jeton.duree) == ("jeton", 3599)
    assert recus[0].startswith("/annuaire/oauth2/v2.0/token ")
    assert "client_id=appli" in recus[0]
    with fausse_boite() as fausse:
        boite = une_boite(fausse, compte="theatre@exemple.ci", microsoft=ACCES)
        courriel = rediger(un_message(), boite.expediteur, LE)
        expedier(boite, courriel, jeton=jeton.texte)
    assert fausse.entrees == ["user=theatre@exemple.ci\x01auth=Bearer jeton\x01\x01"]
    assert len(fausse.recus) == 1


@pytest.mark.parametrize(
    ("code", "reponse", "phrase"),
    [(401, "{}", "refuse la clé d'application"), (200, "pas du JSON", "ne répond pas")],
)
def test_un_refus_de_microsoft_se_dit(code: int, reponse: str, phrase: str) -> None:
    """Un secret périmé se reconnaît à la phrase.

    Args:
        code: Code de la réponse.
        reponse: Son contenu.
        phrase: Ce que la page dira.
    """
    with (
        faux_microsoft(code, reponse) as (adresse, _),
        pytest.raises(TravailRefuseError, match=phrase),
    ):
        demander_un_jeton(ACCES, adresse=adresse)


# --- La commande d'essai ---


def test_la_commande_envoie_un_vrai_message() -> None:
    """Le wrapper s'en sert avant d'enregistrer la boîte."""
    with fausse_boite() as fausse:
        reglage = {"KORA_COURRIEL": une_boite(fausse).model_dump_json()}
        assert executer(["essayer", AWA], reglage) == "Message d'essai parti."
        with pytest.raises(SystemExit, match="n'est pas une adresse"):
            executer(["essayer", "awa"], reglage)
    assert fausse.recus[0]["To"] == AWA
    with pytest.raises(SystemExit, match="ne répond pas"):
        executer(["essayer", AWA], reglage)


@pytest.mark.parametrize(
    ("arguments", "reglage", "phrase"),
    [
        ([], "", "python -m app.courriel"),
        (["essayer", AWA], "", "Aucune boîte"),
        (["essayer", AWA], "{}", "ne décrit pas"),
    ],
)
def test_la_commande_dit_ce_qui_manque(arguments: list[str], reglage: str, phrase: str) -> None:
    """Rien ne part, et la raison est montrée.

    Args:
        arguments: Ce qui est tapé.
        reglage: La boîte.
        phrase: Ce qui est montré.
    """
    with pytest.raises(SystemExit, match=phrase):
        executer(arguments, {"KORA_COURRIEL": reglage})


# --- La file ---


class Seance(Forme):
    """Données d'un rappel de séance.

    Attributes:
        email: À qui l'envoyer.
    """

    email: str


async def rappeler(session: AsyncSession, donnees: Seance) -> None:
    """Rappelle une séance, comme le ferait un module.

    Args:
        session: Session de la base.
        donnees: À qui.
    """
    await poste.envoyer(session, a=donnees.email, sujet="Ce soir", texte="Rideau à 20 heures.")


RAPPEL = Travail("theatre.rappel", "Rappeler une séance", Seance, rappeler)


def poster(scene: Scene, **champs: object) -> UUID:
    """Demande l'envoi d'un message chez « acme ».

    Args:
        scene: L'application.
        **champs: Ce qui le distingue.

    Returns:
        Son travail de fond.
    """
    message: dict[str, object] = {"a": AWA, "sujet": "Votre place", "texte": "Rang C."}

    async def faire(base: Base) -> UUID:
        """Le met dans la file.

        Args:
            base: La base ouverte.

        Returns:
            Son travail.
        """
        async with base.session(scene.acme) as session:
            return await poste.envoyer(session, **(message | champs))  # pyright: ignore[reportArgumentType]

    return scene.faire(faire)


def ligne(scene: Scene, travail: UUID) -> LigneDeTravail:
    """Relit un travail de « acme ».

    Args:
        scene: L'application.
        travail: Le travail.

    Returns:
        Sa ligne.
    """

    async def lire(base: Base) -> LigneDeTravail:
        """Lit la ligne.

        Args:
            base: La base ouverte.

        Returns:
            La ligne.
        """
        async with base.session(scene.acme) as session:
            return await session.get_one(LigneDeTravail, (scene.acme, travail))

    return scene.faire(lire)


def test_un_module_envoie_un_message_et_son_test_le_lit(scene: Scene) -> None:
    """Le message ne quitte pas le test, et s'y lit.

    Args:
        scene: L'application.
    """
    scene.travailler(RAPPEL, Seance(email=" awa@exemple.ci "))
    [message] = scene.messages()
    assert (message.a, message.sujet, message.texte) == (AWA, "Ce soir", "Rideau à 20 heures.")
    assert scene.messages(scene.globex) == []


def test_la_file_ne_montre_pas_ce_que_dit_un_message(scene: Scene) -> None:
    """Une sauvegarde volée n'apprend ni à qui il va, ni ce qu'il dit.

    Args:
        scene: L'application.
    """
    travail = poster(scene, texte="Résultat d'analyse")
    donnees = str(ligne(scene, travail).donnees)
    assert "Résultat" not in donnees
    assert "awa" not in donnees


def test_un_pli_ne_se_lit_que_chez_son_client(scene: Scene) -> None:
    """Recopié chez un autre client, il reste fermé.

    Args:
        scene: L'application.
    """
    bureau = Poste(scene.reglages)
    pli = bureau.sceller(un_message(), scene.acme)
    assert bureau.desceller(pli, scene.acme).a == AWA
    with pytest.raises(SecretIllisibleError):
        bureau.desceller(pli, scene.globex)


def servir(
    scene: Scene,
    travail: UUID,
    boite: Boite | None,
    **reglages: Any,  # noqa: ANN401
) -> LigneDeTravail:
    """Fait la file avec l'application livrée, qui envoie pour de vrai.

    Args:
        scene: L'application.
        travail: Le travail attendu.
        boite: Sa boîte d'envoi.
        **reglages: Autres réglages à changer.

    Returns:
        La ligne du travail, une fois un essai fini.
    """
    with scene.ouvrir(ouvriers=True, boite=boite, **reglages):

        def fini() -> bool:
            """Regarde si un essai est fini.

            Returns:
                Vrai s'il l'est.
            """
            lue = ligne(scene, travail)
            return lue.etat != Etat.ATTENTE or lue.erreur is not None

        attendre(fini)
    return ligne(scene, travail)


def test_l_application_livree_envoie_puis_oublie(scene: Scene) -> None:
    """Le message part avec l'adresse du client, et la file n'en garde rien.

    Args:
        scene: L'application.
    """
    travail = poster(scene, bouton=("Voir ma place", "/places/?voir=1"))
    with fausse_boite() as fausse:
        lue = servir(scene, travail, une_boite(fausse), adresse="https://exemple.ci:8443")
    assert (lue.etat, lue.erreur, lue.donnees) == (Etat.FINI, None, {})
    [recu] = fausse.recus
    assert "https://acme.exemple.ci:8443/places/?voir=1" in corps(recu, "plain")


def test_un_seul_client_n_a_pas_de_sous_domaine(scene: Scene) -> None:
    """L'adresse du serveur est alors celle de l'application.

    Args:
        scene: L'application.
    """
    travail = poster(scene, bouton=("Voir ma place", "/places/"))
    with fausse_boite() as fausse:
        servir(scene, travail, une_boite(fausse), resolution="en-tete")
    assert "https://exemple.ci/places/" in corps(fausse.recus[0], "plain")


def test_ce_qui_manque_au_serveur_se_lit_dans_la_page(scene: Scene) -> None:
    """Sans boîte, ou sans domaine, le message attend et dit quoi régler.

    Args:
        scene: L'application.
    """
    lue = servir(scene, poster(scene), None)
    assert (lue.etat, lue.erreur) == (Etat.ATTENTE, SANS_BOITE)
    travail = poster(scene, bouton=("Voir", "/"))
    with fausse_boite() as fausse:
        lue = servir(scene, travail, une_boite(fausse), adresse=None)
    assert (lue.etat, lue.erreur) == (Etat.ATTENTE, SANS_ADRESSE)


def test_une_boite_qui_refuse_son_compte_n_est_pas_harcelee(scene: Scene) -> None:
    """Deux cents messages en attente ne font pas deux cents essais du mot de passe.

    Args:
        scene: L'application.
    """
    travaux = [poster(scene) for _ in range(3)]
    with fausse_boite() as fausse:
        fausse.refus["AUTH"] = "535 non"
        boite = une_boite(fausse, compte="theatre", mot_de_passe="ancien")
        with scene.ouvrir(ouvriers=True, boite=boite):
            attendre(lambda: all(ligne(scene, travail).erreur for travail in travaux))
    # Deux ouvriers à la fois chez un client : ils ont pu demander ensemble.
    assert fausse.ordres.count("AUTH") <= 2
    assert {ligne(scene, travail).erreur for travail in travaux} == {
        "La boîte d'envoi refuse ce compte ou ce mot de passe."
    }


def test_un_arret_laisse_partir_le_message_en_cours(scene: Scene) -> None:
    """Coupé, il partirait encore une fois au démarrage.

    Args:
        scene: L'application.
    """
    travail = poster(scene)
    with fausse_boite() as fausse:
        fausse.lenteur = 1
        with scene.ouvrir(ouvriers=True, boite=une_boite(fausse)):
            attendre(lambda: fausse.recus != [])
    assert ligne(scene, travail).etat == Etat.FINI
    assert len(fausse.recus) == 1


def test_une_adresse_qui_n_existe_pas_n_est_pas_reessayee(scene: Scene) -> None:
    """Une personne décide : corriger la fiche, ou abandonner.

    Args:
        scene: L'application.
    """
    travail = poster(scene)
    with fausse_boite() as fausse:
        fausse.refus["RCPT"] = "550 inconnu"
        lue = servir(scene, travail, une_boite(fausse))
    assert (lue.etat, lue.essais) == (Etat.ECHEC, 1)
    assert lue.donnees


@pytest.mark.parametrize("developpement", [True, False])
def test_une_faute_de_frappe_n_arrete_que_son_message(scene: Scene, developpement: bool) -> None:
    """La fiche s'enregistre, et les autres personnes sont prévenues.

    Args:
        scene: L'application.
        developpement: Vrai sous « kora dev », qui montre la même chose.
    """
    faute, juste = poster(scene, a="koffi@"), poster(scene)
    with fausse_boite() as fausse:
        boite = une_boite(fausse)
        refusee = servir(scene, faute, boite, developpement=developpement)
        lue = servir(scene, juste, boite, developpement=developpement)
    assert (refusee.etat, refusee.erreur) == (Etat.ECHEC, ADRESSE_FAUSSE)
    assert lue.etat == Etat.FINI


@pytest.mark.parametrize(
    ("accueil", "recus"), [("220 poste Mailpit ESMTP Service ready", 1), ("220 smtp.exemple.ci", 0)]
)
def test_sous_kora_dev_seul_mailpit_recoit(scene: Scene, accueil: str, recus: int) -> None:
    """Un vrai serveur d'e-mails sur le même port ne reçoit rien : il livrerait.

    Args:
        scene: L'application.
        accueil: Première phrase du serveur.
        recus: Nombre de messages attendus chez lui.
    """
    travail = poster(scene, bouton=("Voir ma place", "/places/?voir=1"))
    with fausse_boite() as fausse:
        fausse.accueil = accueil
        lue = servir(
            scene, travail, une_boite(fausse), developpement=True, adresse="http://127.0.0.1:8080"
        )
    assert (lue.etat, lue.erreur) == (Etat.FINI, None)
    assert len(fausse.recus) == recus
    for recu in fausse.recus:
        assert "http://acme.localhost:8080/places/?voir=1" in corps(recu, "plain")


def test_sous_kora_dev_une_boite_d_ailleurs_ne_sert_pas(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La boîte de l'équipe, restée dans l'environnement, n'écrit à personne.

    Args:
        scene: L'application.
        monkeypatch: Pour compter les connexions.
    """
    joints: list[str] = []

    def joindre(boite: Boite, courriel: EmailMessage, *, jeton: str | None = None) -> None:
        """Retient un envoi au lieu de le faire.

        Args:
            boite: La boîte jointe.
            courriel: Le message.
            jeton: Celui de Microsoft.
        """
        joints.append(f"{boite.serveur} {courriel['To']} {jeton}")

    monkeypatch.setattr("app.courriel.poste.montrer", joindre)
    monkeypatch.setattr("app.courriel.poste.expedier", joindre)
    ailleurs = Boite(serveur="smtp.exemple.ci", port=587, expediteur="theatre@exemple.ci")
    lue = servir(scene, poster(scene), ailleurs, developpement=True)
    assert (lue.etat, joints) == (Etat.FINI, [])


def test_mailpit_arrete_ou_en_refus_ne_gene_pas(scene: Scene) -> None:
    """Le message se lit toujours dans la page « Travaux ».

    Args:
        scene: L'application.
    """
    refuse, perdu = poster(scene), poster(scene)
    with fausse_boite() as fausse:
        fausse.accueil = "220 Mailpit"
        fausse.refus["DATA"] = "552 trop lourd"
        boite = une_boite(fausse)
        assert servir(scene, refuse, boite, developpement=True).etat == Etat.FINI
    assert servir(scene, perdu, boite, developpement=True).etat == Etat.FINI
    assert fausse.recus == []


def test_un_objet_trop_long_est_coupe() -> None:
    """Un titre de film sans fin n'empêche pas d'enregistrer la place."""
    message = un_message(sujet="Votre place pour " + "Le Retour " * 40)
    assert len(message.sujet) <= 200
    assert message.sujet.endswith("…")


def test_un_rappel_ne_part_pas_apres_sa_date(scene: Scene, horloge: Horloge) -> None:
    """Resté dans la file pendant une panne, il n'a plus de sens.

    Args:
        scene: L'application.
        horloge: L'heure du test.
    """
    travail = poster(scene, jusqu_a=horloge.heure + timedelta(hours=1))
    horloge.avancer(timedelta(hours=2))
    with fausse_boite() as fausse:
        lue = servir(scene, travail, une_boite(fausse))
    assert (lue.etat, lue.erreur) == (Etat.ECHEC, PERIME)
    assert fausse.recus == []


def test_un_secret_change_se_dit(scene: Scene) -> None:
    """Le message ne se lit plus, et personne n'attend en vain.

    Args:
        scene: L'application.
    """
    travail = poster(scene)
    autre = scene.reglages.secret[::-1]
    with fausse_boite() as fausse:
        lue = servir(scene, travail, une_boite(fausse), secret=autre)
    assert (lue.etat, lue.erreur) == (Etat.ECHEC, ILLISIBLE)


def test_le_jeton_de_microsoft_resert(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deux messages n'en demandent qu'un.

    Args:
        scene: L'application.
        monkeypatch: Remplace Microsoft.
    """
    demandes: list[AccesMicrosoft] = []

    def donner(acces: AccesMicrosoft) -> Jeton:
        """Donne un jeton d'une heure.

        Args:
            acces: La clé.

        Returns:
            Le jeton.
        """
        demandes.append(acces)
        return Jeton("jeton", 3600)

    monkeypatch.setattr(poste, "demander_un_jeton", donner)
    premier, second = poster(scene), poster(scene)
    with fausse_boite() as fausse:
        boite = une_boite(fausse, compte="theatre@exemple.ci", microsoft=ACCES)
        servir(scene, premier, boite)
        demandes.clear()
        servir(scene, second, boite)
    assert len(fausse.recus) == 2
    assert len(demandes) <= 1


def test_le_code_peut_demander_si_un_message_partirait(scene: Scene) -> None:
    """Sans boîte, une page propose autre chose qu'un e-mail.

    Args:
        scene: L'application.
    """
    vus: list[bool] = []

    async def demander(session: AsyncSession, _: Seance) -> None:
        """Pose la question.

        Args:
            session: Session de la base.
            _: Rien d'utile.
        """
        vus.append(poste.est_ouvert(session))

    scene.travailler(Travail("theatre.question", "Demander", Seance, demander), Seance(email=AWA))
    assert vus == [True]
    assert not Poste(scene.reglages).ouvert


# --- La page « Travaux » ---


def test_kora_dev_montre_le_message_et_n_envoie_rien(scene: Scene) -> None:
    """Le développeur lit ce que la personne recevrait, et suit le bouton.

    Args:
        scene: L'application.
    """
    scene.inscrire(role=ADMINISTRATEUR)
    travail = poster(scene, bouton=("Voir ma place", "/places/"))
    module = Module("Théâtre", (), APIRouter(), travaux=(RAPPEL,))
    with (
        fausse_boite() as fausse,
        scene.ouvrir(
            modules=[module],
            developpement=True,
            boite=une_boite(fausse),
            adresse="http://127.0.0.1:8080",
        ) as visite,
    ):
        connecter(visite)
        assert scene.faire_les_travaux() == 1
        [vu] = visite.get("/api/travaux?voir=termines").json()["elements"]
        assert (vu["titre"], vu["a_lire"]) == ("Envoyer un e-mail", True)
        lu = visite.get(f"/api/travaux/{travail}/message").json()
        assert visite.get(f"/api/travaux/{uuid7()}/message").status_code == 404
    assert lu == {
        "a": AWA,
        "sujet": "Votre place",
        "texte": "Rang C.",
        "bouton": "Voir ma place",
        "page": "http://acme.localhost:8080/places/",
    }
    assert fausse.recus == []


def test_un_serveur_ne_montre_aucun_message(scene: Scene, horloge: Horloge) -> None:
    """Un message est à la personne qui le reçoit, pas à qui suit les travaux.

    Args:
        scene: L'application.
        horloge: L'heure du test.
    """
    scene.inscrire(role=ADMINISTRATEUR)
    travail = poster(scene)
    with scene.ouvrir() as visite:
        connecter(visite)
        proteger(visite, horloge)
        [vu] = visite.get("/api/travaux?voir=a_venir").json()["elements"]
        assert vu["a_lire"] is False
        assert visite.get(f"/api/travaux/{travail}/message").status_code == 404


def test_le_nom_du_client_ne_dit_rien_des_autres(scene: Scene) -> None:
    """La fonction de la base ne répond que pour le client servi.

    Args:
        scene: L'application.
    """

    async def lire(base: Base) -> list[str | None]:
        """Demande le nom chez chacun.

        Args:
            base: La base ouverte.

        Returns:
            Les noms.
        """
        noms: list[str | None] = []
        for client in (scene.acme, scene.globex, UUID(int=0)):
            async with base.session(client) as session:
                noms.append(await session.scalar(sa.text("select public.kora_nom_du_client()")))
        return noms

    assert scene.faire(lire) == ["acme", "globex", None]
