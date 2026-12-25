"""Préparation de la base des tests, sans « kora »."""

import pytest

from outils import base_de_test
from tests.donnees import Adresses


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
