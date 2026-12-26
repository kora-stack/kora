"""Lecture d'une liste page par page, sans compter pour rien.

Compter les lignes trouvées coûte autant que les chercher : sur une recherche, qui les relit
toutes, cela double le temps. Or une page qui n'est pas pleine est la dernière : le total
s'en déduit.
"""

from typing import Annotated

import sqlalchemy as sa
from fastapi import Query
from sqlalchemy.ext.asyncio import AsyncSession

PAR_PAGE = 50
"""Lignes d'une page, sans autre demande. La page « Liste » compte dessus (lib/place.ts)."""

NOMBRE_MAXIMAL = 100
"""Lignes d'une page, au plus : aucune demande ne peut faire lire toute la table."""

Page = Annotated[int, Query(ge=1, le=1_000_000)]
"""Numéro d'une page, pour une route."""

Nombre = Annotated[int, Query(ge=1, le=NOMBRE_MAXIMAL)]
"""Nombre de lignes d'une page, pour une route."""


def compter_les_pages(total: int, nombre: int) -> int:
    """Compte les pages d'une liste.

    Args:
        total: Nombre de lignes de toute la liste.
        nombre: Nombre de lignes d'une page.

    Returns:
        Le nombre de pages. 0 si la liste est vide.
    """
    return -(-total // nombre)


async def lire_page[Ligne](
    session: AsyncSession, voulues: sa.Select[Ligne], taille: int, page: int = 1
) -> tuple[int, list[Ligne]]:
    """Lit une page d'une liste, et dit combien de lignes la liste contient.

    À prendre pour toute liste montrée par morceaux. Le total n'est demandé à la base que si
    la page est pleine, ou vide sans être la première.

    Args:
        session: Session de la base.
        voulues: Requête qui choisit les lignes et les range, sans limite. L'ordre ne doit
            laisser aucune égalité : une ligne pourrait sinon paraître sur deux pages.
        taille: Nombre de lignes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre de lignes de toute la liste, et celles de la page.

    Example:
        ::

            total, lignes = await lire_page(session, sa.select(Facture).order_by(Facture.id), 50)
    """
    debut = (page - 1) * taille
    lignes = list(await session.scalars(voulues.limit(taille).offset(debut)))
    if len(lignes) < taille and (lignes or page == 1):
        return debut + len(lignes), lignes
    # L'ordre ne change pas le nombre : le garder ferait trier pour rien.
    toutes = voulues.order_by(None).subquery()
    return await session.scalar(sa.select(sa.func.count()).select_from(toutes)) or 0, lignes
