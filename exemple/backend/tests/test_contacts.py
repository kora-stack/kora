"""Téléphone, adresse e-mail et lien web : ce qui passe, et ce qui est gardé.

« frontend/tests/contacts.test.ts » essaie les mêmes valeurs : la page et l'API ont la même règle.
"""

import pytest

from app.base.tables import EFFACE
from app.contacts import LONGUEURS, lire_un_email, lire_un_lien, lire_un_telephone
from app.saisie import Controle, SaisieRefuseeError


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [
        ("0700000000", "0700000000"),
        (" 07 00 00 00 00 ", "07 00 00 00 00"),
        ("+225 07-00-00-00-00", "+225 07-00-00-00-00"),
        ("(+225) 07.00.00.00.00", "(+225) 07.00.00.00.00"),
        # Collé d'un tableur, ou d'un carnet d'adresses de Windows.
        ("07\u00a000\u202f00  00\t00", "07 00 00 00 00"),
        ("\u202d+22507000000\u202c", "+22507000000"),
        ("123456", "123456"),
        ("123456789012345", "123456789012345"),
    ],
)
def test_un_telephone_garde_son_ecriture(saisi: str, garde: str) -> None:
    assert lire_un_telephone(saisi) == garde


@pytest.mark.parametrize(
    "faux",
    ["12345", "1234567890123456", "07 00 OO 00 00", "07/00/00/00", "00+225 0700", "++2250700000",
     "appelez Awa", "()", "\x1c0700000000", "\u0660\u0667\u0660\u0660\u0660\u0660\u0660\u0660",
     "0" + " -" * 30 + "700000"],
)  # fmt: skip
def test_ce_qui_n_est_pas_un_telephone(faux: str) -> None:
    assert lire_un_telephone(faux) is None


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [
        ("awa@exemple.ci", "awa@exemple.ci"),
        (" Awa.Kone+devis@Exemple.CI ", "Awa.Kone+devis@Exemple.CI"),
        ("awa@serveur", "awa@serveur"),
        ("\u200bawa@exemple.ci", "awa@exemple.ci"),
    ],
)
def test_une_adresse_e_mail_garde_son_ecriture(saisi: str, garde: str) -> None:
    assert lire_un_email(saisi) == garde


@pytest.mark.parametrize(
    "faux",
    ["awa", "awa@", "@exemple.ci", "awa@kone@exemple.ci", "awa kone@exemple.ci",
     "Awa <awa@exemple.ci>", "awa@exemple.ci, ali@exemple.ci", "a" * 250 + "@b.ci"],
)  # fmt: skip
def test_ce_qui_n_est_pas_une_adresse_e_mail(faux: str) -> None:
    assert lire_un_email(faux) is None


@pytest.mark.parametrize(
    ("saisi", "garde"),
    [
        ("https://exemple.ci", "https://exemple.ci"),
        (" exemple.ci ", "https://exemple.ci"),
        ("www.exemple.ci/menu?jour=lundi#midi", "https://www.exemple.ci/menu?jour=lundi#midi"),
        ("exemple.ci:8080/a", "https://exemple.ci:8080/a"),
        ("HTTP://Exemple.ci/Menu", "HTTP://Exemple.ci/Menu"),
        ("http://serveur/dossiers", "http://serveur/dossiers"),
        ("http://192.168.1.20:81/", "http://192.168.1.20:81/"),
        ("https://exemple.ci/été@2026", "https://exemple.ci/été@2026"),
        ("https://hôtel-ivoire.ci", "https://hôtel-ivoire.ci"),
        ("http://mon_serveur/", "http://mon_serveur/"),
        ("exemple.ci.", "https://exemple.ci."),
        ("exemple.ci:65535", "https://exemple.ci:65535"),
    ],
)
def test_un_lien_recoit_https_s_il_manque(saisi: str, garde: str) -> None:
    assert lire_un_lien(saisi) == garde


@pytest.mark.parametrize(
    "faux",
    ["bonjour", "javascript:alert(1)", "javascript://exemple.ci/%0aalert(1)", "data:text/html,a",
     "ftp://exemple.ci", "mailto:awa@exemple.ci", "https://", "https:///menu", "https://exemple..ci",
     "https://-exemple.ci", "https://exemple.ci/a b", "https://exemple.ci/<b>",
     'https://exemple.ci/"', "https://exemple.ci\\@autre.ci", "https://banque.ci@autre.ci",
     "awa@exemple.ci", "//exemple.ci", "exemple.ci:port", "https://exemple.ci:65536", "http://_serveur",
     "https://exemple.ci/a\0b",
     "https://exemple.ci/" + "a" * 500],
)  # fmt: skip
def test_ce_qui_n_est_pas_un_lien(faux: str) -> None:
    """Une page qui l'ouvrirait lancerait du code, ou mènerait ailleurs qu'il n'y paraît."""
    assert lire_un_lien(faux) is None


def test_https_ajoute_ne_depasse_pas_la_longueur() -> None:
    juste = "exemple.ci/" + "a" * (LONGUEURS["web"] - len("https://exemple.ci/"))
    assert lire_un_lien(juste) == f"https://{juste}"
    assert lire_un_lien(f"{juste}a") is None


@pytest.mark.parametrize(
    ("genre", "faux", "raison"),
    [
        ("telephone", "07", "Écrivez un numéro de téléphone, comme +225 07 00 00 00 00."),
        ("email", "awa", "Écrivez une adresse e-mail, comme awa@exemple.ci."),
        ("web", "bonjour", "Écrivez l'adresse d'une page, comme https://exemple.ci."),
    ],
)
def test_le_controle_dit_quoi_ecrire(genre: str, faux: str, raison: str) -> None:
    for methode in (genre, f"{genre}_facultatif"):
        controle = Controle()
        getattr(controle, methode)("contact", faux)
        with pytest.raises(SaisieRefuseeError) as refus:
            controle.finir()
        assert refus.value.refus == {"contact": raison}


@pytest.mark.parametrize("genre", ["telephone", "email", "web"])
@pytest.mark.parametrize("vide", ["", "  ", "\u200b", "\u2028", "\x1c"])
def test_vide_il_est_refuse_sauf_s_il_est_facultatif(genre: str, vide: str) -> None:
    controle = Controle()
    assert getattr(controle, f"{genre}_facultatif")("contact", vide) is None
    assert getattr(controle, f"{genre}_facultatif")("contact", None) is None
    controle.finir()
    getattr(controle, genre)("contact", vide)
    with pytest.raises(SaisieRefuseeError) as refus:
        controle.finir()
    assert refus.value.refus == {"contact": "Ce champ est obligatoire."}


@pytest.mark.parametrize("genre", ["telephone", "email", "web"])
def test_une_fiche_effacee_se_modifie_encore(genre: str) -> None:
    for garde in (EFFACE, f"{EFFACE} 0a1b2c3d4e5f"):
        controle = Controle()
        assert getattr(controle, genre)("contact", garde) == garde
        controle.finir()
    controle = Controle()
    getattr(controle, genre)("contact", f"{EFFACE} par Awa")
    with pytest.raises(SaisieRefuseeError):
        controle.finir()
