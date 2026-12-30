"""Téléphone, adresse e-mail et lien web : ce qui passe, et ce qui est gardé.

« frontend/tests/contacts.test.ts » essaie les mêmes valeurs : la page et l'API ont la même règle.
"""

import pytest

from app.base.tables import EFFACE
from app.contacts import LONGUEURS, PAYS, CodePays, lire_un_email, lire_un_lien, lire_un_telephone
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
    ("pays", "saisi", "garde"),
    [
        ("CI", "0700000000", "+225 07 00 00 00 00"),
        ("CI", "07.00-00 00 00", "+225 07 00 00 00 00"),
        ("CI", "+2250700000000", "+225 07 00 00 00 00"),
        ("CI", "(+225) 07 00 00 00 00", "+225 07 00 00 00 00"),
        ("CI", "00225 07 00 00 00 00", "+225 07 00 00 00 00"),
        ("CI", "0 0225 07 00 00 00 00", "+225 07 00 00 00 00"),
        ("CI", "225 07 00 00 00 00", "+225 07 00 00 00 00"),
        ("CI", "\u202d+225\u00a007\u202f00000000\u202c", "+225 07 00 00 00 00"),
        # Dix chiffres : c'est d'abord un numéro du pays, même s'il commence par 00.
        ("CI", "0022600000", "+225 00 22 60 00 00"),
        ("SN", "770000000", "+221 77 000 00 00"),
        ("BJ", "0190000000", "+229 01 90 00 00 00"),
        ("GN", "620000000", "+224 620 00 00 00"),
        ("GN", "30 24 00 00", "+224 30 24 00 00"),
        # Le 0 du pays ne se compose pas après l'indicatif.
        ("FR", "06 12 34 56 78", "+33 6 12 34 56 78"),
        ("FR", "+33 6 12 34 56 78", "+33 6 12 34 56 78"),
        ("FR", "+33 (0)6 12 34 56 78", "+33 6 12 34 56 78"),
        ("FR", "0033 06 12 34 56 78", "+33 6 12 34 56 78"),
        ("GH", "024 123 4567", "+233 24 123 4567"),
        # Un numéro d'ailleurs garde ses groupes. Celui d'un pays connu reçoit les siens.
        ("CI", "+44 (0)20-7946  0000", "+44 20 7946 0000"),
        ("CI", "0044 20 7946 0000", "+44 20 7946 0000"),
        ("CI", "+1 (202) 555.0100", "+1 202 555 0100"),
        ("CI", "+33612345678", "+33 6 12 34 56 78"),
        ("FR", "+2250700000000", "+225 07 00 00 00 00"),
        ("CI", "00 123456789012345", "+123456789012345"),
    ],
)
def test_avec_un_pays_un_numero_n_a_qu_une_ecriture(pays: CodePays, saisi: str, garde: str) -> None:
    assert lire_un_telephone(saisi, pays) == garde
    # Rouvrir la fiche et l'enregistrer ne change rien.
    assert lire_un_telephone(garde, pays) == garde


@pytest.mark.parametrize(
    ("pays", "faux"),
    [
        ("CI", "07 00 00 00"),
        ("CI", "07 00 00 00 00 0"),
        ("CI", "+225 07 00 00 00"),
        # Excel a mangé le zéro : le deviner pourrait appeler quelqu'un d'autre.
        ("CI", "700000000"),
        ("CI", "44 20 7946 0000"),
        ("CI", "+0700000000"),
        ("CI", "+00225 0700000000"),
        ("CI", "+44 123"),
        ("CI", "+1234567890123456"),
        ("CI", "07 00 OO 00 00"),
        ("FR", "612345678"),
        ("FR", "0033612345"),
        ("FR", "+33 00 12 34 56 78"),
        ("FR", "0000000000"),
        ("GH", "0023324123"),
        ("FR", "+33 6 12 34 56"),
        ("FR", "+225 07 00 00 00"),
        ("GN", "6200000000"),
    ],
)
def test_avec_un_pays_le_compte_des_chiffres_est_exact(pays: CodePays, faux: str) -> None:
    assert lire_un_telephone(faux, pays) is None


@pytest.mark.parametrize("pays", PAYS)
def test_l_exemple_d_un_pays_suit_sa_regle(pays: CodePays) -> None:
    exemple = PAYS[pays].exemple
    garde = lire_un_telephone(exemple, pays)
    assert garde is not None
    assert garde.startswith(f"+{PAYS[pays].indicatif} ")
    assert exemple.removeprefix("0") in garde


@pytest.mark.parametrize(
    ("pays", "raison"),
    [
        ("CI", "Écrivez les 10 chiffres du numéro, comme 07 00 00 00 00, "
               "ou un numéro étranger avec son +."),
        ("FR", "Écrivez les 10 chiffres du numéro, comme 06 39 98 00 00, "
               "ou un numéro étranger avec son +."),
        ("GN", "Écrivez les 9 ou 8 chiffres du numéro, comme 620 00 00 00, "
               "ou un numéro étranger avec son +."),
    ],
)  # fmt: skip
def test_le_controle_dit_combien_de_chiffres_ecrire(pays: CodePays, raison: str) -> None:
    for methode in ("telephone", "telephone_facultatif"):
        controle = Controle()
        getattr(controle, methode)("mobile", "07 00", pays)
        with pytest.raises(SaisieRefuseeError) as refus:
            controle.finir()
        assert refus.value.refus == {"mobile": raison}
    controle = Controle()
    assert controle.telephone("mobile", EFFACE, pays) == EFFACE
    assert controle.telephone_facultatif("mobile", " ", pays) is None
    controle.finir()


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
