"""Ce que la page « Travaux » montre, et les deux décisions qu'elle permet."""

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import horloge
from app.base.listes import lire_page
from app.comptes.modeles import Compte
from app.contrats.travaux import EtatDuTravail, MessageLu, TravailSuivi, TravauxListe, Vue
from app.courriel.poste import ENVOI, ILLISIBLE, Pli, Poste
from app.erreurs import ProblemeError
from app.secret import SecretIllisibleError
from app.travaux.ouvriers import Ouvriers
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail

A_DECIDER = (Etat.RETARD, Etat.ECHEC)
TERMINES = (Etat.FINI, Etat.ABANDONNE)

ABSENT = "Ce travail n'est plus dans la liste."
EN_COURS = "Ce travail est en train de se faire. Attendez sa fin."
REVIENT = "Ce travail revient de lui-même : il ne s'abandonne pas."
DEJA = "Ce travail n'attend plus de décision. Rechargez la page."
SANS_MESSAGE = "Il n'y a pas de message à lire ici."
RETIRE = "L'application ne connaît plus ce travail. Vous pouvez seulement l'abandonner."


async def lister(
    session: AsyncSession,
    connus: Mapping[str, Travail[Any]],
    voir: Vue,
    page: int,
    nombre: int,
    *,
    lisibles: bool,
) -> TravauxListe:
    """Donne une page de travaux.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        voir: Lesquels montrer.
        page: Numéro de la page, à partir de 1.
        nombre: Nombre de travaux d'une page.
        lisibles: Vrai si les e-mails se lisent dans la page.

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
        elements=await _montrer(session, connus, lignes, lisibles=lisibles),
    )


async def relancer(
    session: AsyncSession, connus: Mapping[str, Travail[Any]], travail: UUID, par: UUID
) -> TravailSuivi:
    """Fait un travail tout de suite, avec tous ses essais.

    Il est en échec, en retard, ou attend son prochain essai après une erreur : la boîte d'envoi
    vient d'être réglée, et personne ne veut attendre six heures.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        travail: Le travail.
        par: Compte de qui le décide.

    Returns:
        Le travail, de nouveau en attente.

    Raises:
        ProblemeError: Il n'existe plus : 404. Rien n'est à relancer, ou l'application ne sait
            plus le faire : 409.
    """
    ligne = await _verrouiller(session, travail)
    attend = ligne.etat == Etat.ATTENTE and ligne.erreur is not None
    if ligne.etat not in A_DECIDER and not attend:
        raise ProblemeError(409, DEJA)
    if ligne.genre not in connus:
        raise ProblemeError(409, RETIRE)
    # Celui qui revient de lui-même a déjà sa prochaine fois dans la file : celui-ci est en plus.
    # S'il attend encore un essai, c'est lui, la prochaine fois.
    ligne.regulier = ligne.regulier and attend
    ligne.etat, ligne.a_faire_le = Etat.ATTENTE, horloge.maintenant()
    ligne.essais, ligne.erreur, ligne.commence_le, ligne.fini_le = 0, None, None, None
    ligne.decide_par = par
    await session.flush()
    return (await _montrer(session, connus, [ligne]))[0]


async def abandonner(
    session: AsyncSession, ouvriers: Ouvriers, travail: UUID, par: UUID
) -> TravailSuivi:
    """Renonce à un travail.

    Args:
        session: Session de la base.
        ouvriers: Ceux qui font les travaux de l'application.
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
    ligne.donnees = {}  # Elles peuvent nommer une personne, et ne serviront plus.
    if ligne.erreur is not None:
        _dire_le_renoncement(session, ouvriers, ligne)
    await session.flush()
    return (await _montrer(session, ouvriers.connus, [ligne]))[0]


def _dire_le_renoncement(session: AsyncSession, ouvriers: Ouvriers, ligne: LigneDeTravail) -> None:
    """Retire un travail raté de la console de diagnostic, une fois son abandon enregistré.

    Args:
        session: Session de la base.
        ouvriers: Ceux qui tiennent le carnet.
        ligne: Le travail.
    """
    quoi = (ligne.tenant_id, ligne.id, ligne.genre)

    def dire(_: Session) -> None:
        """Note le renoncement.

        Args:
            _: Session qui vient d'enregistrer.
        """
        ouvriers.noter_le_renoncement(*quoi)

    event.listen(session.sync_session, "after_commit", dire, once=True)


async def lire_un_message(session: AsyncSession, poste: Poste | None, travail: UUID) -> MessageLu:
    """Lit un e-mail dans la file.

    Args:
        session: Session de la base.
        poste: Le poste des e-mails. None s'ils ne se lisent pas ici.
        travail: Le travail qui devait l'envoyer.

    Returns:
        Le message, avec l'adresse entière de son bouton.

    Raises:
        ProblemeError: Il n'existe pas, ou ne se lit pas ici : 404. Le secret de l'application a
            changé depuis : 409.
    """
    ligne = await session.scalar(
        sa.select(LigneDeTravail).where(LigneDeTravail.id == travail, LigneDeTravail.genre == ENVOI)
    )
    if poste is None or ligne is None or not ligne.donnees:
        raise ProblemeError(404, SANS_MESSAGE)
    try:
        message = poste.desceller(Pli.model_validate(ligne.donnees), ligne.tenant_id)
    except SecretIllisibleError as erreur:
        raise ProblemeError(409, ILLISIBLE) from erreur
    bouton = message.bouton
    return MessageLu(
        a=message.a,
        sujet=message.sujet,
        texte=message.texte,
        bouton=bouton.texte if bouton else None,
        page=await poste.adresse(session, bouton.chemin) if bouton else None,
    )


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
    session: AsyncSession,
    connus: Mapping[str, Travail[Any]],
    lignes: Sequence[LigneDeTravail],
    *,
    lisibles: bool = False,
) -> list[TravailSuivi]:
    """Met des travaux dans la forme du contrat, sans leurs données.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire, par nom.
        lignes: Les travaux.
        lisibles: Vrai si les e-mails se lisent dans la page.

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
                a_lire=lisibles and ligne.genre == ENVOI and bool(ligne.donnees),
            )
        )
    return suivis
