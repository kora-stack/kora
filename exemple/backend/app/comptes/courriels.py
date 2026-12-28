"""E-mails de Kora sur un compte : l'invitation, un nouveau lien, un mot de passe oublié.

Chacun ne porte qu'un lien, qui sert une fois et pas plus de 24 heures. Le message part par la file
des travaux de fond, où il est chiffré.
"""

from datetime import datetime
from enum import Enum

from sqlalchemy.ext.asyncio import AsyncSession

from app import projet
from app.comptes import liens
from app.comptes.modeles import Compte
from app.courriel import poste

BOUTON = "Choisir mon mot de passe"
HEURES = int(liens.DUREE.total_seconds()) // 3600


class Raison(Enum):
    """Pourquoi une personne reçoit un lien. La valeur est la première phrase du message.

    « {auteur} » y devient le nom de qui a créé le lien.
    """

    INVITATION = f"{{auteur}} vous a ouvert un accès à {projet.NOM}."
    NOUVEAU_LIEN = "{auteur} vous a préparé un lien pour choisir un nouveau mot de passe."
    OUBLI = "Vous avez demandé à choisir un nouveau mot de passe."


async def envoyer_un_lien(
    session: AsyncSession,
    compte: Compte,
    chemin: str,
    expire_le: datetime,
    raison: Raison,
    *,
    auteur: Compte | None = None,
) -> bool:
    """Envoie à une personne le lien qui lui fait choisir son mot de passe.

    Args:
        session: Session de la base, celle qui a créé le lien.
        compte: Le compte de cette personne.
        chemin: Fin de l'adresse du lien, rendue par « gestion.chemin ».
        expire_le: Fin de validité du lien. Le message ne part plus ensuite.
        raison: Pourquoi elle le reçoit.
        auteur: Qui l'a créé. None si elle l'a demandé elle-même.

    Returns:
        Faux si l'application n'a pas de boîte d'envoi, ou ne connaît pas son adresse : le lien est
        alors à envoyer autrement.
    """
    if not poste.est_ouvert(session, bouton=True):
        return False
    invitee = raison is Raison.INVITATION
    qui = (auteur.nom or auteur.email) if auteur else ""
    pourquoi = raison.value.replace("{auteur}", qui)
    if raison is Raison.OUBLI:
        pourquoi += (
            "\n\nCe n'était pas vous ? Ne faites rien : votre mot de passe actuel sert toujours."
        )
    await poste.envoyer(
        session,
        a=compte.email,
        sujet=f"Votre accès à {projet.NOM}" if invitee else f"Votre mot de passe, {projet.NOM}",
        texte=(
            f"Bonjour{f' {compte.nom}' if compte.nom else ''},\n\n{pourquoi}\n\nCe bouton sert une"
            f" fois, pendant {HEURES} heures. Ne transmettez ce message à personne : il ouvre votre"
            " compte."
        ),
        bouton=(BOUTON, chemin),
        jusqu_a=expire_le,
    )
    return True


async def dire_que_le_compte_attend(session: AsyncSession, compte: Compte) -> None:
    """Répond à « Mot de passe oublié ? » d'une personne invitée, qui n'a jamais eu de mot de passe.

    Un lien lui est refusé : après un dépannage, son compte n'a plus de double authentification, et
    sa messagerie suffirait à y entrer, des mois plus tard.

    Args:
        session: Session de la base.
        compte: Le compte de cette personne.
    """
    await poste.envoyer(
        session,
        a=compte.email,
        sujet=f"Votre accès à {projet.NOM}",
        texte=(
            "Bonjour,\n\nVous avez demandé un nouveau mot de passe, mais vous n'en avez encore"
            " jamais choisi : le lien de votre invitation a peut-être plus de"
            f" {HEURES} heures.\n\nDemandez-en un autre à la personne qui vous a invité."
        ),
    )
