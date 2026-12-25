"""Client d'une demande : lu au bon endroit, ou refusé."""

import pytest

from app.base.client import nom_du_client
from app.projet import Resolution
from app.reglages import Reglages
from tests.donnees import SECRET


def reglages(
    resolution: Resolution, domaine: str | None = "exemple.ci", *, developpement: bool = False
) -> Reglages:
    """Prépare des réglages pour un mode de résolution.

    Args:
        resolution: Où se lit le client.
        domaine: Domaine de l'installation.
        developpement: Vrai pour se placer sous « kora dev ».

    Returns:
        Les réglages.
    """
    return Reglages(
        hote="127.0.0.1",
        port=1,
        secret=SECRET,
        resolution=resolution,
        domaine=domaine,
        developpement=developpement,
    )


def test_une_application_a_un_client_ignore_la_demande() -> None:
    entetes = {"host": "acme.exemple.ci", "x-kora-client": "acme"}

    assert nom_du_client(entetes, reglages("aucune")) == "defaut"


@pytest.mark.parametrize(
    ("hote", "attendu"),
    [
        ("acme.exemple.ci", "acme"),
        ("acme.exemple.ci:8443", "acme"),
        ("ACME.Exemple.CI", "acme"),
        ("acme.exemple.ci.", "acme"),
        ("acme.exemple.ci.:443", "acme"),
        # Rien de ce qui suit ne désigne un client.
        ("exemple.ci", None),
        ("a.b.exemple.ci", None),
        ("acme.autre.ci", None),
        ("acmeexemple.ci", None),
        ("acme.exemple.ci.pirate.net", None),
        (".exemple.ci", None),
        ("-acme.exemple.ci", None),
        ("ac_me.exemple.ci", None),
        ("a' or 1=1.exemple.ci", None),
        ("192.168.1.10", None),
        ("192.168.1.10:8080", None),
        ("[::1]:8080", None),
        ("localhost", None),
        ("", None),
    ],
)
def test_lit_le_sous_domaine(hote: str, attendu: str | None) -> None:
    assert nom_du_client({"host": hote}, reglages("sous-domaine")) == attendu


def test_sans_domaine_regle_aucun_sous_domaine_n_est_lu() -> None:
    assert nom_du_client({"host": "acme.exemple.ci"}, reglages("sous-domaine", None)) is None


def test_un_visiteur_ne_choisit_pas_le_nom_transmis() -> None:
    entetes = {"host": "acme.exemple.ci", "x-forwarded-host": "autre.exemple.ci"}

    assert nom_du_client(entetes, reglages("sous-domaine")) == "acme"


@pytest.mark.parametrize(
    ("hote", "attendu"),
    [
        ("127.0.0.1:8080", "defaut"),
        ("localhost:8080", "defaut"),
        ("[::1]:8080", "defaut"),
        ("acme.localhost:8080", "acme"),
        ("a.b.localhost:8080", None),
    ],
)
def test_en_developpement_localhost_suffit(hote: str, attendu: str | None) -> None:
    # Next.js transmet la demande : le nom demandé arrive dans l'autre en-tête.
    entetes = {"host": "127.0.0.1:8081", "x-forwarded-host": hote}

    assert nom_du_client(entetes, reglages("sous-domaine", None, developpement=True)) == attendu


@pytest.mark.parametrize(
    ("valeur", "attendu"),
    [("acme", "acme"), (" Acme ", "acme"), ("", None), ("a.b", None), ("a" * 64, None)],
)
def test_lit_l_en_tete(valeur: str, attendu: str | None) -> None:
    assert nom_du_client({"x-kora-client": valeur}, reglages("en-tete")) == attendu


def test_en_developpement_sans_en_tete_c_est_le_client_par_defaut() -> None:
    assert nom_du_client({}, reglages("en-tete", developpement=True)) == "defaut"
    assert nom_du_client({}, reglages("en-tete")) is None
