"""Copie de secours d'un client : le fichier, sans base ni application."""

import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest

from app import secret
from app.comptes import jetons
from app.droits.modeles import LECTEUR, MEMBRE
from app.droits.politique import RoleCree
from app.secours.copie import ALERTE, LIMITE, Copie, CopieRefuseeError, SessionCopiee
from app.secours.fichiers import USAGE, Fichiers
from tests.donnees import SECRET, Horloge

ACME, GLOBEX = UUID(int=1), UUID(int=2)
JETON = "jeton-du-navigateur"


@pytest.fixture
def fichiers(tmp_path: Path) -> Fichiers:
    """Prépare un dossier de copies, pas encore créé sur le disque.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier des copies.
    """
    return Fichiers(tmp_path / "secours", SECRET)


@pytest.fixture
def copie(horloge: Horloge) -> Copie:
    """Remplit une copie, écrite à l'heure du test.

    Args:
        horloge: L'heure du test.

    Returns:
        La copie de « acme », avec une personne connectée.
    """
    return Copie(
        client=ACME,
        nom="acme",
        ecrite_le=horloge.heure,
        version=3,
        roles=(RoleCree(str(UUID(int=9)), "Chef d'équipe", frozenset({"comptes.gerer"})),),
        sessions=(
            SessionCopiee(
                id=UUID(int=5),
                empreinte=jetons.empreinte(JETON).hex(),
                compte=UUID(int=6),
                email="awa@exemple.ci",
                nom="Awa Koné",
                roles=(MEMBRE, LECTEUR),
                double_active=False,
                cree_le=horloge.heure,
                vue_le=horloge.heure,
                preuve_le=horloge.heure,
            ),
        ),
        fermees=(UUID(int=7),),
    )


def fichier(fichiers: Fichiers, client: UUID = ACME) -> Path:
    """Donne l'emplacement d'une copie.

    Args:
        fichiers: Dossier des copies.
        client: Client de la copie.

    Returns:
        Le fichier.
    """
    return fichiers.dossier / f"{client}.copie"


def test_rend_ce_qui_a_ete_ecrit(fichiers: Fichiers, copie: Copie) -> None:
    assert fichiers.clients() == []

    fichiers.ecrire(copie)

    assert fichiers.lire(ACME) == copie
    assert fichiers.clients() == [ACME]
    # Rien d'autre ne traîne, et la machine seule la lit.
    assert list(fichiers.dossier.iterdir()) == [fichier(fichiers)]
    if os.name == "posix":
        assert fichier(fichiers).stat().st_mode & 0o777 == 0o600


def test_ne_se_lit_pas_sans_la_cle(fichiers: Fichiers, copie: Copie) -> None:
    fichiers.ecrire(copie)

    brut = fichier(fichiers).read_bytes()
    assert b"awa@exemple.ci" not in brut
    clair = secret.dechiffrer(secret.cle(SECRET, USAGE), brut, lie_a=ACME.bytes)
    assert b"awa@exemple.ci" in clair
    assert JETON.encode() not in clair
    with pytest.raises(CopieRefuseeError, match="abîmée"):
        Fichiers(fichiers.dossier, SECRET[::-1]).lire(ACME)


def test_refuse_un_fichier_change(fichiers: Fichiers, copie: Copie) -> None:
    fichiers.ecrire(copie)
    entier = fichier(fichiers).read_bytes()

    changes = [b"", entier[:5], entier[:-1], entier + b"x"]
    changes += [entier[:i] + bytes([entier[i] ^ 1]) + entier[i + 1 :] for i in range(len(entier))]
    for change in changes:
        fichier(fichiers).write_bytes(change)
        with pytest.raises(CopieRefuseeError, match="abîmée"):
            fichiers.lire(ACME)


def test_refuse_la_copie_d_un_autre_client(fichiers: Fichiers, copie: Copie) -> None:
    fichiers.ecrire(copie)
    fichier(fichiers).rename(fichier(fichiers, GLOBEX))

    with pytest.raises(CopieRefuseeError, match="abîmée"):
        fichiers.lire(GLOBEX)
    with pytest.raises(CopieRefuseeError, match="aucune copie"):
        fichiers.lire(ACME)


@pytest.mark.parametrize(
    "contenu", [b"{}", b"pas du JSON", b'{"format": 2, "copie": {}}', b'{"format": 1, "copie": {}}']
)
def test_refuse_un_format_inconnu(fichiers: Fichiers, copie: Copie, contenu: bytes) -> None:
    fichiers.ecrire(copie)
    cle = secret.cle(SECRET, USAGE)
    fichier(fichiers).write_bytes(secret.chiffrer(cle, contenu, lie_a=ACME.bytes))

    with pytest.raises(CopieRefuseeError, match="autre version"):
        fichiers.lire(ACME)


def test_refuse_une_copie_trop_vieille_ou_du_futur(
    fichiers: Fichiers, copie: Copie, horloge: Horloge
) -> None:
    fichiers.ecrire(copie)

    horloge.avancer(ALERTE)
    assert not fichiers.lire(ACME).vieille
    horloge.avancer(timedelta(seconds=1))
    assert fichiers.lire(ACME).vieille
    horloge.avancer(LIMITE - ALERTE - timedelta(seconds=1))
    assert fichiers.lire(ACME) == copie
    horloge.avancer(timedelta(seconds=1))
    with pytest.raises(CopieRefuseeError, match="7 jours"):
        fichiers.lire(ACME)

    # Une horloge remise à l'heure de quelques secondes ne prive personne du secours.
    fichiers.ecrire(replace(copie, ecrite_le=horloge.heure + timedelta(minutes=1)))
    assert fichiers.lire(ACME)
    fichiers.ecrire(replace(copie, ecrite_le=horloge.heure + timedelta(minutes=6)))
    with pytest.raises(CopieRefuseeError, match="futur"):
        fichiers.lire(ACME)


def test_une_ecriture_interrompue_garde_l_ancienne(
    fichiers: Fichiers, copie: Copie, monkeypatch: pytest.MonkeyPatch
) -> None:
    fichiers.ecrire(copie)

    def refuser(*_: object) -> None:
        """Imite un disque plein au moment du remplacement.

        Args:
            *_: Ce que « os.replace » reçoit.

        Raises:
            OSError: Toujours.
        """
        raise OSError("plus de place")

    with monkeypatch.context() as change:
        change.setattr("os.replace", refuser)
        with pytest.raises(OSError, match="plus de place"):
            fichiers.ecrire(replace(copie, version=4))
    assert fichiers.lire(ACME) == copie
    # Le reste de l'essai manqué n'est pas pris pour une copie.
    assert fichiers.clients() == [ACME]

    fichiers.ecrire(replace(copie, version=4))
    assert fichiers.lire(ACME).version == 4


def test_efface_une_copie_meme_absente(fichiers: Fichiers, copie: Copie) -> None:
    fichiers.effacer(ACME)
    fichiers.ecrire(copie)
    (fichiers.dossier / "notes.copie").write_text("autre fichier", encoding="utf-8")

    fichiers.effacer(ACME)

    assert fichiers.clients() == []
    with pytest.raises(CopieRefuseeError, match="aucune copie"):
        fichiers.lire(ACME)


def test_le_fichier_porte_la_date_de_son_contenu(
    fichiers: Fichiers, copie: Copie, horloge: Horloge
) -> None:
    fichiers.ecrire(copie)
    # Réécrite après 30 heures de panne, pour une déconnexion : ce qu'elle sait des
    # droits n'est pas plus récent, et « kora-wrapper status » lit cette date.
    horloge.avancer(timedelta(hours=30))
    fichiers.ecrire(replace(copie, sessions=()))

    assert fichier(fichiers).stat().st_mtime == copie.ecrite_le.timestamp()


@pytest.mark.parametrize("refus", [2, 3])
def test_reessaie_quand_un_antivirus_tient_le_fichier(
    fichiers: Fichiers, copie: Copie, monkeypatch: pytest.MonkeyPatch, refus: int
) -> None:
    monkeypatch.setattr("app.secours.fichiers._ESSAIS", 3)
    vrai, restants = os.replace, [None] * refus

    def tenu(ancien: Path, nouveau: Path) -> None:
        """Refuse les premiers remplacements, comme Windows.

        Args:
            ancien: Fichier à déplacer.
            nouveau: Fichier à remplacer.

        Raises:
            PermissionError: Un autre programme tient le fichier.
        """
        if restants:
            restants.pop()
            raise PermissionError("tenu")
        vrai(ancien, nouveau)

    monkeypatch.setattr("os.replace", tenu)
    if refus == 3:
        with pytest.raises(PermissionError):
            fichiers.ecrire(copie)
    else:
        fichiers.ecrire(copie)
        assert fichiers.lire(ACME) == copie
