"""Mots de passe : ce qui est accepté, et ce qui est gardé.

La règle est la longueur, pas les majuscules ni les chiffres : une phrase se
retient et ne se devine pas. Seule une empreinte Argon2id va dans la base.
"""

import asyncio
import functools
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.projet import IDENTIFIANT

LONGUEUR_MINIMALE = 12
LONGUEUR_MAXIMALE = 256
"""Bien au-delà d'une phrase. Sans maximum, un texte énorme occuperait le serveur."""

_RESTE_MINIMAL = 8
"""Caractères qu'un mot de passe garde une fois retirés l'e-mail et le nom de
l'application. « awa.kone12345 » n'en garde que cinq."""

_VARIETE_MINIMALE = 5
"""Caractères différents : « aaaaaaaaaaaa » n'en a qu'un."""

# Réglages de la RFC 9106 pour une machine à mémoire limitée : 64 Mo et environ
# 50 ms par calcul. Ils sont écrits dans chaque empreinte.
_ARGON2 = PasswordHasher(time_cost=3, memory_cost=65_536, parallelism=4)

# Deux calculs à la fois, soit 128 Mo : cent connexions simultanées attendent leur
# tour au lieu d'épuiser la mémoire. Et la boucle de l'application reste libre.
_FILS = ThreadPoolExecutor(2, thread_name_prefix="argon2")


class MotDePasseRefuseError(Exception):
    """Un mot de passe est trop facile à deviner, ou trop long.

    Le message dit pourquoi, sans citer le mot de passe ; il peut être montré tel
    quel.
    """


def verifier_regles(mot_de_passe: str, email: str) -> None:
    """Refuse un mot de passe facile à deviner. À appeler quand il est choisi.

    Args:
        mot_de_passe: Mot de passe proposé.
        email: Adresse du compte.

    Raises:
        MotDePasseRefuseError: Il est trop court, trop long, courant, ou fait surtout
            de l'e-mail ou du nom de l'application.
    """
    if len(mot_de_passe) > LONGUEUR_MAXIMALE:
        raise MotDePasseRefuseError(
            f"Ce mot de passe est trop long : {LONGUEUR_MAXIMALE} caractères au plus."
        )
    normal = _normaliser(mot_de_passe).lower()
    if len(normal) < LONGUEUR_MINIMALE:
        raise MotDePasseRefuseError(
            f"Ce mot de passe est trop court : {LONGUEUR_MINIMALE} caractères au moins. "
            "Une phrase facile à retenir convient."
        )
    if _reste_sans(normal, email, email.partition("@")[0]) < _RESTE_MINIMAL:
        raise MotDePasseRefuseError("Ce mot de passe ressemble trop à votre adresse e-mail.")
    if _reste_sans(normal, IDENTIFIANT) < _RESTE_MINIMAL:
        raise MotDePasseRefuseError("Ce mot de passe ressemble trop au nom de l'application.")
    if len(set(normal)) < _VARIETE_MINIMALE or normal in _courants():
        raise MotDePasseRefuseError("Ce mot de passe est trop courant : il se devine en premier.")


async def empreinte(mot_de_passe: str) -> str:
    """Calcule ce qui sera gardé d'un mot de passe.

    Args:
        mot_de_passe: Mot de passe choisi, déjà accepté par « verifier_regles ».

    Returns:
        L'empreinte, différente à chaque appel, à donner à « convient ».
    """
    return await asyncio.get_running_loop().run_in_executor(
        _FILS, _calculer, _normaliser(mot_de_passe)
    )


async def convient(empreinte: str | None, mot_de_passe: str) -> bool:
    """Dit si un mot de passe est celui d'un compte.

    Args:
        empreinte: Empreinte gardée, ou None si le compte n'existe pas ou n'a pas de
            mot de passe. Le calcul se fait quand même : répondre plus vite dirait
            quelles adresses ont un compte.
        mot_de_passe: Mot de passe reçu.

    Returns:
        Vrai s'il correspond. Toujours faux sans empreinte.
    """
    if len(mot_de_passe) > LONGUEUR_MAXIMALE:
        # Ce n'est celui de personne. Le calcul se fait quand même, sur un texte court.
        empreinte, mot_de_passe = None, ""
    correct = await asyncio.get_running_loop().run_in_executor(
        _FILS, _comparer, empreinte, _normaliser(mot_de_passe)
    )
    return correct and empreinte is not None


def _calculer(mot_de_passe: str) -> str:
    """Calcule une empreinte Argon2id. Lent : à appeler dans un fil à part.

    Args:
        mot_de_passe: Mot de passe normalisé.

    Returns:
        L'empreinte, avec ses réglages.
    """
    return _ARGON2.hash(mot_de_passe)


def _comparer(empreinte: str | None, mot_de_passe: str) -> bool:
    """Compare un mot de passe à une empreinte. Lent, comme « _calculer ».

    Args:
        empreinte: Empreinte gardée. None la remplace par celle d'un inconnu.
        mot_de_passe: Mot de passe normalisé.

    Returns:
        Vrai s'il correspond.
    """
    # Demandée dans tous les cas : son premier calcul ne trahit pas un inconnu.
    inconnu = _empreinte_d_un_inconnu()
    try:
        return _ARGON2.verify(empreinte or inconnu, mot_de_passe)
    except VerifyMismatchError:
        return False


@functools.cache
def _empreinte_d_un_inconnu() -> str:
    """Donne l'empreinte à laquelle se compare le mot de passe d'un compte absent.

    Returns:
        Une empreinte aux mêmes réglages que les vraies, donc aussi lente.
    """
    return _calculer("compte absent")


def _normaliser(mot_de_passe: str) -> str:
    """Donne une seule écriture à ce qui s'affiche pareil.

    Args:
        mot_de_passe: Mot de passe saisi.

    Returns:
        Sa forme NFKC : « é » est un seul caractère, quel que soit le clavier.
    """
    return unicodedata.normalize("NFKC", mot_de_passe)


def _reste_sans(mot_de_passe: str, *mots: str) -> int:
    """Compte ce qu'un mot de passe garde sans certains mots.

    Args:
        mot_de_passe: Mot de passe en minuscules.
        *mots: Mots à retirer. Ceux de moins de trois lettres ou chiffres sont
            gardés : ils se trouvent par hasard dans n'importe quelle phrase.

    Returns:
        Le nombre de lettres et de chiffres restants.
    """
    reste = "".join(filter(str.isalnum, mot_de_passe))
    for mot in mots:
        lettres = "".join(filter(str.isalnum, mot.lower()))
        if len(lettres) >= 3:
            reste = reste.replace(lettres, "")
    return len(reste)


@functools.cache
def _courants() -> frozenset[str]:
    """Lit la liste des mots de passe courants, livrée avec l'application.

    Returns:
        Les mots de passe, en minuscules. Rien ne part sur Internet.
    """
    texte = Path(__file__).with_name("mots_de_passe_courants.txt").read_text(encoding="utf-8")
    return frozenset(ligne for ligne in texte.splitlines() if not ligne.startswith("#"))
