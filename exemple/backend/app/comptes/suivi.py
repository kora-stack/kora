"""Auteur et date des changements, prêts à montrer.

La base garde des comptes ; une personne lit des noms. Les deux se rejoignent ici.
"""

import json
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.base.corbeille import DUREE
from app.base.modeles import Jetable, Suivie
from app.base.portees import EQUIPE, TOUTES, Limites
from app.base.tables import COMPTE, LIMITES
from app.comptes.modeles import Compte
from app.contrats.commun import AQui, Limite, Portee, Suivi
from app.droits.modeles import MembreDeLEquipe


async def lire_le_suivi(session: AsyncSession, lignes: Sequence[Suivie]) -> list[Suivi]:
    """Dit qui a ajouté, changé et supprimé chaque ligne, et quand.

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
    comptes = {
        compte
        for ligne in lignes
        for compte in (ligne.ajoute_par, ligne.modifie_par, _suppression(ligne)[1])
    }
    comptes.discard(None)
    noms: dict[UUID | None, str] = {}
    if comptes:
        voulus = sa.select(Compte.id, Compte.nom).where(Compte.id.in_(comptes))
        for compte, nom in await session.execute(voulus):
            noms[compte] = nom
    moi, equipe = await _collegues(session)
    suivis: list[Suivi] = []
    for ligne in lignes:
        supprime_le, supprime_par = _suppression(ligne)
        suivis.append(
            Suivi(
                ajoute_le=ligne.ajoute_le,
                ajoute_par=noms.get(ligne.ajoute_par),
                modifie_le=ligne.modifie_le,
                modifie_par=noms.get(ligne.modifie_par),
                supprime_le=supprime_le,
                supprime_par=noms.get(supprime_par),
                efface_le=supprime_le and supprime_le + DUREE,
                a_qui=_a_qui(ligne, moi, equipe),
            )
        )
    return suivis


def montrer_les_limites(limites: Limites) -> list[Limite]:
    """Met des limites dans la forme des contrats.

    Args:
        limites: Portée de chaque droit limité. Un droit qui vaut pour tout n'est pas montré.

    Returns:
        Une limite par droit, par ordre alphabétique.
    """
    return [
        Limite(droit=droit, portee=Portee(portee))
        for droit, portee in sorted(limites.items())
        if portee != TOUTES
    ]


def _a_qui(ligne: Suivie, moi: UUID | None, equipe: frozenset[UUID]) -> AQui | None:
    """Dit à qui est une ligne, vu de la personne de la session.

    Args:
        ligne: La ligne.
        moi: Son compte, ou None si cela ne lui sert à rien.
        equipe: Comptes de ses équipes.

    Returns:
        À elle, à une personne de son équipe, ou à une autre. None quand « moi » est vide.
    """
    if moi is None:
        return None
    if ligne.ajoute_par == moi:
        return AQui.moi
    return AQui.equipe if ligne.ajoute_par in equipe else AQui.autre


async def _collegues(session: AsyncSession) -> tuple[UUID | None, frozenset[UUID]]:
    """Dit pour qui la session travaille, et avec qui cette personne fait équipe.

    Args:
        session: Session de la base.

    Returns:
        Son compte, et ceux de ses équipes. None pour l'application seule, et pour une personne
        dont aucun droit n'est limité : tout lui est permis, à qui que soit la ligne. Les équipes
        ne sont lues que si un de ses droits s'y limite.
    """
    compte, limites = session.info.get(COMPTE), session.info.get(LIMITES, "{}")
    portees = set(json.loads(limites).values())
    if compte is None or portees <= {TOUTES}:
        return None, frozenset()
    moi = UUID(compte)
    if EQUIPE not in portees:
        return moi, frozenset()
    mien, autre = aliased(MembreDeLEquipe), aliased(MembreDeLEquipe)
    lus = await session.scalars(
        sa.select(autre.compte_id)
        .join(mien, mien.equipe_id == autre.equipe_id)
        .where(mien.compte_id == moi)
        .distinct()
    )
    return moi, frozenset(lus)


def _suppression(ligne: Suivie) -> tuple[datetime | None, UUID | None]:
    """Lit quand et par qui une ligne a été mise dans la corbeille.

    Args:
        ligne: La ligne. Sa table n'a pas forcément de corbeille.

    Returns:
        La date et le compte, ou deux fois None.
    """
    return (ligne.supprime_le, ligne.supprime_par) if isinstance(ligne, Jetable) else (None, None)


async def _relire(session: AsyncSession, lignes: Sequence[Suivie]) -> None:
    """Relit les lignes dont le suivi en mémoire est dépassé.

    C'est le cas après un « update » sans « returning » : SQLAlchemy sait que la base a changé
    ces colonnes, pas ce qu'elle y a mis. Les lire ferait une requête cachée, donc une erreur.

    Args:
        session: Session de la base.
        lignes: Les lignes. Elles sont modifiées.
    """
    colonnes = {*Suivie.__annotations__, *Jetable.__annotations__}
    for ligne in lignes:
        if depassees := colonnes & sa.inspect(ligne).expired_attributes:
            await session.refresh(ligne, depassees)
