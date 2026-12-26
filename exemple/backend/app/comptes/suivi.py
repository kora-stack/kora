"""Auteur et date des changements, prêts à montrer.

La base garde des comptes ; une personne lit des noms. Les deux se rejoignent ici.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.modeles import Suivie
from app.comptes.modeles import Compte
from app.contrats.commun import Suivi


async def lire_le_suivi(session: AsyncSession, lignes: Sequence[Suivie]) -> list[Suivi]:
    """Dit qui a ajouté et changé chaque ligne, et quand.

    À appeler une fois pour toute une page : les noms viennent d'une seule requête, quel que
    soit le nombre de lignes. Un compte désactivé garde son nom.

    Args:
        session: Session de la base.
        lignes: Lignes d'une table dont les changements sont suivis.

    Returns:
        Le suivi de chaque ligne, dans le même ordre.

    Example:
        ::

            suivis = await lire_le_suivi(session, factures)
            for facture, suivi in zip(factures, suivis, strict=True):
                print(facture.numero, suivi.ajoute_par)
    """
    await _relire(session, lignes)
    comptes = {compte for ligne in lignes for compte in (ligne.ajoute_par, ligne.modifie_par)}
    comptes.discard(None)
    noms: dict[UUID | None, str] = {}
    if comptes:
        voulus = sa.select(Compte.id, Compte.nom).where(Compte.id.in_(comptes))
        for compte, nom in await session.execute(voulus):
            noms[compte] = nom
    return [
        Suivi(
            ajoute_le=ligne.ajoute_le,
            ajoute_par=noms.get(ligne.ajoute_par),
            modifie_le=ligne.modifie_le,
            modifie_par=noms.get(ligne.modifie_par),
        )
        for ligne in lignes
    ]


async def _relire(session: AsyncSession, lignes: Sequence[Suivie]) -> None:
    """Relit les lignes dont le suivi en mémoire est dépassé.

    C'est le cas après un « update » sans « returning » : SQLAlchemy sait que la base a changé
    ces colonnes, pas ce qu'elle y a mis. Les lire ferait une requête cachée, donc une erreur.

    Args:
        session: Session de la base.
        lignes: Les lignes. Elles sont modifiées.
    """
    colonnes = set(Suivie.__annotations__)
    for ligne in lignes:
        if depassees := colonnes & sa.inspect(ligne).expired_attributes:
            await session.refresh(ligne, depassees)
