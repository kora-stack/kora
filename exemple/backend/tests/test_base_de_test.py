"""Préparation de la base des tests, sans « kora », et choix de la base d'un ouvrier."""

import os

import pytest
import sqlalchemy as sa
from sqlalchemy import Connection

from outils import base_de_test
from tests.conftest import choisir_la_base
from tests.donnees import Adresses, en_transaction, vider


def test_l_adresse_garde_le_serveur_et_ses_reglages() -> None:
    administration = "postgresql://postgres:p%40sse@127.0.0.1:5433/postgres?sslmode=disable"
    assert (
        base_de_test.adresse(administration, "compte", "abc")
        == "postgresql://compte:abc@127.0.0.1:5433/kora_essai?sslmode=disable"
    )


def test_sans_adresse_la_commande_s_explique(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ADMINISTRATION", raising=False)
    assert base_de_test.principal() == 2
    assert "ADMINISTRATION=" in capsys.readouterr().err


def test_un_serveur_absent_se_dit_sans_mot_de_passe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(base_de_test, "ESSAIS", 2)
    monkeypatch.setattr(base_de_test, "PAUSE", 0)
    monkeypatch.setenv("ADMINISTRATION", "postgresql://postgres:s3same@127.0.0.1:1/postgres")
    assert base_de_test.principal() == 1
    lu = capsys.readouterr()
    assert "ne répond pas" in lu.err
    assert "s3same" not in lu.err + lu.out


def test_une_adresse_mal_ecrite_se_dit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ADMINISTRATION", "127.0.0.1:5432")
    assert base_de_test.principal() == 1
    assert "mal écrite" in capsys.readouterr().err


def test_un_compte_refuse_se_dit(
    base_vide: Adresses, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    avant, _, serveur = base_vide.application.rpartition("@")
    faux = f"{avant.rpartition(':')[0]}:faux@{serveur}"
    monkeypatch.setenv("ADMINISTRATION", faux)
    assert base_de_test.principal() == 1
    assert "refuse ce compte" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("ouvrier", "attendue"), [(None, "seule"), ("gw0", "zero"), ("gw1", "un"), ("gw2", "")]
)
def test_chaque_ouvrier_a_sa_base(
    monkeypatch: pytest.MonkeyPatch, ouvrier: str | None, attendue: str
) -> None:
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    if ouvrier is not None:
        monkeypatch.setenv("PYTEST_XDIST_WORKER", ouvrier)
    for nom in ("KORA_BASE", "KORA_BASE_PROPRIETAIRE"):
        monkeypatch.setenv(nom, "seule")
        monkeypatch.setenv(f"{nom}_0", "zero")
        monkeypatch.setenv(f"{nom}_1", "un")
        monkeypatch.delenv(f"{nom}_2", raising=False)
    choisir_la_base()
    # Sans la sienne, aucune : jamais celle d'un autre.
    assert os.environ["KORA_BASE"] == attendue
    assert os.environ["KORA_BASE_PROPRIETAIRE"] == attendue


def test_une_base_remise_a_neuf_ne_garde_aucune_fonction(base_vide: Adresses) -> None:
    def tromper(connexion: Connection) -> None:
        """Pose une fonction qui passerait avant celle de PostgreSQL.

        Args:
            connexion: Connexion du compte propriétaire.
        """
        connexion.execute(
            sa.text("create function public.now(text) returns text language sql as 'select $1'")
        )

    def compter(connexion: Connection) -> int:
        """Compte les fonctions du compte propriétaire.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Leur nombre.
        """
        return connexion.scalars(
            sa.text(
                "select count(*) from pg_proc where pronamespace = 'public'::regnamespace"
                " and proowner = current_user::regrole"
            )
        ).one()

    en_transaction(base_vide, tromper)
    assert en_transaction(base_vide, compter) == 1
    vider(base_vide)
    assert en_transaction(base_vide, compter) == 0
