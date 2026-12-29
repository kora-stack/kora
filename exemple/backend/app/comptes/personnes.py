"""Personne de l'application désignée par un champ, comme le mécanicien chargé d'une voiture.

La base garde l'identifiant de son compte, et la page montre son nom. C'est un lien comme un autre
(app/base/liens.py), sauf que la personne n'est pas dans un module : elle est dans les comptes.

Un compte désactivé n'est plus proposé. Les fiches qui le désignent gardent son nom, et se
corrigent sans avoir à le changer : la personne est peut-être seulement en congé.

Example:
    Le « depot.py » des voitures, et sa migration::

        LIENS = {"mecanicien": personnes.LIEN}

        relier("voitures", "mecanicien", "comptes")
"""

from collections.abc import Collection, Iterable
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base import liens
from app.base.listes import lire_page
from app.base.recherche import contient, sans_accent
from app.comptes.modeles import Compte
from app.droits.politique import CONNECTE
from app.saisie import normaliser

DESACTIVE = "compte désactivé"
"""Ajouté au nom d'une personne dont le compte ne sert plus."""

ABSENTE = (
    "Cette personne n'est pas dans l'application, ou son compte est désactivé. "
    "Choisissez-en une autre."
)
HOMONYMES = (
    "{nombre} personnes s'appellent « {nom} », et rien ne dit laquelle. "
    "Ajoutez cette ligne à la page : leur adresse les y distingue."
)

_ECRIRE = (".ajouter", ".modifier")
"""Fin du nom des droits de qui remplit des fiches."""


def _presentes() -> sa.ColumnElement[bool]:
    """Écrit la condition qui ne garde que les personnes à proposer.

    Returns:
        La condition. Une personne invitée n'a pas de nom tant qu'elle n'est pas venue : il n'y
        aurait rien à montrer.
    """
    return sa.and_(Compte.actif, Compte.nom != "")


def peut_choisir(droits: Iterable[str]) -> bool:
    """Dit si une personne peut voir la liste des noms.

    Args:
        droits: Noms de ses droits.

    Returns:
        Vrai si elle remplit des fiches quelque part. Qui ne fait que lire ne désigne personne, et
        la liste ne le regarde pas.
    """
    return any(droit.endswith(_ECRIRE) for droit in droits)


async def chercher(
    session: AsyncSession, recherche: str, nombre: int, page: int
) -> tuple[int, list[tuple[Compte, str | None]]]:
    """Cherche des personnes par leur nom.

    Args:
        session: Session de la base.
        recherche: Mots du nom, avec ou sans accents. Jamais l'adresse, que la réponse tait.
        nombre: Nombre de personnes d'une page.
        page: Numéro de la page.

    Returns:
        Le nombre de personnes trouvées, puis celles de la page, par nom. Chacune vient avec son
        adresse si une autre porte le même nom, ou None.
    """
    cle = sans_accent(Compte.nom)
    total, comptes = await lire_page(
        session,
        sa.select(Compte)
        .where(_presentes(), contient(normaliser(recherche), cle))
        .order_by(cle, Compte.email),
        nombre,
        page,
    )
    # Cherchées à part : l'autre est peut-être sur une autre page.
    pareilles = set(
        await session.scalars(
            sa.select(sa.func.unnest(sa.func.array_agg(Compte.id)))
            .where(_presentes())
            .group_by(cle)
            .having(sa.func.count() > 1)
        )
    )
    return total, [(compte, compte.email if compte.id in pareilles else None) for compte in comptes]


async def trouver(session: AsyncSession, id: UUID) -> UUID | None:
    """Trouve une personne que l'on peut désigner.

    Args:
        session: Session de la base.
        id: Son compte.

    Returns:
        Son compte, ou None s'il n'existe pas chez ce client ou s'il est désactivé.
    """
    return await session.scalar(sa.select(Compte.id).where(Compte.id == id, _presentes()))


async def nommer(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, str]:
    """Donne le nom de personnes, y compris celles dont le compte est désactivé.

    Args:
        session: Session de la base.
        ids: Leurs comptes.

    Returns:
        Les noms, par compte. Celui d'un compte désactivé le dit.
    """
    if not ids:
        return {}
    lus = await session.execute(
        sa.select(Compte.id, Compte.nom, Compte.actif).where(Compte.id.in_(set(ids)))
    )
    return {id: nom if actif else f"{nom} ({DESACTIVE})" for id, nom, actif in lus}


async def designer(session: AsyncSession, noms: Collection[str]) -> dict[str, list[UUID]]:
    """Trouve les personnes qui portent des noms écrits dans un fichier Excel.

    Args:
        session: Session de la base.
        noms: Les noms écrits.

    Returns:
        Les comptes de chaque nom. Un nom que personne ne porte, ou dont le compte est désactivé,
        n'y est pas.
    """
    return await liens.designer(session, Compte, Compte.nom, noms, _presentes())


LIEN = liens.Lien(trouver, nommer, CONNECTE, designer, ABSENTE, HOMONYMES)
"""À mettre dans les « LIENS » d'un module, pour un champ qui désigne une personne."""
