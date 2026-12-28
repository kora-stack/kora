"""Liens : la façon de choisir son mot de passe, la première fois ou après un oubli.

Un lien ressemble à « https://acme.exemple.ci/activer/#<jeton> ». Ce qui suit « # »
n'est jamais envoyé au serveur avec l'adresse : le jeton n'entre dans aucun journal.
"""

from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.comptes import jetons
from app.comptes.modeles import Compte, Lien

DUREE = timedelta(hours=24)


async def creer(session: AsyncSession, compte: UUID, *, garder: bool = False) -> str:
    """Crée le lien d'un compte. Celui d'avant ne sert plus.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.
        garder: Vrai pour laisser servir ceux d'avant. N'importe qui peut demander un lien pour une
            autre personne : il ne doit pas éteindre celui qu'elle est en train d'ouvrir. Les
            périmés s'effacent quand même.

    Returns:
        Le jeton à mettre dans l'adresse. Il ne se retrouve pas ensuite.
    """
    # Un seul à la fois : deux demandes simultanées laisseraient deux liens valables.
    await session.execute(sa.select(Compte.id).where(Compte.id == compte).with_for_update())
    await retirer(session, compte, perimes=garder)
    jeton, empreinte = jetons.nouveau()
    session.add(Lien(compte_id=compte, jeton=empreinte, expire_le=horloge.maintenant() + DUREE))
    await session.flush()
    return jeton


async def retirer(session: AsyncSession, compte: UUID, *, perimes: bool = False) -> None:
    """Éteint les liens d'un compte qui n'ont pas servi.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.
        perimes: Vrai pour n'effacer que ceux dont les 24 heures sont passées.
    """
    ordre = sa.delete(Lien).where(Lien.compte_id == compte, Lien.employe_le.is_(None))
    if perimes:
        ordre = ordre.where(Lien.expire_le <= horloge.maintenant())
    await session.execute(ordre)


async def lire(session: AsyncSession, jeton: str) -> Compte | None:
    """Trouve le compte d'un lien, sans l'employer.

    L'aperçu d'une messagerie ou un double-clic ne l'use donc pas.

    Args:
        session: Session de la base.
        jeton: Jeton reçu.

    Returns:
        Le compte, ou None si le lien est inconnu, employé, périmé ou remplacé, ou si
        le compte est désactivé.
    """
    return await session.scalar(
        sa.select(Compte)
        .join(Lien, sa.and_(Lien.tenant_id == Compte.tenant_id, Lien.compte_id == Compte.id))
        .where(_valable(jeton), Compte.actif)
    )


async def employer(session: AsyncSession, jeton: str) -> datetime | None:
    """Consomme un lien.

    Args:
        session: Session de la base.
        jeton: Jeton reçu.

    Returns:
        La date où il a été créé, ou None s'il ne sert plus. De deux demandes arrivées
        ensemble, une seule reçoit la date.
    """
    expire_le = await session.scalar(
        sa.update(Lien)
        .where(_valable(jeton))
        .values(employe_le=horloge.maintenant())
        .returning(Lien.expire_le)
    )
    return expire_le - DUREE if expire_le else None


def _valable(jeton: str) -> sa.ColumnElement[bool]:
    """Écrit la condition d'un lien qui peut encore servir.

    Args:
        jeton: Jeton reçu.

    Returns:
        La condition, à mettre dans une requête sur « Lien ».
    """
    return sa.and_(
        Lien.jeton == jetons.empreinte(jeton),
        Lien.employe_le.is_(None),
        Lien.expire_le > horloge.maintenant(),
    )
