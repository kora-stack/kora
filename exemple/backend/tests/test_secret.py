"""Clés tirées du secret de l'application, et chiffrement."""

import pytest

from app.secret import SecretIllisibleError, chiffrer, cle, dechiffrer
from tests.donnees import SECRET

CLE = cle(SECRET, "essai")


def test_une_cle_par_usage() -> None:
    assert len(CLE) == 32
    assert cle(SECRET, "essai") == CLE
    assert cle(SECRET, "autre") != CLE
    assert cle(SECRET[::-1], "essai") != CLE


def test_dechiffre_ce_qui_a_ete_chiffre() -> None:
    chiffre = chiffrer(CLE, b"JBSWY3DP", lie_a=b"compte-1")

    assert b"JBSWY3DP" not in chiffre
    assert dechiffrer(CLE, chiffre, lie_a=b"compte-1") == b"JBSWY3DP"
    # Deux fois la même donnée ne se reconnaît pas dans la base.
    assert chiffrer(CLE, b"JBSWY3DP", lie_a=b"compte-1") != chiffre


def test_refuse_une_donnee_deplacee_modifiee_ou_d_une_autre_cle() -> None:
    chiffre = chiffrer(CLE, b"JBSWY3DP", lie_a=b"compte-1")
    modifie = chiffre[:-1] + bytes([chiffre[-1] ^ 1])

    for cle_lue, donnee, lie_a in [
        (CLE, chiffre, b"compte-2"),
        (CLE, modifie, b"compte-1"),
        (CLE, b"", b"compte-1"),
        (cle(SECRET, "autre"), chiffre, b"compte-1"),
    ]:
        with pytest.raises(SecretIllisibleError):
            dechiffrer(cle_lue, donnee, lie_a=lie_a)
