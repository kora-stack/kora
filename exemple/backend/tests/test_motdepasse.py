"""Règles des mots de passe, et leur empreinte."""

import asyncio
import time

import pytest

from app.comptes import motdepasse
from app.comptes.motdepasse import MotDePasseRefuseError, convient, empreinte, verifier_regles

BON = "le chat dort sur le toit"
EMAIL = "awa.kone@exemple.ci"


def test_accepte_une_phrase_sans_majuscule_ni_chiffre() -> None:
    verifier_regles(BON, EMAIL)


@pytest.mark.parametrize(
    ("mot_de_passe", "raison"),
    [
        ("onze caract", "12 caractères"),
        ("x" * 257, "256 caractères"),
        ("a" * 10_000, "256 caractères"),
        ("azertyuiop123", "courant"),
        ("AzertyUiop123", "courant"),
        ("aaaaaaaaaaaaaa", "courant"),
        ("awa.kone@exemple.ci", "e-mail"),
        ("Awa.Kone12345", "e-mail"),
    ],
)
def test_refuse_en_disant_pourquoi(mot_de_passe: str, raison: str) -> None:
    with pytest.raises(MotDePasseRefuseError, match=raison) as refus:
        verifier_regles(mot_de_passe, EMAIL)

    assert mot_de_passe not in str(refus.value)


def test_refuse_le_nom_de_l_application(monkeypatch: pytest.MonkeyPatch) -> None:
    # Pas celui de ce projet : trop court, il serait refusé pour sa longueur.
    monkeypatch.setattr(motdepasse, "IDENTIFIANT", "guichet")
    with pytest.raises(MotDePasseRefuseError, match="nom de l'application"):
        verifier_regles("guichet-guichet-1", EMAIL)


def test_une_adresse_courte_ne_gene_pas() -> None:
    verifier_regles(BON, "a@exemple.ci")


@pytest.mark.anyio
async def test_reconnait_le_bon_mot_de_passe() -> None:
    gardee = await empreinte(BON)

    assert gardee.startswith("$argon2id$")
    assert BON not in gardee
    assert await convient(gardee, BON)
    assert not await convient(gardee, BON + " ")
    assert not await convient(None, BON)


@pytest.mark.anyio
async def test_un_accent_s_ecrit_de_deux_facons() -> None:
    # Un Mac envoie parfois « e » suivi d'un accent, un autre poste « é » d'un bloc.
    assert await convient(
        await empreinte("l'\u00e9t\u00e9 \u00e0 Yaound\u00e9"),
        "l'e\u0301te\u0301 a\u0300 Yaounde\u0301",
    )


@pytest.mark.anyio
async def test_un_compte_inconnu_prend_le_meme_temps() -> None:
    gardee = await empreinte(BON)
    durees: dict[bool, list[float]] = {True: [], False: []}
    for _ in range(8):
        for connu in (True, False):
            debut = time.perf_counter()
            await convient(gardee if connu else None, "mauvais mot de passe")
            durees[connu].append(time.perf_counter() - debut)

    # Le plus court de chaque série : le reste vient de la machine.
    assert min(durees[False]) > min(durees[True]) / 2


@pytest.mark.anyio
async def test_deux_calculs_a_la_fois_sans_bloquer_le_reste(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    en_cours, record = 0, 0

    def lent(_: str) -> str:
        """Imite un calcul, et note combien tournent ensemble.

        Args:
            _: Mot de passe, inutile ici.

        Returns:
            Une empreinte quelconque.
        """
        nonlocal en_cours, record
        en_cours += 1
        record = max(record, en_cours)
        time.sleep(0.05)
        en_cours -= 1
        return "empreinte"

    monkeypatch.setattr(motdepasse, "_calculer", lent)
    calculs = asyncio.gather(*(empreinte(BON) for _ in range(6)))
    battements = 0
    while not calculs.done():
        await asyncio.sleep(0.005)
        battements += 1

    assert record == 2
    assert battements > 5
