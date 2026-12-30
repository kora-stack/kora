"""Tests de app/formes.py : ce qu'un texte qui a une forme garde, et ce qu'il refuse."""

import pytest

from app.formes import decrire_une_forme, exemple_de_forme, lire_une_forme, numeroter_une_forme
from app.saisie import Controle, SaisieRefuseeError

PLAQUE = "AA-000-AA"


@pytest.mark.parametrize(
    ("texte", "forme", "garde"),
    [
        ("AB-123-CD", PLAQUE, "AB-123-CD"),
        ("ab123cd", PLAQUE, "AB-123-CD"),
        ("  ab 123 cd ", PLAQUE, "AB-123-CD"),
        ("AB.123/CD", PLAQUE, "AB-123-CD"),
        # Ce qu'un traitement de texte met à la place : un tiret long, une espace insécable.
        ("AB\u2013123\u00a0CD", PLAQUE, "AB-123-CD"),
        ("\u202dAB-123-CD\u202c", PLAQUE, "AB-123-CD"),
        ("ci0042", "CI-0000", "CI-0042"),
        ("225 12", "225/00", "225/12"),
        ("a1", "A 0", "A 1"),
        ("12", "#00", "#12"),
        ("AB-12-CD", PLAQUE, None),
        ("AB-1234-CD", PLAQUE, None),
        ("12-ABC-34", PLAQUE, None),
        ("AB-123-C0", PLAQUE, None),
        # Un zéro n'est pas un O : rien n'est deviné.
        ("AB-12O-CD", PLAQUE, None),
        ("0042", "CI-0000", None),
        ("SN-0042", "CI-0000", None),
        ("ÉB-123-CD", PLAQUE, None),
        ("\u0131B-123-CD", PLAQUE, None),
        ("ß-123-CD", PLAQUE, None),
        ("AB-\u0661\u0662\u0663-CD", PLAQUE, None),
        ("AB-123-CD?", PLAQUE, None),
        ("AB\n123CD", PLAQUE, None),
        ("---", PLAQUE, None),
        ("", PLAQUE, None),
    ],
)
def test_une_valeur_n_a_qu_une_ecriture(texte: str, forme: str, garde: str | None) -> None:
    assert lire_une_forme(texte, forme) == garde


@pytest.mark.parametrize(
    ("forme", "exemple", "decrite"),
    [
        (PLAQUE, "AB-123-CD", "2 lettres, 3 chiffres, 2 lettres"),
        ("CI-0000", "CI-1234", "« CI », 4 chiffres"),
        ("A0", "A1", "1 lettre, 1 chiffre"),
        ("00/00", "12/34", "2 chiffres, 2 chiffres"),
        ("CI225.0", "CI225.1", "« CI225 », 1 chiffre"),
        ("0" * 12, "123456789012", "12 chiffres"),
    ],
)
def test_une_forme_se_montre_et_se_decrit(forme: str, exemple: str, decrite: str) -> None:
    assert exemple_de_forme(forme) == exemple
    assert decrire_une_forme(forme) == decrite
    assert lire_une_forme(exemple, forme) == exemple


def test_une_forme_longue_a_aussi_son_exemple() -> None:
    for forme in ("A" * 30, "0" * 30):
        assert lire_une_forme(exemple_de_forme(forme), forme) == exemple_de_forme(forme)


def test_deux_numeros_donnent_deux_valeurs() -> None:
    assert numeroter_une_forme(PLAQUE, 1) == "AA-000-AB"
    assert numeroter_une_forme(PLAQUE, 26) == "AA-000-BA"
    assert numeroter_une_forme("CI-00", 7) == "CI-07"
    # Après la dernière, la suite reprend.
    assert numeroter_une_forme("CI-00", 107) == "CI-07"
    valeurs = {numeroter_une_forme("0A", rang) for rang in range(260)}
    assert len(valeurs) == 260
    assert all(lire_une_forme(valeur, "0A") == valeur for valeur in valeurs)


def test_le_controle_dit_quoi_ecrire() -> None:
    controle = Controle()
    assert controle.forme("plaque", "ab123cd", PLAQUE) == "AB-123-CD"
    assert controle.forme_facultative("ancienne", None, PLAQUE) is None
    assert controle.forme_facultative("ancienne", " \u200b ", PLAQUE) is None
    # La valeur d'une personne effacée passe : la fiche peut encore se modifier.
    assert controle.forme("carte", "Effacé", PLAQUE) == "Effacé"
    controle.finir()

    controle.forme("plaque", "AB-12-CD", PLAQUE)
    controle.forme("carte", " ", PLAQUE)
    controle.forme_facultative("badge", "12", "CI-0000")
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {
        "plaque": "Écrivez-le comme AB-123-CD : 2 lettres, 3 chiffres, 2 lettres.",
        "carte": "Ce champ est obligatoire.",
        "badge": "Écrivez-le comme CI-1234 : « CI », 4 chiffres.",
    }
