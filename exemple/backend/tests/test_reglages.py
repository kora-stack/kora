"""Lecture des réglages donnés par le wrapper ou par kora dev."""

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.reglages import PLACE_PAR_CLIENT, AccesAuStockage, ReglageInvalideError, Reglages
from tests.donnees import SECRET


def lire(**variables: str) -> Reglages:
    """Lit les réglages d'une application qui a déjà un port et un secret.

    Args:
        **variables: Variables à ajouter ou à remplacer.

    Returns:
        Les réglages.
    """
    return Reglages.lire({"KORA_PORT": "8081", "KORA_SECRET": SECRET, **variables})


def test_lit_l_hote_et_le_port() -> None:
    reglages = lire(KORA_HOTE="127.0.0.1")

    assert (reglages.hote, reglages.port) == ("127.0.0.1", 8081)
    assert not reglages.developpement
    assert not reglages.trace


def test_ecoute_sur_la_machine_seulement_par_defaut() -> None:
    assert lire().hote == "127.0.0.1"


def test_lit_le_mode_developpement() -> None:
    reglages = lire(KORA_DEV="1", KORA_TRACE="1")

    assert reglages.developpement
    assert reglages.trace


def test_lit_la_base_et_cache_son_mot_de_passe() -> None:
    adresse = "postgresql://compte:secret@127.0.0.1/base"
    reglages = lire(KORA_BASE=adresse, KORA_DOMAINE="exemple.ci", KORA_DONNEES="/var/lib/essai")

    assert (reglages.base, reglages.domaine) == (adresse, "exemple.ci")
    assert reglages.donnees == Path("/var/lib/essai")
    assert "secret" not in repr(reglages)


def test_une_variable_vide_vaut_une_variable_absente() -> None:
    reglages = lire(KORA_BASE="", KORA_DOMAINE="", KORA_DONNEES="")

    assert (reglages.base, reglages.domaine, reglages.donnees) == (None, None, None)


def test_lit_la_place_d_un_client() -> None:
    assert lire().place_par_client == PLACE_PAR_CLIENT
    assert lire(KORA_FICHIERS_PAR_CLIENT="5000").place_par_client == 5000
    assert lire(KORA_FICHIERS_PAR_CLIENT="0").place_par_client is None
    with pytest.raises(ReglageInvalideError, match="nombre d'octets"):
        lire(KORA_FICHIERS_PAR_CLIENT="10 Go")


def test_lit_si_le_wrapper_suit_les_demandes() -> None:
    assert not lire().activite
    assert lire(KORA_ACTIVITE="1").activite


def test_lit_la_cle_du_canal_en_direct() -> None:
    assert lire().direct is None
    reglages = lire(KORA_DIRECT="dW5lIGNsw6k=")
    assert reglages.direct == "une clé".encode()
    assert "une cl" not in repr(reglages)


def test_lit_le_fuseau() -> None:
    assert lire().fuseau == ZoneInfo("Africa/Abidjan")
    assert lire(KORA_FUSEAU="").fuseau == ZoneInfo("Africa/Abidjan")
    assert lire(KORA_FUSEAU="Europe/Paris").fuseau == ZoneInfo("Europe/Paris")
    for faux in ("Abidjan", "Africa", "../Africa/Abidjan", "/etc/passwd"):
        with pytest.raises(ReglageInvalideError, match="fuseau horaire"):
            lire(KORA_FUSEAU=faux)


def test_lit_l_antivirus() -> None:
    assert (lire().antivirus, lire().clamav) == ("exige", None)
    lus = lire(KORA_ANTIVIRUS="aucun", KORA_CLAMAV="127.0.0.1:3310")
    assert (lus.antivirus, lus.clamav) == ("aucun", "127.0.0.1:3310")
    with pytest.raises(ReglageInvalideError, match="exige, systeme, aucun"):
        lire(KORA_ANTIVIRUS="non")
    assert lire(KORA_ANTIVIRUS="systeme").antivirus == "systeme"


STOCKAGE = {
    "KORA_STOCKAGE": "https://fichiers.exemple.ci:8333/kora",
    "KORA_STOCKAGE_CLE": "cle",
    "KORA_STOCKAGE_SECRET": "tres-cache",
}


def test_lit_le_stockage() -> None:
    assert lire().stockage is None
    lus = lire(**STOCKAGE)
    assert lus.stockage is not None
    assert lus.stockage == AccesAuStockage(STOCKAGE["KORA_STOCKAGE"], "cle", "tres-cache")
    assert lus.stockage.region == "us-east-1"
    assert "tres-cache" not in repr(lus)
    # Lu dans un fichier, un secret garde souvent sa fin de ligne.
    assert lire(**STOCKAGE | {"KORA_STOCKAGE_SECRET": "tres-cache\r\n"}).stockage == lus.stockage
    garage = lire(**STOCKAGE, KORA_STOCKAGE_REGION="garage").stockage
    assert garage is not None
    assert garage.region == "garage"
    # Sur cette machine, rien ne passe par le réseau : le chiffrement n'est pas exigé.
    for adresse in (
        "http://127.0.0.1:8333/kora",
        "http://[::1]:3900/kora",
        "http://localhost/kora",
    ):
        assert lire(**STOCKAGE | {"KORA_STOCKAGE": adresse}).stockage is not None


@pytest.mark.parametrize(
    ("change", "raison"),
    [
        ({"KORA_STOCKAGE": "http://fichiers.exemple.ci/kora"}, "https"),
        ({"KORA_STOCKAGE": "ftp://127.0.0.1/kora"}, "https"),
        ({"KORA_STOCKAGE": "https://fichiers.exemple.ci"}, "https"),
        ({"KORA_STOCKAGE": "https://fichiers.exemple.ci/kora/sous"}, "https"),
        ({"KORA_STOCKAGE": "https://fichiers.exemple.ci:99999/kora"}, "https"),
        ({"KORA_STOCKAGE": "https://moi:tres-cache@fichiers.exemple.ci/kora"}, "https"),
        ({"KORA_STOCKAGE": "https://fichiers.exemple.ci/kora?a=b"}, "https"),
        ({"KORA_STOCKAGE": "https://a..b/kora"}, "https"),
        ({"KORA_STOCKAGE": "https://clé.exemple.ci/kora"}, "https"),
        ({"KORA_STOCKAGE_CLE": ""}, "KORA_STOCKAGE_CLE"),
        ({"KORA_STOCKAGE_CLE": "ma cle"}, "KORA_STOCKAGE_CLE"),
        ({"KORA_STOCKAGE_SECRET": "tres-cache’"}, "KORA_STOCKAGE_SECRET"),
        ({"KORA_STOCKAGE_REGION": "us\neast"}, "KORA_STOCKAGE_REGION"),
        ({"KORA_STOCKAGE_SECRET": ""}, "KORA_STOCKAGE_SECRET"),
    ],
)
def test_refuse_un_stockage_mal_regle(change: dict[str, str], raison: str) -> None:
    with pytest.raises(ReglageInvalideError, match=raison) as refus:
        lire(**STOCKAGE | change)
    assert "tres-cache" not in str(refus.value)


def test_sans_port_renvoie_vers_kora_dev() -> None:
    with pytest.raises(ReglageInvalideError, match="kora dev"):
        Reglages.lire({})


@pytest.mark.parametrize("port", ["", "abc", "0", "65536", "-1"])
def test_refuse_un_port_impossible(port: str) -> None:
    with pytest.raises(ReglageInvalideError, match="KORA_PORT"):
        lire(KORA_PORT=port)


def test_lit_le_secret_et_le_cache() -> None:
    reglages = lire()

    assert reglages.secret == SECRET
    assert SECRET not in repr(reglages)


@pytest.mark.parametrize("secret", ["", SECRET[:42], "changez-moi" * 5, "x" * 60])
def test_refuse_un_secret_devinable(secret: str) -> None:
    with pytest.raises(ReglageInvalideError, match="KORA_SECRET") as refus:
        lire(KORA_SECRET=secret)

    assert not secret or secret not in str(refus.value)


def test_accepte_un_secret_en_hexadecimal() -> None:
    # Ce que donne « openssl rand -hex 32 ».
    secret = "0123456789abcdef" * 4

    assert lire(KORA_SECRET=secret).secret == secret
