"""Routes de la page « Application », où un client met sa propre icône.

Leur forme vient de contrats/installable.yaml. Le fichier reçu n'est jamais gardé ni servi : voir
« icone.refaire ».
"""

import asyncio
from typing import cast

import sqlalchemy as sa
from fastapi import APIRouter, Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from app import horloge
from app.base.client import SessionDuClient
from app.comptes.acces import Moi, droit
from app.comptes.trace import tracer
from app.contrats.installable import FormeDIcone, MonIdentite
from app.erreurs import ProblemeError
from app.fichiers.envoi import SILENCE, compter, passer_a_l_antivirus
from app.installable import icone
from app.installable.droits import REGLER
from app.installable.identite import adresse_de_l_icone, du_client, empreinte
from app.installable.modeles import Identite
from app.reglages import Reglages
from app.securite import LIMITE, Limite

DUREE = 300
"""Secondes pour recevoir l'image entière : assez pour 2 Mo sur un réseau de téléphone très lent."""

routeur = APIRouter(prefix="/api/installable/icone", dependencies=[droit(REGLER)])


@routeur.get("", operation_id="lireMonIdentite")
async def lire_mon_identite(requete: Request, session: SessionDuClient) -> MonIdentite:
    """Dit quel nom et quelle icône les appareils de ce client reçoivent.

    Args:
        requete: La demande reçue.
        session: Session de la base.

    Returns:
        Son nom et son icône, ou celle du projet.
    """
    return await _decrire(requete, session)


@routeur.post("", operation_id="changerMonIcone")
async def changer_mon_icone(requete: Request, session: SessionDuClient, moi: Moi) -> MonIdentite:
    """Reçoit une icône, la contrôle, et la met à la place de la précédente.

    Args:
        requete: La demande, dont le corps est l'image.
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        Ce que reçoivent maintenant les appareils de ce client.

    Raises:
        ProblemeError: L'image est trop lourde (413), ne peut pas servir d'icône ou contient un
            virus (415), l'envoi s'est arrêté (408), ou la personne en a trop en cours (429).
    """
    # Rend la connexion avant l'attente : sur un réseau lent, l'envoi peut durer.
    await session.commit()
    with compter(moi.compte.id):
        recue = await _recevoir(requete)
        await passer_a_l_antivirus(requete, moi, recue, "l'icône de l'application")
        try:
            faite = await icone.refaire_a_part(recue)
        except icone.IconeRefuseeError as refus:
            raise ProblemeError(415, str(refus)) from None
    neuve = {
        "icone": faite,
        "empreinte": empreinte(faite),
        "change_le": horloge.maintenant(),
    }
    # En une fois : deux administrateurs qui envoient ensemble ne se gênent pas.
    await session.execute(
        insert(Identite)
        .values(neuve)
        .on_conflict_do_update(index_elements=[Identite.tenant_id], set_=neuve)
    )
    await tracer(session, moi.compte, "Icône de l'application changée")
    return await _decrire(requete, session)


@routeur.delete("", operation_id="retirerMonIcone")
async def retirer_mon_icone(requete: Request, session: SessionDuClient, moi: Moi) -> MonIdentite:
    """Rend à ce client l'icône du projet.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        Ce que reçoivent maintenant ses appareils.
    """
    retiree = await session.scalar(sa.delete(Identite).returning(Identite.id))
    if retiree is not None:
        await tracer(session, moi.compte, "Icône de l'application retirée")
    return await _decrire(requete, session)


async def _recevoir(requete: Request) -> bytes:
    """Reçoit l'image, sans dépasser sa limite.

    Args:
        requete: La demande.

    Returns:
        Le fichier, tel qu'il est envoyé.

    Raises:
        ProblemeError: Il est trop lourd (413), ou l'envoi s'est arrêté ou traîne (408).
    """
    # Un peu plus que permis : c'est ici que le refus se dit.
    cast("Limite", requete.scope[LIMITE]).octets = icone.TAILLE_MAX + 1_048_576
    recue = bytearray()
    flux = requete.stream()
    try:
        async with asyncio.timeout(DUREE):
            while True:
                async with asyncio.timeout(SILENCE):
                    morceau = await anext(flux, None)
                if morceau is None:
                    return bytes(recue)
                recue += morceau
                if len(recue) > icone.TAILLE_MAX:
                    raise ProblemeError(413, icone.TROP_LOURDE)
    except TimeoutError, ClientDisconnect:
        raise ProblemeError(408, "L'envoi s'est arrêté en route. Recommencez.") from None


async def _decrire(requete: Request, session: AsyncSession) -> MonIdentite:
    """Décrit l'icône du client pour la page.

    Args:
        requete: La demande reçue.
        session: Session de la base.

    Returns:
        Le nom, l'adresse de l'icône, et quand elle a changé.
    """
    apparence = await du_client(session, cast("Reglages", requete.app.state.reglages))
    return MonIdentite(
        nom=apparence.nom,
        image=adresse_de_l_icone(FormeDIcone.grande, apparence),
        change_le=await session.scalar(sa.select(Identite.change_le)),
    )
