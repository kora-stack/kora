"""Réponses d'erreur, et ce que le terminal en dit."""

import logging
from datetime import date
from decimal import Decimal
from typing import Annotated
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.base.evenements import SuiteRefuseeError
from app.base.verrous import VALIDEE, VerrouilleError
from app.contrats.commun import Probleme
from app.erreurs import VERROU
from app.reglages import Reglages
from app.saisie import Controle, SaisieRefuseeError
from tests.donnees import SECRET, socle


class Saisie(BaseModel):
    """Un champ de chaque sorte, avec les limites qu'un module leur donne.

    Attributes:
        texte: Un texte.
        entier: Un nombre entier.
        montant: Une somme d'argent.
        jour: Une date.
        oui: Un oui ou un non.
        numero: Un identifiant.
        taux: Un nombre entre deux bornes exclues.
        liste: Une liste.
        objet: Un objet.
    """

    model_config = ConfigDict(extra="forbid")

    texte: Annotated[str, Field(min_length=1, max_length=5)] = "a"
    entier: Annotated[int, Field(ge=-10, le=10)] = 0
    montant: Annotated[Decimal, Field(max_digits=5, decimal_places=2)] = Decimal(0)
    jour: date | None = None
    oui: bool = False
    numero: UUID | None = None
    taux: Annotated[int, Field(gt=0, lt=10)] = 1
    liste: Annotated[list[str], Field(min_length=1, max_length=2)] = ["a"]
    objet: dict[str, str] = {}


@pytest.mark.parametrize(
    ("champ", "valeur", "phrase"),
    [
        ("texte", "", "Ce champ est obligatoire."),
        ("texte", "abcdef", "5 caractères au plus."),
        ("texte", 3, "Un texte est attendu."),
        ("entier", "douze", "Un nombre entier est attendu."),
        ("entier", 1.5, "Un nombre entier est attendu."),
        ("entier", None, "Un nombre entier est attendu."),
        ("entier", 11, "10 au plus."),
        ("entier", -11, "-10 au moins."),
        ("montant", "douze", "Un nombre est attendu."),
        ("montant", "NaN", "Un nombre est attendu."),
        ("montant", [], "Un nombre est attendu."),
        ("montant", "1.005", "2 chiffres au plus après la virgule."),
        ("montant", "1000", "Ce nombre est trop grand."),
        ("montant", "123456", "Ce nombre a trop de chiffres."),
        ("montant", "0.33333333333333333", "Ce nombre a trop de chiffres."),
        ("jour", "31/12/2026", "Une date est attendue."),
        ("jour", "2026-02-30", "Une date est attendue."),
        ("jour", "2026-12-31T10:00:00", "Une date est attendue."),
        ("jour", [], "Une date est attendue."),
        ("oui", "peut-être", "Un oui ou un non est attendu."),
        ("oui", None, "Un oui ou un non est attendu."),
        ("numero", "12", "Un identifiant est attendu."),
        ("numero", 12, "Un identifiant est attendu."),
        ("taux", 0, "Plus de 0."),
        ("taux", 10, "Moins de 10."),
        ("liste", "a", "Une liste est attendue."),
        ("liste", [], "Choisissez-en au moins 1."),
        ("liste", ["a", "b", "c"], "Choisissez-en au plus 2."),
        ("objet", "a", "Un objet est attendu."),
        ("autre", 1, "Ce champ n'existe pas."),
    ],
)
def test_un_champ_refuse_le_dit_en_francais(
    api: FastAPI, client: TestClient, champ: str, valeur: object, phrase: str
) -> None:
    @api.post("/api/saisie")
    async def saisir(saisie: Saisie) -> None:  # pyright: ignore[reportUnusedFunction]
        """Reçoit une saisie et n'en fait rien.

        Args:
            saisie: Ce qui est envoyé.
        """
        _ = saisie

    reponse = client.post("/api/saisie", json={champ: valeur})

    assert reponse.status_code == 422, reponse.text
    erreurs = probleme(reponse.content).erreurs or []
    assert [(e.champ, e.message) for e in erreurs] == [(f"body.{champ}", phrase)]


@pytest.mark.parametrize(
    ("envoi", "phrase"),
    [
        ("{", "Le contenu n'est pas du JSON bien écrit."),
        ("3", "Un objet est attendu."),
        ('{"texte": "\\ud800"}', "Ce texte contient un caractère interdit."),
    ],
)
def test_un_contenu_illisible_le_dit_en_francais(
    api: FastAPI, client: TestClient, envoi: str, phrase: str
) -> None:
    @api.post("/api/saisie")
    async def saisir(saisie: Saisie) -> None:  # pyright: ignore[reportUnusedFunction]
        """Reçoit une saisie et n'en fait rien.

        Args:
            saisie: Ce qui est envoyé.
        """
        _ = saisie

    json = {"Content-Type": "application/json"}
    reponse = client.post("/api/saisie", content=envoi, headers=json)

    assert [e.message for e in probleme(reponse.content).erreurs or []] == [phrase]


def test_un_nombre_sans_fin_le_dit_en_francais(api: FastAPI, client: TestClient) -> None:
    @api.post("/api/saisie")
    async def saisir(saisie: Saisie) -> None:  # pyright: ignore[reportUnusedFunction]
        """Reçoit une saisie et n'en fait rien.

        Args:
            saisie: Ce qui est envoyé.
        """
        _ = saisie

    envoi = '{"entier": ' + "9" * 5000 + "}"
    reponse = client.post(
        "/api/saisie", content=envoi, headers={"Content-Type": "application/json"}
    )

    assert reponse.status_code == 400
    assert probleme(reponse.content).detail == "Le contenu envoyé est illisible."


class Facture(BaseModel):
    """Donnée d'exemple, pour essayer un refus.

    Attributes:
        montant: Montant, en décimal comme toute somme d'argent.
    """

    # Comme les contrats : un champ inconnu est refusé, et nommé dans le journal.
    model_config = ConfigDict(extra="forbid")

    montant: Decimal


def probleme(reponse_json: bytes) -> Probleme:
    """Lit une réponse d'erreur, et vérifie au passage qu'elle suit le contrat.

    Args:
        reponse_json: Corps de la réponse.

    Returns:
        Le problème décrit par la réponse.
    """
    return Probleme.model_validate_json(reponse_json)


def ajouter_routes(api: FastAPI) -> None:
    """Ajoute une route qui tombe en panne et une autre qui attend des données.

    Args:
        api: API à compléter : « GET /api/panne » et « POST /api/factures ».
    """

    @api.get("/api/panne")
    async def panne() -> None:  # pyright: ignore[reportUnusedFunction]
        """Échoue toujours, par une division par zéro."""
        diviseur = 0
        _ = 1 / diviseur

    @api.post("/api/factures")
    async def facturer(facture: Facture) -> None:  # pyright: ignore[reportUnusedFunction]
        """Reçoit une facture et n'en fait rien.

        Args:
            facture: Facture envoyée, déjà contrôlée par FastAPI.
        """
        _ = facture


@pytest.mark.parametrize("chemin", ["/api/inconnue", "/api", "/api/"])
def test_une_adresse_inconnue_de_l_api_rend_une_erreur_en_json(
    client: TestClient, chemin: str
) -> None:
    # Même à un navigateur, qui demande une page.
    reponse = client.get(chemin, headers={"accept": "text/html"})

    assert reponse.status_code == 404
    assert reponse.headers["content-type"] == "application/problem+json"
    recu = probleme(reponse.content)
    assert (recu.type, recu.title, recu.status) == ("about:blank", "Introuvable", 404)


def test_une_methode_non_admise_le_dit_et_nomme_les_autres(client: TestClient) -> None:
    reponse = client.post("/api/etat")

    assert reponse.status_code == 405
    assert reponse.headers["allow"] == "GET"
    assert probleme(reponse.content).title == "Méthode non admise"


def test_une_donnee_refusee_nomme_le_champ(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    ajouter_routes(api)

    with caplog.at_level(logging.WARNING, "app"):
        reponse = client.post("/api/factures", json={"montant": "douze"})

    assert reponse.status_code == 422
    recu = probleme(reponse.content)
    assert recu.erreurs is not None
    assert [e.champ for e in recu.erreurs] == ["body.montant"]
    # La valeur refusée n'est pas répétée : ce peut être un mot de passe.
    assert "douze" not in reponse.text
    assert "POST /api/factures" in caplog.text
    assert "body.montant : " in caplog.text


def test_le_journal_ne_recoit_pas_la_date_que_la_phrase_montre(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    @api.post("/api/dossiers/{par}")
    def dossier(par: str) -> None:
        """Refuse un vaccin daté d'avant la naissance, qui peut être réservée.

        Args:
            par: « abonne » pour que le refus vienne d'un module qui écoute.

        Raises:
            SaisieRefuseeError: Le vaccin vient trop tôt.
            SuiteRefuseeError: La même chose, chez l'abonné.
        """
        naissance = date(1987, 4, 23)
        controle = Controle()
        controle.suivre("vaccin", date(1980, 1, 1), naissance, "Né le")
        try:
            controle.finir()
        except SaisieRefuseeError as refus:
            if par == "abonne":
                raise SuiteRefuseeError("Dossiers", refus) from None
            raise

    with caplog.at_level(logging.WARNING, "app"):
        directe = client.post("/api/dossiers/personne")
        suite = client.post("/api/dossiers/abonne")

    # Celui qui a saisi les deux dates les lit. Celui d'un autre module n'a peut-être pas ce droit.
    recu = probleme(directe.content)
    assert recu.erreurs is not None
    assert recu.erreurs[0].message == "Donnez une date après « Né le » (23/04/1987)."
    assert suite.status_code == 409
    assert "vaccin : Cette date vient trop tôt après « Né le »." in suite.text
    assert "1987" not in suite.text
    assert caplog.text.count("vaccin : Cette date vient trop tôt après « Né le ».") == 2
    assert "1987" not in caplog.text


def test_deux_refus_du_meme_champ_vont_tous_deux_au_journal(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    @api.post("/api/codes")
    def coder() -> None:
        """Refuse un code pour deux raisons.

        Raises:
            RequestValidationError: Trop court, et d'une autre forme.
        """
        lieu = {"loc": ("body", "code"), "input": "ab", "msg": ""}
        raise RequestValidationError(
            [
                lieu | {"type": "string_too_short", "ctx": {"min_length": 3}},
                lieu | {"type": "int_parsing"},
            ]
        )

    with caplog.at_level(logging.WARNING, "app"):
        recu = probleme(client.post("/api/codes").content)

    assert recu.erreurs is not None
    assert len({erreur.message for erreur in recu.erreurs}) == 2
    for erreur in recu.erreurs:
        assert f"body.code : {erreur.message}" in caplog.text


def test_le_nom_d_un_champ_invente_ne_trompe_pas_le_journal(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    ajouter_routes(api)

    # Un début de séquence de terminal cacherait la suite ; un saut de ligne inventerait une erreur.
    with caplog.at_level(logging.WARNING, "app"):
        reponse = client.post("/api/factures", json={"montant": 1, "a\x1b]\nERREUR": 1})

    assert reponse.status_code == 422
    assert "body.a\\x1b]\\nERREUR : " in caplog.text
    assert "\x1b" not in caplog.text


def test_le_refus_d_un_module_qui_ecoute_n_accuse_aucun_champ_de_la_page(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    @api.post("/api/metier")
    def metier() -> None:
        """Refuse comme le métier d'un abonné.

        Raises:
            SuiteRefuseeError: Toujours.
        """
        raise SuiteRefuseeError("Relances", SaisieRefuseeError({"client": "Il n'existe plus."}))

    @api.post("/api/forme")
    def forme() -> None:
        """Refuse comme la forme de ce qu'un abonné enregistre.

        Raises:
            SuiteRefuseeError: Toujours.
        """
        try:
            Saisie(texte="abcdef")
        except ValidationError as refus:
            raise SuiteRefuseeError("Relances", refus) from None

    @api.post("/api/verrou")
    def verrou() -> None:
        """Refuse comme un élément validé, qu'un abonné voudrait changer.

        Raises:
            SuiteRefuseeError: Toujours.
        """
        raise SuiteRefuseeError("Relances", VerrouilleError(VALIDEE))

    for adresse, raison in (
        ("/api/metier", "client : Il n'existe plus."),
        ("/api/verrou", "Cet élément est validé : il ne change plus."),
        ("/api/forme", "texte : 5 caractères au plus."),
    ):
        with caplog.at_level(logging.WARNING, "app"):
            reponse = client.post(adresse)
        recu = probleme(reponse.content)
        # Une page met « erreurs » sous ses propres champs : la personne chercherait en vain.
        assert (reponse.status_code, recu.erreurs) == (409, None)
        assert recu.detail == (
            "Rien n'a été enregistré : « Relances » suit ce changement, et ne l'accepte pas. "
            + raison
        )
        assert raison in caplog.text
        assert f"POST {adresse}" in caplog.text


def test_un_element_valide_repond_409(api: FastAPI, client: TestClient) -> None:
    @api.post("/api/verrou")
    def verrou() -> None:
        """Refuse comme la base, quand l'élément est validé.

        Raises:
            VerrouilleError: Toujours.
        """
        raise VerrouilleError(VALIDEE)

    reponse = client.post("/api/verrou")
    recu = probleme(reponse.content)
    assert (reponse.status_code, recu.type) == (409, VERROU)
    assert recu.detail == "Cet élément est validé : il ne change plus."


def test_une_erreur_interne_ne_montre_rien_mais_donne_sa_reference(
    api: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    ajouter_routes(api)

    with caplog.at_level(logging.ERROR, "app"):
        reponse = client.get("/api/panne")

    assert reponse.status_code == 500
    recu = probleme(reponse.content)
    # Le client ne voit rien de la cause, seulement la référence.
    assert "division" not in reponse.text
    assert recu.reference is not None
    assert recu.reference in recu.detail
    # Chez le client, le journal garde la trace complète et la référence.
    assert recu.reference in caplog.text
    assert "Traceback" in caplog.text
    assert "ZeroDivisionError" in caplog.text
    # La suite est décalée : la page « Journaux » garde ainsi l'erreur entière, message compris.
    premiere, *suite = caplog.records[-1].getMessage().split("\n")
    assert recu.reference in premiere
    assert suite
    assert all(ligne.startswith("  ") for ligne in suite)


@pytest.mark.parametrize("trace", [False, True])
def test_en_developpement_le_terminal_montre_la_ligne(
    caplog: pytest.LogCaptureFixture, trace: bool
) -> None:
    api = socle(Reglages(hote="127.0.0.1", port=1, secret=SECRET, developpement=True, trace=trace))
    ajouter_routes(api)

    with caplog.at_level(logging.ERROR, "app"):
        reponse = TestClient(api).get("/api/panne")

    assert reponse.status_code == 500
    assert "✗ Erreur sur GET /api/panne" in caplog.text
    assert "backend/tests/test_erreurs.py:" in caplog.text
    assert "_ = 1 / diviseur" in caplog.text
    assert ("Traceback" in caplog.text) is trace
    assert ("kora dev --trace" in caplog.text) is not trace
