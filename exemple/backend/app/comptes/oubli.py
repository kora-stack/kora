"""« Mot de passe oublié ? » : la personne demande un lien, et le reçoit par e-mail.

Rien ne doit dire à un inconnu qui a un compte ici. La route cherche le compte, met toujours un
travail dans la file, et répond la même chose dans le même temps. Le lien se crée ensuite, à l'abri
des regards, et n'est montré nulle part : seule la messagerie de la personne le reçoit.

L'ancien mot de passe sert jusqu'à ce que le lien soit employé, et la double authentification reste.
"""

import logging
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.comptes import connexion, courriels, gestion, liens, limites
from app.comptes.courriels import Raison
from app.comptes.modeles import Compte, normaliser_email
from app.comptes.sessions import Visiteur
from app.comptes.trace import tracer
from app.courriel import poste
from app.erreurs import ProblemeError
from app.forme import Forme
from app.travaux.travail import Travail

SANS_COURRIEL = "Le lien ne peut pas partir par e-mail ici. Demandez-le à votre administrateur."

journal = logging.getLogger("app")


class Oubli(Forme):
    """Une demande de lien.

    Attributes:
        compte: Compte trouvé, ou None. L'adresse saisie n'est pas gardée : c'est parfois un mot de
            passe tapé dans la mauvaise case.
    """

    compte: UUID | None


async def demander(session: AsyncSession, email: str, visiteur: Visiteur) -> None:
    """Prend une demande de lien, que l'adresse ait un compte ou non.

    Args:
        session: Session de la base.
        email: Adresse e-mail saisie.
        visiteur: D'où vient la demande.

    Raises:
        ProblemeError: L'application n'a pas de boîte d'envoi, ou pas de domaine : réponse 409.
        ChampRefuseError: L'adresse contient un caractère interdit.
        TropDEssaisError: Trop de demandes depuis une heure, ou depuis un jour.
    """
    if not poste.est_ouvert(session, bouton=True):
        raise ProblemeError(409, SANS_COURRIEL)
    connexion.exiger_du_texte("email", email)
    try:
        await limites.compter_un_oubli(session, email, visiteur.adresse)
    except limites.TropDEssaisError:
        # Une liste d'adresses qu'on essaie se voit ainsi dans le journal.
        journal.warning(
            "✗ Mot de passe oublié : demande refusée, depuis %s, trop de demandes", visiteur.adresse
        )
        raise
    compte = await session.scalar(
        sa.select(Compte.id).where(Compte.email == normaliser_email(email), Compte.actif)
    )
    await OUBLI.lancer(session, Oubli(compte=compte))
    journal.info(
        "Mot de passe oublié : compte %s, depuis %s", compte or "inconnu", visiteur.adresse
    )


async def _repondre(session: AsyncSession, donnees: Oubli) -> None:
    """Crée le lien et l'envoie. C'est le travail de fond.

    Args:
        session: Session de la base, chez le client.
        donnees: La demande.
    """
    if donnees.compte is None:
        return
    compte = await session.scalar(
        sa.select(Compte).where(Compte.id == donnees.compte, Compte.actif).with_for_update()
    )
    if compte is None:
        return
    if compte.mot_de_passe is None:
        await courriels.dire_que_le_compte_attend(session, compte)
        return
    jeton = await liens.creer(session, compte.id, garder=True)
    await tracer(session, compte, "Lien demandé par « Mot de passe oublié ? »")
    await courriels.envoyer_un_lien(
        session,
        compte,
        gestion.chemin(jeton),
        horloge.maintenant() + liens.DUREE,
        Raison.OUBLI,
    )


OUBLI = Travail("comptes.oubli", "Répondre à « Mot de passe oublié ? »", Oubli, _repondre)
"""Le travail de fond, donné aux ouvriers par « creer_api »."""
