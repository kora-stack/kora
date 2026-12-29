"""Aides des scénarios : lire ce que le métier écrit, et expliquer ce qui ne va pas."""

import re
from collections import OrderedDict
from pathlib import Path

import pytest
from httpx2 import Response
from pytest_bdd.parser import Feature, Step

from tests.etapes import DONT, QUI, choisir, decrire, lire, relire, remplir, situer

CHAMPS = {"Numéro": "numero", "Montant": "montant"}
SAISIE = {"numero": "F-1", "montant": "1.50"}


@pytest.mark.parametrize(
    ("texte", "exemple", "attendue"),
    [
        ("F-12", "Texte 1", "F-12"),
        ("", "Texte 1", None),
        ("12", 1, 12),
        ("-3", 1, -3),
        ("douze", 1, "douze"),
        ("oui", True, True),
        ("non", True, False),
        ("peut-être", True, "peut-être"),
        ("12,50", "1.50", "12.50"),
        ("12.50", "1.50", "12.50"),
        ("12", "1.50", "12.00"),
        ("12,5", "1.50", "12.50"),
        ("-3,25", "1.50", "-3.25"),
        ("1\u202f250,50", "1.50", "1250.50"),
        ("1 250", "1.50", "1250.00"),
        ("0,005", "1.50", "0,005"),
        ("douze", "1.50", "douze"),
        ("1\u202f250", 1, 1250),
        ("31/01/2026", "2026-01-02", "2026-01-31"),
        ("2026-01-31", "2026-01-02", "2026-01-31"),
        ("31/02/2026", "2026-01-02", "31/02/2026"),
        ("14 h 30", "08:01", "14:30"),
        ("8\u00a0h\u00a005", "08:01", "08:05"),
        ("9h", "08:01", "09:00"),
        ("14:30", "08:01", "14:30"),
        ("25 h 00", "08:01", "25 h 00"),
        ("12/03/2026 à 20 h 30", "2026-01-02T08:01", "2026-03-12T20:30"),
        ("12/03/2026 20:30", "2026-01-02T08:01", "2026-03-12T20:30"),
        ("31/02/2026 à 20 h 30", "2026-01-02T08:01", "31/02/2026 à 20 h 30"),
        ("bientôt", "2026-01-02T08:01", "bientôt"),
    ],
)
def test_une_valeur_s_ecrit_comme_a_l_ecran(texte: str, exemple: object, attendue: object) -> None:
    lue = lire(texte, exemple)
    # « True == 1 » en Python : le genre compte aussi.
    assert (lue, type(lue)) == (attendue, type(attendue))


@pytest.mark.parametrize(
    ("texte", "exemple", "attendue"),
    [
        ("37,8 °C", "12.5", "37.8"),
        ("37,8", "12.5", "37.8"),
        ("12,5 °C", "12.500", "12.500"),
        ("18\u00a0°C", "12.5", "18.0"),
        ("30 °C", 12, 30),
        ("37,85 °C", "12.5", "37,85"),
        ("chaud", "12.5", "chaud"),
    ],
)
def test_un_nombre_se_lit_avec_ou_sans_son_unite(
    texte: str, exemple: object, attendue: object
) -> None:
    assert lire(texte, exemple, unite="°C") == attendue
    fin = f" dont « Mesure » vaut « {texte} »"
    lus = remplir(fin, {"Mesure": "mesure"}, {"mesure": exemple}, unites={"mesure": "°C"})
    assert lus == {"mesure": attendue}


@pytest.mark.parametrize(
    ("texte", "attendue"),
    [("Réglée", "reglee"), ("1", "v_1"), ("oui", "oui"), ("Perdue", "Perdue"), ("", None)],
)
def test_un_choix_s_ecrit_par_son_nom_a_l_ecran(texte: str, attendue: object) -> None:
    # Un nom inconnu part tel quel : à l'API de le refuser.
    noms = {"Réglée": "reglee", "1": "v_1"}
    assert lire(texte, "brouillon", noms) == attendue
    champs = {"Statut": "statut", "Numéro": "numero"}
    saisie = {"statut": "brouillon", "numero": "F-1"}
    fin = f" dont « Statut » vaut « {texte} » et « Numéro » vaut « 1 »"
    assert remplir(fin, champs, saisie, {"statut": noms}) == {"statut": attendue, "numero": "1"}


@pytest.mark.parametrize(
    ("texte", "attendue"),
    [
        ("Lait", ["lait"]),
        ("Lait,  Œuf", ["lait", "oeuf"]),
        ("Lait, Sel", ["lait", "Sel"]),
        ("", None),
    ],
)
def test_plusieurs_choix_s_ecrivent_avec_des_virgules(texte: str, attendue: object) -> None:
    assert lire(texte, ["lait"], {"Lait": "lait", "Œuf": "oeuf"}) == attendue


@pytest.mark.parametrize(
    ("fin", "champs"),
    [
        ("", {}),
        (" dont « Numéro » vaut « F-1 »", {"numero": "F-1"}),
        (" dont « Numéro » vaut « »", {"numero": None}),
        (" dont «\u00a0Numéro\u00a0» vaut «\u202fF-1\u202f»", {"numero": "F-1"}),
        (
            " dont « Numéro » vaut « F-1 » et « Montant » vaut « 2,50 »",
            {"numero": "F-1", "montant": "2.50"},
        ),
    ],
)
def test_la_fin_de_phrase_choisit_des_champs(fin: str, champs: dict[str, object]) -> None:
    trouve = re.fullmatch(f"{QUI} ajoute{DONT}", f"Koffi ajoute{fin}")
    assert trouve is not None
    assert remplir(trouve["choix"], CHAMPS, SAISIE) == champs


def test_une_fin_de_phrase_mal_ecrite_n_est_pas_devinee() -> None:
    for fin in (
        " dont « Numéro » vaut « F-1 » « Montant » vaut « 2 »",
        " dont Numéro vaut « F-1 »",
    ):
        assert re.fullmatch(f"{QUI} ajoute{DONT}", f"Koffi ajoute{fin}") is None


def test_un_champ_inconnu_donne_la_liste_des_bons() -> None:
    with pytest.raises(pytest.fail.Exception, match="« Total » est inconnu ici") as refus:
        remplir(" dont « Total » vaut « 2 »", CHAMPS, SAISIE)
    assert "« Numéro », « Montant »" in str(refus.value)


ENTETE = "# language: fr\nFonctionnalité: Essai\n\n"


@pytest.mark.parametrize(
    ("scenarios", "defaut"),
    [
        (
            "  Scénario: Deux\n    Quand rien\n\n  Scénario: Deux\n    Quand rien\n",
            r"a\.feature, ligne 7 : le scénario « Deux » existe déjà",
        ),
        ("  Scénario: Un\n    quand rien\n", "ligne 4 : .* n'est pas une phrase"),
        ("  Scénario: Un\n", "ligne 4 : le scénario « Un » n'a aucune phrase"),
        ("  Règle: Une\n    Scénario: Un\n", "ligne 5 : le scénario « Un » n'a aucune phrase"),
    ],
)
def test_un_scenario_qui_ne_verifierait_rien_est_refuse(
    tmp_path: Path, scenarios: str, defaut: str
) -> None:
    test = str(tmp_path / "test_scenarios.py")
    (tmp_path / "a.feature").write_text(ENTETE + "  Scénario: Un\n    Quand rien\n", "utf-8")
    relire(test)
    (tmp_path / "a.feature").write_text(ENTETE + scenarios, "utf-8")
    with pytest.raises(pytest.fail.Exception, match=defaut):
        relire(test)


def test_chaque_fichier_de_scenarios_est_lu() -> None:
    # Posé dans un autre dossier, il serait ignoré sans que rien ne le dise.
    oublies = [
        str(fichier)
        for fichier in Path(__file__).parents[2].rglob("*.feature")
        if not {".venv", "node_modules"} & set(fichier.parts)
        and not (fichier.parent / "test_scenarios.py").exists()
    ]
    assert oublies == [], "Rangez-les dans tests/modules/<nom>/, à côté de test_scenarios.py"


def test_un_mot_inconnu_donne_le_conseil() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"Connus : aucun\. Ajoutez-le\.$"):
        choisir("Koffi", {}, conseil="Ajoutez-le.")


def test_une_reponse_et_une_phrase_se_disent_en_clair() -> None:
    assert decrire(Response(201)) == "acceptée (201)"
    assert decrire(Response(403, text="Non.")) == "refusée (403) : Non."
    fichier = Feature(
        scenarios=OrderedDict(),
        filename="/projet/a.feature",
        rel_filename="a.feature",
        language="fr",
        keyword="Fonctionnalité",
        name="Essai",
        tags=set(),
        background=None,
        line_number=1,
        description="",
    )
    for mot, attendue in (("Étant Donné Que", "que K"), ("Étant Donné Qu'", "qu'K")):
        phrase = Step(type="given", name="K est membre", line_number=4, indent=0, keyword=mot)
        assert (
            situer(fichier, phrase) == f"a.feature, ligne 4 : « Étant donné {attendue} est membre »"
        )
