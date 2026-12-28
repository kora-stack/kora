"""Ce que la page « Travaux » montre, et les deux décisions qu'elle permet."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.listes import lire_page
from app.comptes.modeles import Compte
from app.contrats.travaux import EtatDuTravail, TravailSuivi, TravauxListe, Vue
from app.erreurs import ProblemeError
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail

A_DECIDER = (Etat.RETARD, Etat.ECHEC)
TERMINES = (Etat.FINI, Etat.ABANDONNE)

ABSENT = "Ce travail n'est plus dans la liste."
EN_COURS = "Ce travail est en train de se faire. Attendez sa fin."
REVIENT = "Ce travail revient de lui-même : il ne s'abandonne pas."
DEJA = "Ce travail n'attend plus de décision. Rechargez la page."
RETIRE = "L'application ne connaît plus ce travail. Vous pouvez seulement l'abandonner."


async def lister(
    session: AsyncSession,
    connus: Mapping[str, Travail[Any]],
    voir: Vue,
    page: int,
    nombre: int,
) -> TravauxListe:
    """Donne une page de travaux.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        voir: Lesquels montrer.
        page: Numéro de la page, à partir de 1.
        nombre: Nombre de travaux d'une page.

    Returns:
        La page.
    """
    voulus = sa.select(LigneDeTravail)
    match voir:
        case Vue.a_decider:
            voulus = voulus.where(LigneDeTravail.etat.in_(A_DECIDER)).order_by(
                LigneDeTravail.a_faire_le.desc(), LigneDeTravail.id
            )
        case Vue.a_venir:
            voulus = voulus.where(LigneDeTravail.etat == Etat.ATTENTE).order_by(
                LigneDeTravail.a_faire_le, LigneDeTravail.id
            )
        case Vue.termines:
            voulus = voulus.where(LigneDeTravail.etat.in_(TERMINES)).order_by(
                LigneDeTravail.fini_le.desc(), LigneDeTravail.id
            )
    total, lignes = await lire_page(session, voulus, nombre, page)
    return TravauxListe(
        total=total,
        pages=max(1, -(-total // nombre)),
        elements=await _montrer(session, connus, lignes),
    )


async def relancer(
    session: AsyncSession, connus: Mapping[str, Travail[Any]], travail: UUID, par: UUID
) -> TravailSuivi:
    """Remet un travail en échec ou en retard dans la file, avec tous ses essais.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        travail: Le travail.
        par: Compte de qui le décide.

    Returns:
        Le travail, de nouveau en attente.

    Raises:
        ProblemeError: Il n'existe plus : 404. Il n'est ni en échec ni en retard, ou l'application
            ne sait plus le faire : 409.
    """
    ligne = await _verrouiller(session, travail)
    if ligne.etat not in A_DECIDER:
        raise ProblemeError(409, DEJA)
    if ligne.genre not in connus:
        raise ProblemeError(409, RETIRE)
    # Celui qui revient de lui-même a déjà sa prochaine fois dans la file : celui-ci est en plus.
    ligne.regulier = False
    ligne.etat, ligne.a_faire_le = Etat.ATTENTE, horloge.maintenant()
    ligne.essais, ligne.erreur, ligne.commence_le, ligne.fini_le = 0, None, None, None
    ligne.decide_par = par
    await session.flush()
    return (await _montrer(session, connus, [ligne]))[0]


async def abandonner(
    session: AsyncSession, connus: Mapping[str, Travail[Any]], travail: UUID, par: UUID
) -> TravailSuivi:
    """Renonce à un travail.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        travail: Le travail.
        par: Compte de qui le décide.

    Returns:
        Le travail, abandonné.

    Raises:
        ProblemeError: Il n'existe plus : 404. Il se fait en ce moment, il est terminé, ou il
            attend sa prochaine fois : 409.
    """
    ligne = await _verrouiller(session, travail)
    if ligne.etat in TERMINES:
        raise ProblemeError(409, DEJA)
    if ligne.etat == Etat.ATTENTE and ligne.regulier:
        raise ProblemeError(409, REVIENT)
    ligne.etat, ligne.fini_le, ligne.decide_par = Etat.ABANDONNE, horloge.maintenant(), par
    await session.flush()
    return (await _montrer(session, connus, [ligne]))[0]


async def _verrouiller(session: AsyncSession, travail: UUID) -> LigneDeTravail:
    """Prend un travail pour décider de son sort.

    Args:
        session: Session de la base.
        travail: Le travail.

    Returns:
        Le travail, verrouillé.

    Raises:
        ProblemeError: Il n'existe plus : 404. Un ouvrier le fait en ce moment : 409.
    """
    voulu = sa.select(LigneDeTravail).where(LigneDeTravail.id == travail)
    ligne = await session.scalar(voulu.with_for_update(skip_locked=True))
    if ligne is not None:
        return ligne
    if await session.scalar(voulu) is None:
        raise ProblemeError(404, ABSENT)
    raise ProblemeError(409, EN_COURS)


async def _montrer(
    session: AsyncSession, connus: Mapping[str, Travail[Any]], lignes: Sequence[LigneDeTravail]
) -> list[TravailSuivi]:
    """Met des travaux dans la forme du contrat, sans leurs données.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        lignes: Les travaux.

    Returns:
        Les mêmes, dans le même ordre.
    """
    comptes = {compte for ligne in lignes for compte in (ligne.lance_par, ligne.decide_par)}
    comptes.discard(None)
    noms: dict[UUID | None, str] = {}
    if comptes:
        voulus = sa.select(Compte.id, Compte.nom).where(Compte.id.in_(comptes))
        for compte, nom in await session.execute(voulus):
            noms[compte] = nom
    suivis: list[TravailSuivi] = []
    for ligne in lignes:
        connu = connus.get(ligne.genre)
        commence = ligne.etat == Etat.ATTENTE and ligne.commence_le is not None
        suivis.append(
            TravailSuivi(
                id=ligne.id,
                titre=connu.titre if connu else ligne.genre,
                etat=EtatDuTravail.en_cours if commence else EtatDuTravail(ligne.etat),
                regulier=ligne.regulier,
                a_faire_le=ligne.a_faire_le,
                essais=ligne.essais,
                essais_permis=connu.essais if connu else None,
                erreur=ligne.erreur,
                lance_le=ligne.lance_le,
                lance_par=noms.get(ligne.lance_par),
                fini_le=ligne.fini_le,
                decide_par=noms.get(ligne.decide_par),
            )
        )
    return suivis
