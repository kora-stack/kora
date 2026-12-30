"""Contrôle de ce qu'une personne a saisi, sans base ni web."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import horloge
from app.contrats.commun import Probleme
from app.saisie import Controle, SaisieRefuseeError

INTERDIT = "Ce texte contient un caractère interdit."
TROP_GRAND = "Ce nombre est trop grand."
CENTIMES = "2 chiffres au plus après la virgule."


class Allergie(StrEnum):
    """Les allergies qu'un contrat propose."""

    LAIT = "lait"
    ARACHIDE = "arachide"
    POLLEN = "pollen"


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [("  FAC-1 ", "FAC-1"), ("Côte d’Ivoire", "Côte d’Ivoire"), ("e\u0301te\u0301", "été")],
)
def test_un_texte_est_nettoye(saisi: str, garde: str) -> None:
    controle = Controle()
    assert controle.texte("numero", saisi) == garde
    assert controle.texte_facultatif("numero", saisi) == garde
    controle.finir()


@pytest.mark.parametrize("vide", ["", "   ", "\u00a0", "\u200b", "\u200b \u200b"])
def test_un_texte_vide_est_refuse_sauf_s_il_est_facultatif(vide: str) -> None:
    controle = Controle()
    assert controle.texte_facultatif("client", vide) is None
    assert controle.texte_facultatif("client", None) is None
    controle.finir()
    controle.texte("numero", vide)
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"numero": "Ce champ est obligatoire."}


@pytest.mark.parametrize("saisi", ["a\nb", "a\x00b", "a\tb", "a\x7fb", "a\ud800b"])
def test_un_caractere_de_controle_est_refuse(saisi: str) -> None:
    controle = Controle()
    controle.texte("numero", saisi)
    controle.texte_facultatif("client", saisi)
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"numero": INTERDIT, "client": INTERDIT}


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [
        ("  un\ndeux ", "un\ndeux"),
        ("un\r\n\r\ndeux\rtrois", "un\n\ndeux\ntrois"),
        ("a\tb", "a\tb"),
        ("e\u0301te\u0301", "été"),
    ],
)
def test_un_texte_long_garde_ses_lignes(saisi: str, garde: str) -> None:
    controle = Controle()
    assert controle.texte_long("remarque", saisi) == garde
    assert controle.texte_long_facultatif("remarque", saisi) == garde
    controle.finir()


def test_un_texte_long_vide_ou_interdit_est_refuse() -> None:
    controle = Controle()
    assert controle.texte_long_facultatif("suite", None) is None
    assert controle.texte_long_facultatif("suite", " \r\n\u200b\n") is None
    controle.finir()
    controle.texte_long("remarque", "\n \n")
    controle.texte_long("motif", "a\x00\nb")
    controle.texte_long_facultatif("suite", "a\x7f")
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {
        "remarque": "Ce champ est obligatoire.",
        "motif": INTERDIT,
        "suite": INTERDIT,
    }


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [
        ("1250.5", "1250.50"),
        ("1250.500", "1250.50"),
        ("-3", "-3.00"),
        ("-0", "0.00"),
        ("1e3", "1000.00"),
        ("999999999999.99", "999999999999.99"),
    ],
)
def test_une_somme_garde_ses_centimes(saisi: str, garde: str) -> None:
    controle = Controle()
    assert str(controle.argent("montant", Decimal(saisi))) == garde
    controle.finir()


@pytest.mark.parametrize(
    ("saisi", "raison"),
    [
        ("0.005", CENTIMES),
        ("999999999999.991", CENTIMES),
        ("1000000000000", TROP_GRAND),
        ("-1000000000000", TROP_GRAND),
        ("1e40", TROP_GRAND),
        # Au-delà de ce que Python sait calculer.
        ("1e1000000", TROP_GRAND),
        ("-1e999999999999999999", TROP_GRAND),
        ("1e-1000000", CENTIMES),
    ],
)
def test_une_somme_n_est_jamais_arrondie(saisi: str, raison: str) -> None:
    controle = Controle()
    controle.argent("montant", Decimal(saisi))
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"montant": raison}


def test_plusieurs_choix_se_rangent_dans_l_ordre_du_contrat() -> None:
    controle = Controle()
    envoyes = [Allergie.POLLEN, Allergie.LAIT, Allergie.POLLEN]
    ranges = [Allergie.LAIT, Allergie.POLLEN]
    assert controle.plusieurs("allergies", envoyes) == ranges
    assert controle.plusieurs_facultatif("allergies", envoyes) == ranges
    # Rien de coché s'écrit d'une seule façon.
    assert controle.plusieurs_facultatif("allergies", list[Allergie]()) is None
    assert controle.plusieurs_facultatif("allergies", None) is None
    controle.finir()


def test_plusieurs_choix_obligatoires_en_demandent_un() -> None:
    controle = Controle()
    controle.plusieurs("allergies", list[Allergie]())
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"allergies": "Cochez au moins un choix."}


def test_une_somme_facultative_peut_manquer() -> None:
    controle = Controle()
    assert controle.argent("remise", None) is None
    controle.finir()


def test_l_api_nomme_chaque_champ_refuse(api: FastAPI, client: TestClient) -> None:
    @api.post("/api/refus")
    async def refuser() -> None:  # pyright: ignore[reportUnusedFunction]
        """Refuse deux champs, dont un par une règle du module."""
        controle = Controle()
        controle.texte("numero", "")
        controle.refuser("echeance", "Cette date est passée.")
        controle.finir()

    reponse = client.post("/api/refus")

    assert reponse.status_code == 422
    probleme = Probleme.model_validate_json(reponse.content)
    assert [(e.champ, e.message) for e in probleme.erreurs or []] == [
        ("body.numero", "Ce champ est obligatoire."),
        ("body.echeance", "Cette date est passée."),
    ]


@pytest.mark.parametrize(
    ("saisi", "decimales", "garde"),
    [("37.8", 1, "37.8"), ("12.5", 3, "12.500"), ("-18", 1, "-18.0"), ("-0", 2, "0.00")],
)
def test_un_nombre_garde_ses_decimales(saisi: str, decimales: int, garde: str) -> None:
    controle = Controle()
    assert str(controle.nombre("poids", Decimal(saisi), decimales)) == garde
    assert controle.nombre("poids", None, decimales) is None
    controle.finir()


@pytest.mark.parametrize(
    ("saisi", "decimales", "raison"),
    [
        ("37.85", 1, "1 chiffre au plus après la virgule."),
        ("1.2345", 3, "3 chiffres au plus après la virgule."),
        ("1E+13", 1, "Ce nombre est trop grand."),
        ("1E+11", 3, "Ce nombre est trop grand."),
    ],
)
def test_un_nombre_trop_precis_ou_trop_grand_est_refuse(
    saisi: str, decimales: int, raison: str
) -> None:
    controle = Controle()
    controle.nombre("poids", Decimal(saisi), decimales)
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"poids": raison}


@pytest.mark.parametrize(
    ("minimum", "maximum", "admis", "refuses", "raison"),
    [
        (0, 50, (0, 12, 50, None), (-1, 51), "Entre 0 et 50."),
        (18, None, (18, 900), (17, -18), "18 au moins."),
        (None, -10, (-10, -400), (-9, 0), "-10 au plus."),
        ("36.5", 42, ("36.5", "42.0"), ("36.4", "42.1"), "Entre 36,5 et 42."),
        (0, "1250.50", ("0.00", "1250.50"), ("-0.01", "1250.51"), "Entre 0 et 1\u202f250,50."),
        ("-0.5", None, ("-0.5", 0), ("-0.6", -1), "-0,5 au moins."),
        (-1250000, None, (-1250000,), (-1250001,), "-1\u202f250\u202f000 au moins."),
    ],
)
def test_un_nombre_reste_entre_ses_bornes(
    minimum: int | str | None,
    maximum: int | str | None,
    admis: tuple[int | str | None, ...],
    refuses: tuple[int | str, ...],
    raison: str,
) -> None:
    controle = Controle()
    for valeur in admis:
        nombre = Decimal(valeur) if isinstance(valeur, str) else valeur
        controle.borner("remise", nombre, minimum=minimum, maximum=maximum)
    controle.finir()
    for valeur in refuses:
        nombre = Decimal(valeur) if isinstance(valeur, str) else valeur
        controle = Controle()
        controle.borner("remise", nombre, minimum=minimum, maximum=maximum)
        with pytest.raises(SaisieRefuseeError) as refus:
            controle.finir()
        assert refus.value.refus == {"remise": raison}


ARRIVEE = date(2027, 3, 12)
SEANCE = datetime(2027, 3, 12, 20, 30)  # noqa: DTZ001


@pytest.mark.parametrize(
    ("valeur", "autre", "meme_jour", "raison"),
    [
        (date(2027, 3, 13), ARRIVEE, False, None),
        (ARRIVEE, ARRIVEE, False, "Donnez une date après « Arrivée » (12/03/2027)."),
        (date(2027, 3, 11), ARRIVEE, False, "Donnez une date après « Arrivée » (12/03/2027)."),
        (ARRIVEE, ARRIVEE, True, None),
        (
            date(2027, 3, 11),
            ARRIVEE,
            True,
            "Donnez une date à partir de « Arrivée » (12/03/2027) : le même jour ou plus tard.",
        ),
        (SEANCE + timedelta(minutes=1), SEANCE, False, None),
        (
            SEANCE,
            SEANCE,
            False,
            "Donnez une date après « Arrivée » (12/03/2027 à 20\u00a0h\u00a030).",
        ),
        (SEANCE, SEANCE, True, None),
        (
            SEANCE - timedelta(minutes=1),
            SEANCE,
            True,
            "Donnez une date à partir de « Arrivée » (12/03/2027 à 20\u00a0h\u00a030) : "
            "au même moment ou plus tard.",
        ),
        # La règle attend l'autre date.
        (None, ARRIVEE, False, None),
        (ARRIVEE, None, False, None),
    ],
)
def test_une_date_en_suit_une_autre(
    valeur: date | None, autre: date | None, meme_jour: bool, raison: str | None
) -> None:
    controle = Controle()
    controle.suivre("depart", valeur, autre, "Arrivée", meme_jour=meme_jour)
    if raison is None:
        controle.finir()
        return
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"depart": raison}
    # Le journal se lit par d'autres : il ne reçoit aucune des deux dates.
    assert refus.value.au_journal == {"depart": "Cette date vient trop tôt après « Arrivée »."}


def test_un_champ_deja_refuse_garde_sa_phrase_au_journal() -> None:
    controle = Controle()
    controle.refuser("depart", "L'hôtel est fermé.")
    controle.suivre("depart", ARRIVEE, ARRIVEE, "Arrivée")
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == refus.value.au_journal == {"depart": "L'hôtel est fermé."}


def test_une_heure_qui_n_existe_pas_ce_jour_la_est_refusee(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(horloge, "_lieu", ZoneInfo("Europe/Paris"))
    controle = Controle()
    seance = datetime(2026, 3, 12, 20, 30)  # noqa: DTZ001
    assert controle.date_heure("seance", seance) == seance
    assert controle.date_heure("seance", None) is None
    controle.finir()
    controle.date_heure("seance", datetime(2026, 3, 29, 2, 30))  # noqa: DTZ001
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert "horloges avancent" in refus.value.refus["seance"]


@pytest.mark.parametrize("bout", [datetime.min, datetime(9999, 12, 31, 23, 30)])  # noqa: DTZ001, DTZ901
def test_une_date_au_bout_du_calendrier_est_refusee(bout: datetime) -> None:
    controle = Controle()
    controle.date_heure("seance", bout)
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert "vérifiez l'année" in refus.value.refus["seance"]
