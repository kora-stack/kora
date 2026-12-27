"""Lecture des réglages donnés par le wrapper ou par kora dev."""

from pathlib import Path

import pytest

from app.reglages import PLACE_PAR_CLIENT, ReglageInvalideError, Reglages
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


def test_lit_l_antivirus() -> None:
    assert (lire().antivirus, lire().clamav) == ("exige", None)
    lus = lire(KORA_ANTIVIRUS="aucun", KORA_CLAMAV="127.0.0.1:3310")
    assert (lus.antivirus, lus.clamav) == ("aucun", "127.0.0.1:3310")
    with pytest.raises(ReglageInvalideError, match="exige, systeme, aucun"):
        lire(KORA_ANTIVIRUS="non")
    assert lire(KORA_ANTIVIRUS="systeme").antivirus == "systeme"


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
