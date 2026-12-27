"""Ce qui attend la décision d'une personne, tous modules ensemble."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.verrous import A_VALIDER
from app.circuits import remplacants
from app.circuits.circuit import Circuit, Circuits
from app.circuits.demandes import connaitre, examiner_ensemble, lire_les_accords, regarder
from app.circuits.modeles import Demande
from app.circuits.regles import SEULE, Suppleance, lire_les_etapes
from app.comptes.modeles import Compte, RoleDuCompte
from app.droits.politique import Politique

MAXIMUM = 1000
"""Demandes rendues, les plus anciennes, et lues à la fois. Au-delà, un total plus juste n'aiderait
personne."""


@dataclass(frozen=True, slots=True)
class EnAttente:
    """Une demande sur laquelle la personne peut décider maintenant.

    Attributes:
        demande: La demande.
        remplace: Personne absente à la place de qui elle déciderait. None si l'étape la désigne
            elle-même.
    """

    demande: Demande
    remplace: UUID | None


async def lister(
    session: AsyncSession, circuits: Circuits, droits: Politique, moi: Compte
) -> list[EnAttente]:
    """Liste les demandes sur lesquelles la personne peut décider maintenant.

    PostgreSQL trouve celles dont l'étape la nomme, elle ou l'un de ses rôles, ou nomme ainsi une
    personne qu'elle remplace, et dont elle voit l'élément. Les règles de l'équipe et de sa propre
    saisie s'appliquent ensuite, par le même code qu'au moment de décider : la liste ne promet
    jamais ce que « decider » refuserait.

    Args:
        session: Session de la base, avec les limites de la personne.
        circuits: Les circuits de l'application.
        droits: Droits des rôles du client.
        moi: Son compte.

    Returns:
        Les demandes, la plus ancienne d'abord, « MAXIMUM » au plus.
    """
    lisibles = [circuit for circuit in circuits.values() if droits.permet(moi.roles, circuit.lire)]
    if not lisibles:
        return []
    couples = await remplacants.en_cours(session, remplacant=moi.id)
    absents = [couple.absent for couple in couples]
    roles = [*moi.roles]
    if absents:
        roles += await session.scalars(
            sa.select(RoleDuCompte.cle).where(RoleDuCompte.compte_id.in_(absents))
        )
    comptes = [str(compte) for compte in (moi.id, *absents)]
    etape = Demande.etapes.op("->", return_type=JSONB())(Demande.etape - 1)
    voulues = (
        sa.select(Demande)
        .where(
            Demande.etat == A_VALIDER,
            sa.or_(
                etape["roles"].has_any(array(roles, type_=sa.Text)),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                etape["comptes"].has_any(array(comptes, type_=sa.Text)),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            ),
            sa.or_(*(_visible(circuit) for circuit in lisibles)),
        )
        .order_by(Demande.envoyee_le, Demande.id)
        .limit(MAXIMUM)
    )
    gardees: list[EnAttente] = []
    lues = (await session.scalars(voulues)).all()
    while lues:
        restent: list[EnAttente] = []
        for table, demandes in groupby(sorted(lues, key=_table), key=_table):
            restent += await _garder(session, circuits[table], droits, moi, couples, demandes)
        gardees += sorted(restent, key=lambda attente: _rang(attente.demande))
        # Un lot plein de demandes d'autres équipes ne doit pas cacher la sienne, plus récente.
        if len(gardees) >= MAXIMUM or len(lues) < MAXIMUM:
            break
        suite = sa.tuple_(Demande.envoyee_le, Demande.id) > sa.tuple_(*_rang(lues[-1]))
        lues = (await session.scalars(voulues.where(suite))).all()
    return gardees[:MAXIMUM]


def _rang(demande: Demande) -> tuple[datetime, UUID]:
    """Donne la place d'une demande dans la liste.

    Args:
        demande: La demande.

    Returns:
        Sa date d'envoi, puis son identifiant pour deux envois au même instant.
    """
    return demande.envoyee_le, demande.id


def _table(demande: Demande) -> str:
    """Donne le module d'une demande, pour les ranger.

    Args:
        demande: La demande.

    Returns:
        Sa table.
    """
    return demande.module


def _visible(circuit: Circuit) -> sa.ColumnElement[bool]:
    """Écrit la condition qui ne garde que les demandes d'un module dont on voit l'élément.

    Args:
        circuit: Le circuit du module.

    Returns:
        La condition. PostgreSQL y applique la portée du droit de lire, comme dans une liste.
    """
    modele = circuit.modele
    return sa.and_(
        Demande.module == circuit.table,
        sa.exists().where(modele.id == Demande.element_id),
    )


async def _garder(
    session: AsyncSession,
    circuit: Circuit,
    droits: Politique,
    moi: Compte,
    couples: Collection[Suppleance],
    demandes: Iterable[Demande],
) -> list[EnAttente]:
    """Ne garde que les demandes sur lesquelles la personne peut décider.

    Args:
        session: Session de la base.
        circuit: Le circuit du module.
        droits: Droits des rôles du client.
        moi: Son compte.
        couples: Remplacements en cours où elle remplace.
        demandes: Demandes de ce module dont l'étape la désigne, elle ou l'une des personnes
            qu'elle remplace.

    Returns:
        Celles qui restent.
    """
    lues = [*demandes]
    saisies = {qui for demande in lues for qui in (demande.ajoute_par, demande.envoyee_par)}
    absents = {couple.absent for couple in couples}
    connues = await connaitre(session, circuit, droits, {moi.id, *absents, *saisies})
    presentes = [connues[compte] for compte in (moi.id, *absents)]
    accords = await lire_les_accords(session, lues)
    gardees: list[EnAttente] = []
    # « Si personne d'autre ne le peut » demande de connaître tous les autres.
    a_part: list[Demande] = []
    for demande in lues:
        etape = lire_les_etapes(demande.etapes)[demande.etape - 1]
        if etape.sa_saisie == SEULE and moi.id in demande.auteurs:
            a_part.append(demande)
            continue
        examen = regarder(
            circuit, demande, etape, presentes, connues, couples, accords.get(demande.id, ())
        )
        if not examen.refus(moi.id):
            gardees.append(EnAttente(demande, examen.remplaces.get(moi.id)))
    if a_part:
        examens = await examiner_ensemble(session, circuit, droits, a_part)
        gardees += [
            EnAttente(demande, examen.remplaces.get(moi.id))
            for demande, examen in zip(a_part, examens, strict=True)
            if not examen.refus(moi.id)
        ]
    return gardees
