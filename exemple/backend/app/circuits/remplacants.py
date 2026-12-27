"""Remplaçants : pendant une absence, une autre personne décide aux étapes de l'absente.

Mariam part du 3 au 10 janvier et choisit Awa. Awa décide alors aux étapes de Mariam, sans recevoir
aucun de ses droits : elle doit déjà pouvoir voir les dépenses.

Un remplaçant ne se fait pas remplacer à son tour. Il ne décide pas de ce que Mariam, ou lui-même,
a saisi : il suffirait sinon de choisir un complice (« regles.suppleants »). Et un remplacement ne
donne jamais deux accords à la même personne sur une demande (« demandes.regarder »).
"""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import horloge
from app.base.verrous import A_VALIDER
from app.circuits.circuit import Circuits
from app.circuits.modeles import Demande, Remplacement, VersionDuCircuit
from app.circuits.regles import Suppleance, lire
from app.comptes.modeles import Compte
from app.erreurs import ProblemeError
from app.saisie import Controle

DUREE_MAX = timedelta(days=366)
"""Durée d'un remplacement, au plus, et temps qui le sépare de son début. Oublié, il donnerait sinon
une signature pour toujours."""

PAR_PERSONNE = 20
"""Remplacements en cours ou à venir d'une même personne, au plus."""


async def en_cours(
    session: AsyncSession,
    *,
    absents: Collection[UUID] | None = None,
    remplacant: UUID | None = None,
) -> list[Suppleance]:
    """Lit qui remplace qui maintenant.

    Args:
        session: Session de la base.
        absents: Personnes dont chercher les remplaçants. None pour toutes.
        remplacant: Personne dont chercher qui elle remplace. None pour toutes.

    Returns:
        Les remplacements, le plus ancien d'abord. Jamais une personne dont le compte est
        désactivé, ni une personne invitée qui n'est jamais venue.
    """
    if absents is not None and not absents:
        return []
    absent, autre = aliased(Compte), aliased(Compte)
    maintenant = horloge.maintenant()
    voulus = (
        sa.select(Remplacement.absent_id, Remplacement.remplacant_id, Remplacement.ajoute_par)
        .join(absent, absent.id == Remplacement.absent_id)
        .join(autre, autre.id == Remplacement.remplacant_id)
        .where(
            Remplacement.du <= maintenant,
            Remplacement.jusqu_a > maintenant,
            absent.actif,
            absent.mot_de_passe.is_not(None),
            autre.actif,
            autre.mot_de_passe.is_not(None),
        )
        .order_by(Remplacement.du, Remplacement.id)
    )
    if absents is not None:
        voulus = voulus.where(Remplacement.absent_id.in_(absents))
    if remplacant is not None:
        voulus = voulus.where(Remplacement.remplacant_id == remplacant)
    return [Suppleance(*lu) for lu in await session.execute(voulus)]


async def lister(session: AsyncSession, *, pour: UUID | None) -> Sequence[Remplacement]:
    """Liste les remplacements en cours et à venir.

    Args:
        session: Session de la base.
        pour: Personne remplacée, ou qui remplace. None pour ceux de tout le client.

    Returns:
        Les remplacements, le premier à commencer d'abord.
    """
    voulus = (
        sa.select(Remplacement)
        .where(Remplacement.jusqu_a > horloge.maintenant())
        .order_by(Remplacement.du, Remplacement.id)
    )
    if pour is not None:
        voulus = voulus.where(
            sa.or_(Remplacement.absent_id == pour, Remplacement.remplacant_id == pour)
        )
    return (await session.scalars(voulus)).all()


async def choisir(
    session: AsyncSession, absent: UUID, remplacant: UUID, du: datetime, jusqu_a: datetime
) -> Remplacement:
    """Fait remplacer une personne. La route a déjà vérifié qui le demande.

    Args:
        session: Session de la base.
        absent: Personne absente.
        remplacant: Personne qui décide à sa place.
        du: Premier moment.
        jusqu_a: Moment où cela s'arrête, exclu.

    Returns:
        Le remplacement.

    Raises:
        SaisieRefuseeError: L'une des personnes n'entre pas dans l'application, c'est la même, elle
            remplace déjà l'autre à ces dates, ou les dates ne conviennent pas.
        ProblemeError: La personne absente a déjà trop de remplacements (409).
    """
    controle = Controle()
    du, jusqu_a = _en_utc(controle, "du", du), _en_utc(controle, "jusqu_a", jusqu_a)
    controle.finir()
    # Réservé : deux demandes au même instant dépasseraient le nombre permis.
    present = await session.scalar(
        sa.select(Compte.id)
        .where(Compte.id == absent, Compte.actif)
        .with_for_update(key_share=True)
    )
    if present is None:
        controle.refuser("absent", "Cette personne n'existe pas, ou son compte est désactivé.")
    if remplacant == absent:
        controle.refuser("remplacant", "Choisissez une autre personne.")
    elif not await session.scalar(
        sa.select(Compte.id).where(
            Compte.id == remplacant, Compte.actif, Compte.mot_de_passe.is_not(None)
        )
    ):
        controle.refuser("remplacant", "Cette personne ne peut pas entrer dans l'application.")
    if jusqu_a <= du:
        controle.refuser("jusqu_a", "La fin vient après le début.")
    elif jusqu_a <= horloge.maintenant():
        controle.refuser("jusqu_a", "Cette date est déjà passée.")
    elif jusqu_a - du > DUREE_MAX:
        controle.refuser("jusqu_a", "Un an au plus.")
    if du - horloge.maintenant() > DUREE_MAX:
        controle.refuser("du", "Dans un an au plus.")
    controle.finir()
    places = [r for r in await lister(session, pour=absent) if r.absent_id == absent]
    if len(places) >= PAR_PERSONNE:
        # Une phrase, et non un champ refusé : dans « Mon compte », la page ne montre pas l'absent.
        raise ProblemeError(
            409, f"{PAR_PERSONNE} remplacements au plus par personne. Arrêtez-en un d'abord."
        )
    # Le second survivrait à « Arrêter », et le remplaçant déciderait encore.
    if any(r.remplacant_id == remplacant and r.du < jusqu_a and du < r.jusqu_a for r in places):
        controle.refuser("remplacant", "Cette personne remplace déjà à ces dates.")
    controle.finir()
    remplacement = Remplacement(absent_id=absent, remplacant_id=remplacant, du=du, jusqu_a=jusqu_a)
    session.add(remplacement)
    await session.flush()
    await session.refresh(remplacement)
    return remplacement


def _en_utc(controle: Controle, champ: str, moment: datetime) -> datetime:
    """Met un moment à l'heure universelle.

    Args:
        controle: Reçoit le refus d'un moment qui sort du calendrier, comme le dernier soir de l'an
            9999 à New York.
        champ: Son nom dans la saisie.
        moment: Le moment reçu.

    Returns:
        Le même moment.
    """
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        controle.refuser(champ, "Cette date n'existe pas.")
        return moment


async def decide(session: AsyncSession, circuits: Circuits, compte: Compte) -> bool:
    """Dit si une personne a des décisions à prendre : se faire remplacer lui sert donc.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        compte: La personne.

    Returns:
        Vrai si un circuit la désigne, elle ou l'un de ses rôles. Vrai aussi si une demande en cours
        le fait encore, alors que le circuit a changé depuis.
    """
    if (await etapes_de(session, circuits, [compte.id])).get(compte.id):
        return True
    cites = [{"comptes": [str(compte.id)]}, *({"roles": [role]} for role in compte.roles)]
    return bool(
        await session.scalar(
            sa.select(
                sa.exists().where(
                    Demande.module.in_([*circuits]),
                    Demande.etat == A_VALIDER,
                    sa.or_(*(Demande.etapes.contains([cite]) for cite in cites)),
                )
            )
        )
    )


async def etapes_de(
    session: AsyncSession, circuits: Circuits, comptes: Collection[UUID]
) -> dict[UUID, list[str]]:
    """Cherche les circuits où des personnes décident, elles ou l'un de leurs rôles.

    Args:
        session: Session de la base.
        circuits: Les circuits de l'application.
        comptes: Les personnes.

    Returns:
        Pour chacune, la table de ces modules, dans leur ordre. Une demande en cours garde les
        étapes d'avant, et n'est pas regardée.
    """
    lues = await session.execute(
        sa.select(VersionDuCircuit.module, VersionDuCircuit.regles)
        .ext(distinct_on(VersionDuCircuit.module))
        .where(VersionDuCircuit.module.in_([*circuits]))
        .order_by(VersionDuCircuit.module, VersionDuCircuit.numero.desc())
    )
    cites: dict[str, set[str]] = {}
    for module, regles in lues:
        etapes = [etape for tranche in lire(regles) for etape in tranche.etapes]
        cites[module] = {role for etape in etapes for role in etape.roles} | {
            str(compte) for etape in etapes for compte in etape.comptes
        }
    voulus = (await session.scalars(sa.select(Compte).where(Compte.id.in_(comptes)))).all()
    return {
        compte.id: [
            table for table in circuits if cites.get(table, set()) & {str(compte.id), *compte.roles}
        ]
        for compte in voulus
    }
