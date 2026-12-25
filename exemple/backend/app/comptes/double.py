"""Double authentification : un code du téléphone en plus du mot de passe.

Le téléphone et le serveur partagent un secret, et en tirent le même code à six
chiffres toutes les 30 secondes (TOTP, RFC 6238). Toute application de codes
convient. Dix codes de secours remplacent un téléphone perdu.
"""

import hmac
import secrets
from typing import Literal
from uuid import UUID

import segno
import sqlalchemy as sa
from pyotp import random_base32
from pyotp.totp import TOTP
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.comptes import jetons
from app.comptes.modeles import CodeDeSecours, Compte
from app.projet import NOM
from app.reglages import Reglages
from app.secret import chiffrer, cle, dechiffrer

type CodeEmploye = Literal["le code du téléphone", "un code de secours"]
"""Sorte de code acceptée, telle que le journal l'écrit."""

NOMBRE_DE_CODES = 10

_PERIODE = 30
_ECART = 1
"""Périodes acceptées avant et après l'heure du serveur : le temps de recopier le
code, et une horloge un peu fausse."""

# Sans i, l, o ni u : les codes de secours se recopient à la main.
_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"


async def preparer(session: AsyncSession, compte: Compte, reglages: Reglages) -> tuple[str, str]:
    """Tire un secret à mettre dans le téléphone. L'ancien sert jusqu'à « activer ».

    Args:
        session: Session de la base.
        compte: Compte de la personne.
        reglages: Réglages, dont le secret chiffre celui-ci.

    Returns:
        L'image à scanner, écrite dans une adresse « data: », et le secret à recopier.
        L'image est faite ici : la demander à un site extérieur lui donnerait le secret.
    """
    secret = random_base32()
    compte.secret_propose = chiffrer(_cle(reglages), secret.encode(), lie_a=compte.id.bytes)
    await session.flush()
    adresse = TOTP(secret).provisioning_uri(name=compte.email, issuer_name=NOM)
    # Fond blanc écrit dans l'image : elle se scanne aussi sur une page sombre.
    return segno.make(adresse, error="m").svg_data_uri(scale=5, light="#fff"), secret


async def activer(
    session: AsyncSession, compte: Compte, code: str, reglages: Reglages
) -> list[str] | None:
    """Active le secret préparé, si le téléphone donne le bon code.

    Args:
        session: Session de la base.
        compte: Compte de la personne.
        code: Code lu sur le téléphone.
        reglages: Réglages de l'application.

    Returns:
        Les codes de secours, ou None si le code n'est pas bon ou si rien n'est préparé.

    Raises:
        SecretIllisibleError: Le secret de l'application a changé depuis.
    """
    if compte.secret_propose is None:
        return None
    pas = _pas_du_code(compte.secret_propose, compte, _sans_espaces(code), reglages)
    if pas is None:
        return None
    compte.secret_du_code, compte.secret_propose = compte.secret_propose, None
    compte.dernier_pas = pas
    return await refaire_les_codes(session, compte.id)


async def accepter(
    session: AsyncSession, compte: Compte, code: str, reglages: Reglages
) -> CodeEmploye | None:
    """Contrôle un code du téléphone ou un code de secours, et le consomme.

    Args:
        session: Session de la base.
        compte: Compte de la personne, où la double authentification est active.
        code: Code saisi. Les espaces et les tirets ne comptent pas.
        reglages: Réglages de l'application.

    Returns:
        Ce qui a servi, pour le journal, ou None si le code n'est pas bon. Un code n'est
        accepté qu'une fois, même si deux demandes arrivent ensemble.

    Raises:
        SecretIllisibleError: Le secret de l'application a changé. Un code de secours
            marche encore.
    """
    code = _sans_espaces(code)
    if len(code) != 6:
        employe = await session.scalar(
            sa.update(CodeDeSecours)
            .where(
                CodeDeSecours.compte_id == compte.id,
                CodeDeSecours.empreinte == jetons.empreinte(code),
                CodeDeSecours.employe_le.is_(None),
            )
            .values(employe_le=horloge.maintenant())
            .returning(CodeDeSecours.id)
        )
        return "un code de secours" if employe is not None else None
    if compte.secret_du_code is None:
        return None
    pas = _pas_du_code(compte.secret_du_code, compte, code, reglages)
    if pas is None:
        return None
    # La condition est dans l'ordre SQL : de deux demandes simultanées, la seconde
    # attend la première, puis ne trouve plus rien à modifier.
    accepte = await session.scalar(
        sa.update(Compte)
        .where(Compte.id == compte.id, Compte.dernier_pas < pas)
        .values(dernier_pas=pas)
        .returning(Compte.id)
    )
    return "le code du téléphone" if accepte is not None else None


async def refaire_les_codes(session: AsyncSession, compte: UUID) -> list[str]:
    """Remplace les codes de secours d'un compte.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Returns:
        Les nouveaux codes, à montrer une seule fois. Ils ne se retrouvent pas ensuite.
    """
    await session.execute(sa.delete(CodeDeSecours).where(CodeDeSecours.compte_id == compte))
    codes: list[str] = []
    for _ in range(NOMBRE_DE_CODES):
        # 80 bits de hasard : l'empreinte volée ne permet pas de les retrouver.
        code = "".join(secrets.choice(_ALPHABET) for _ in range(16))
        session.add(CodeDeSecours(compte_id=compte, empreinte=jetons.empreinte(code)))
        codes.append("-".join(code[i : i + 4] for i in range(0, 16, 4)))
    await session.flush()
    return codes


async def codes_restants(session: AsyncSession, compte: UUID) -> int:
    """Compte les codes de secours qui n'ont pas servi.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Returns:
        Leur nombre.
    """
    nombre = await session.scalar(
        sa.select(sa.func.count())
        .select_from(CodeDeSecours)
        .where(CodeDeSecours.compte_id == compte, CodeDeSecours.employe_le.is_(None))
    )
    return nombre or 0


async def retirer(session: AsyncSession, compte: Compte) -> None:
    """Retire la double authentification et les codes de secours.

    Args:
        session: Session de la base.
        compte: Le compte.
    """
    compte.secret_du_code = compte.secret_propose = None
    await session.execute(sa.delete(CodeDeSecours).where(CodeDeSecours.compte_id == compte.id))


def _pas_du_code(chiffre: bytes, compte: Compte, code: str, reglages: Reglages) -> int | None:
    """Cherche à quelle période de 30 secondes un code correspond.

    Args:
        chiffre: Secret chiffré du téléphone.
        compte: Compte à qui il appartient.
        code: Code saisi, sans espace.
        reglages: Réglages de l'application.

    Returns:
        Le numéro de la période, ou None si le code n'est bon pour aucune.

    Raises:
        SecretIllisibleError: Le secret de l'application a changé.
    """
    secret = dechiffrer(_cle(reglages), chiffre, lie_a=compte.id.bytes).decode()
    telephone = TOTP(secret, interval=_PERIODE)
    actuel = int(horloge.maintenant().timestamp()) // _PERIODE
    for pas in range(actuel - _ECART, actuel + _ECART + 1):
        # Même durée quel que soit le premier chiffre faux.
        if hmac.compare_digest(telephone.generate_otp(pas).encode(), code.encode()):
            return pas
    return None


def _sans_espaces(code: str) -> str:
    """Ramène un code saisi à la forme où il est comparé.

    Args:
        code: Code saisi, comme « 123 456 » ou « ABCD-EFGH-JKMN-PQRS ».

    Returns:
        Le code sans espace ni tiret, en minuscules.
    """
    return "".join(c for c in code if not c.isspace() and c != "-").lower()


def _cle(reglages: Reglages) -> bytes:
    """Donne la clé qui chiffre les secrets des téléphones.

    Args:
        reglages: Réglages de l'application.

    Returns:
        La clé, réservée à cet usage.
    """
    return cle(reglages.secret, "double authentification")
