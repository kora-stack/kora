"""Gestion des comptes d'un client, par ceux qui en ont le droit.

Trois règles valent pour chaque geste :

- personne n'agit sur un compte qui a des droits que lui-même n'a pas : refaire le lien
  d'un administrateur suffirait à entrer à sa place ;
- personne ne donne un droit qu'il n'a pas ;
- il reste toujours un administrateur actif, qui a choisi son mot de passe.

« ouvrir » commence chaque geste. Il fait passer un par un ceux d'un même client : deux
administrateurs qui se retirent le rôle au même instant ne le perdent pas tous les deux.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import horloge
from app.base.listes import lire_page
from app.base.portees import PORTEES, TOUTES, Limites
from app.base.recherche import contient, sans_accent
from app.comptes import connexion, courriels, gestion, liens, limites, sessions
from app.comptes.acces import DroitManquantError
from app.comptes.courriels import Raison
from app.comptes.modeles import Compte, RoleDuCompte, SessionOuverte, normaliser_email
from app.comptes.trace import tracer
from app.droits.modeles import ADMINISTRATEUR
from app.droits.politique import Politique, Politiques, Roles
from app.erreurs import ProblemeError


@dataclass(frozen=True, slots=True)
class LienCree:
    """Un lien à envoyer à une personne.

    Attributes:
        compte: Son compte.
        chemin: Fin de l'adresse à ouvrir. Il contient le jeton, et ne se retrouve pas.
        expire_le: Fin de validité.
        envoye: Vrai s'il part aussi par e-mail à cette personne.
    """

    compte: Compte
    chemin: str
    expire_le: datetime
    envoye: bool


class Auteur:
    """Personne qui gère les comptes ou les rôles, le temps d'une demande.

    Attributes:
        session: Session de la base, qui réserve les droits du client.
        compte: Son compte, relu et réservé.
        droits: Droits des rôles du client, relus eux aussi.
    """

    def __init__(self, session: AsyncSession, compte: Compte, droits: Politique) -> None:
        """Réunit ce que « ouvrir » a contrôlé.

        Args:
            session: Session de la base.
            compte: Compte de la personne.
            droits: Droits des rôles du client.
        """
        self.session = session
        self.compte = compte
        self.droits = droits

    def a_tous(self, droits: Limites) -> bool:
        """Dit si la personne a tous les droits d'une liste, pour autant d'éléments au moins.

        Args:
            droits: La portée de chacun, par nom, « toutes » comprise.

        Returns:
            Vrai si aucun ne lui manque, et si aucun ne vaut pour plus d'éléments que le sien.
        """
        miens = self.droits.portees(self.compte.roles)
        return all(
            droit in miens and PORTEES.index(miens[droit]) >= PORTEES.index(portee)
            for droit, portee in droits.items()
        )

    def domine(self, roles: Roles) -> bool:
        """Dit si la personne peut donner des rôles, ou agir sur qui les a.

        Args:
            roles: Clés des rôles.

        Returns:
            Vrai si aucun ne donne un droit qui lui manque. Faux s'il y a un rôle inconnu : on
            ne sait pas ce qu'il donne.
        """
        return set(roles) <= set(self.droits.cles()) and self.a_tous(self.droits.portees(roles))

    def exiger_sur(self, compte: Compte) -> None:
        """Refuse un geste sur un compte plus puissant.

        Args:
            compte: Compte visé.

        Raises:
            ProblemeError: Il a des droits que la personne n'a pas : réponse 403.
        """
        if not self.domine(compte.roles):
            raise ProblemeError(
                403, "Cette personne a des droits que vous n'avez pas : vous ne pouvez pas agir."
            )

    def exiger_l_acces(self, compte: Compte) -> None:
        """Refuse un lien qui ferait entrer à la place d'une personne pour voir ses éléments.

        À droits égaux, entrer chez une autre n'apprenait rien. Avec une portée, si : « seulement
        les siens » ne désigne pas les mêmes éléments pour l'une et pour l'autre.

        Args:
            compte: Compte visé, que « exiger_sur » a accepté.

        Raises:
            ProblemeError: La personne ne voit ou ne change qu'une partie de ce que ce compte
                ouvre : réponse 403.
        """
        miens = self.droits.portees(self.compte.roles)
        if any(miens.get(droit) != TOUTES for droit in self.droits.portees(compte.roles)):
            raise ProblemeError(
                403,
                "Ce lien ferait entrer à la place de cette personne, et vous verriez des éléments "
                "que vos rôles vous cachent. Demandez à un administrateur de le créer.",
            )

    def exiger_les_roles(self, roles: Roles) -> None:
        """Refuse de donner un rôle inconnu, ou trop puissant.

        Args:
            roles: Clés des rôles demandés.

        Raises:
            ChampRefuseError: L'un d'eux n'existe pas, ou plus : réponse 422.
            ProblemeError: L'un d'eux donne un droit que la personne n'a pas : réponse 403.
        """
        if not set(roles) <= set(self.droits.cles()):
            raise connexion.ChampRefuseError("roles", "Un de ces rôles n'existe pas, ou plus.")
        for role in roles:
            if not self.domine([role]):
                raise ProblemeError(
                    403,
                    f"Le rôle « {self.droits.nom(role)} » donne des droits que vous n'avez pas : "
                    "vous ne pouvez pas le donner.",
                )

    def noter(self, fait: str) -> None:
        """Écrit un geste au journal technique, avec son auteur, une fois le geste enregistré.

        Si la base le refuse ou se coupe avant, le journal n'en dit rien.

        Args:
            fait: Ce qui a été fait, et à quel compte ou quel rôle. Jamais un jeton.
        """
        compte, travail = self.compte, self.session.sync_session.get_transaction()

        def ecrire(session: Session) -> None:
            """Écrit le geste, si c'est bien son travail qui vient d'être enregistré.

            Args:
                session: Session qui vient d'enregistrer un travail.
            """
            # Une session dont le travail a été annulé peut en enregistrer un autre ensuite.
            if session.get_transaction() is travail:
                connexion.noter(compte, fait)

        event.listen(self.session.sync_session, "after_commit", ecrire, once=True)


async def ouvrir(
    session: AsyncSession, moi: SessionOuverte, droit: str, politiques: Politiques
) -> Auteur:
    """Commence un geste de gestion : réserve les droits du client, puis relit la personne.

    La route a déjà contrôlé le droit, mais il a pu être retiré depuis, par le geste
    qu'on vient d'attendre.

    Args:
        session: Session de la base. Ce qu'elle a déjà écrit est validé.
        moi: Session de la personne.
        droit: Droit que le geste demande.
        politiques: Droits des clients.

    Returns:
        La personne. Tout reste réservé jusqu'à la fin de la demande.

    Raises:
        SessionFermeeError: Sa session a été fermée entre-temps, ou son compte désactivé.
        DroitManquantError: Ses rôles ne donnent plus ce droit.
    """
    await session.commit()
    await gestion.reserver_les_droits(session)
    droits = await politiques.lire(session, moi.tenant_id)
    compte = await connexion.garder(session, moi)
    if not droits.permet(compte.roles, droit):
        raise DroitManquantError(droits, droit)
    return Auteur(session, compte, droits)


async def cible(auteur: Auteur, compte: UUID) -> Compte:
    """Trouve et réserve le compte sur lequel agir.

    Args:
        auteur: Personne qui agit.
        compte: Identifiant reçu.

    Returns:
        Le compte, actif ou non.

    Raises:
        ProblemeError: Il n'existe pas chez ce client : réponse 404. Ou il a des droits
            que la personne n'a pas : réponse 403.
    """
    trouve = await auteur.session.scalar(
        sa.select(Compte).where(Compte.id == compte).with_for_update(),
        execution_options={"populate_existing": True},
    )
    if trouve is None:
        raise ProblemeError(404, "Ce compte n'existe pas.")
    auteur.exiger_sur(trouve)
    return trouve


async def lister(
    session: AsyncSession, recherche: str, nombre: int, page: int
) -> tuple[int, list[Compte]]:
    """Liste les comptes du client, par nom puis par adresse.

    Args:
        session: Session de la base.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents. Vide : tous les comptes.
        nombre: Nombre de comptes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre de comptes trouvés, et ceux de la page.
    """
    recherche = recherche.strip()
    connexion.exiger_du_texte("recherche", recherche, place="query")
    comptes = (
        sa.select(Compte)
        .where(contient(recherche, sans_accent(Compte.nom, Compte.email)))
        # Une personne invitée n'a pas encore de nom : son adresse la range.
        .order_by(sa.func.lower(sa.func.coalesce(sa.func.nullif(Compte.nom, ""), Compte.email)))
        .order_by(Compte.email)
    )
    return await lire_page(session, comptes, nombre, page)


async def inviter(auteur: Auteur, email: str, roles: list[str]) -> LienCree:
    """Invite une personne, ou refait l'invitation dont elle ne s'est pas servie.

    Args:
        auteur: Personne qui invite.
        email: Adresse e-mail saisie.
        roles: Clés des rôles à donner.

    Returns:
        Le lien à lui envoyer.

    Raises:
        ChampRefuseError: L'adresse ou un rôle ne convient pas : réponse 422.
        ProblemeError: La personne a déjà un compte : réponse 409. Ou elle, ou un des rôles, a
            des droits que l'auteur n'a pas : réponse 403.
    """
    auteur.exiger_les_roles(roles)
    connexion.exiger_du_texte("email", email)
    present = await auteur.session.scalar(
        sa.select(Compte).where(Compte.email == normaliser_email(email))
    )
    if present is not None:
        # Avant tout : son invitation refaite donnerait un lien vers son compte.
        auteur.exiger_sur(present)
    try:
        compte, jeton = await gestion.inviter(auteur.session, email, roles)
    except gestion.EmailRefuseError as refus:
        raise connexion.ChampRefuseError("email", str(refus)) from refus
    except gestion.DejaInscritError as refus:
        raise ProblemeError(
            409,
            "Cette personne a déjà un compte. Si elle ne peut plus se connecter, donnez-lui un "
            "nouveau lien.",
        ) from refus
    except gestion.CompteDesactiveError as refus:
        raise ProblemeError(
            409, "Cette personne a un compte désactivé : réactivez-le plutôt."
        ) from refus
    auteur.noter(f"compte {compte.id} invité, rôles « {auteur.droits.noms(compte.roles)} »")
    return await _lien(auteur, compte, jeton, Raison.INVITATION)


async def changer_les_roles(
    auteur: Auteur, compte: UUID, roles: list[str], montres: list[str] | None = None
) -> Compte:
    """Change les rôles d'une personne. Cela vaut dès sa demande suivante.

    Args:
        auteur: Personne qui agit. Elle peut changer ses propres rôles.
        compte: Compte visé.
        roles: Clés de tous les rôles qu'il doit avoir, au moins un.
        montres: Clés des rôles qu'il avait quand la personne a choisi. None : ne pas comparer.

    Returns:
        Le compte modifié.

    Raises:
        ProblemeError: Quelqu'un d'autre a changé ses rôles entre-temps : réponse 409.
    """
    auteur.exiger_les_roles(roles)
    vise = await cible(auteur, compte)
    avant = vise.roles
    if set(avant) != set(roles):
        if montres is not None and set(montres) != set(avant):
            raise ProblemeError(
                409,
                "Quelqu'un vient de changer les rôles de cette personne. "
                "Vérifiez-les, puis recommencez.",
            )
        if ADMINISTRATEUR in avant and ADMINISTRATEUR not in roles:
            await _garder_un_administrateur(auteur, vise)
        await gestion.donner_les_roles(auteur.session, vise, roles)
        auteur.noter(
            f"compte {vise.id}, rôles « {auteur.droits.noms(avant)} » remplacés par "
            f"« {auteur.droits.noms(vise.roles)} »"
        )
    return vise


async def activer(auteur: Auteur, compte: UUID, *, actif: bool) -> Compte:
    """Désactive un compte, ou le réactive.

    Un compte désactivé est déconnecté partout, tout de suite, et son lien en attente ne
    sert plus. Réactivé, il retrouve son mot de passe, son téléphone, ses clés d'accès
    et ses rôles.

    Args:
        auteur: Personne qui agit.
        compte: Compte visé.
        actif: Faux pour désactiver.

    Returns:
        Le compte modifié.

    Raises:
        ProblemeError: C'est son propre compte, ou celui du dernier administrateur :
            réponse 409.
    """
    vise = await cible(auteur, compte)
    if vise.actif == actif:
        return vise
    if not actif:
        if vise.id == auteur.compte.id:
            raise ProblemeError(409, "Vous ne pouvez pas désactiver votre propre compte.")
        if ADMINISTRATEUR in vise.roles:
            await _garder_un_administrateur(auteur, vise)
        await sessions.fermer_toutes(auteur.session, vise.id)
        await liens.retirer(auteur.session, vise.id)
    vise.actif = actif
    auteur.noter(f"compte {vise.id} {'réactivé' if actif else 'désactivé'}")
    return vise


async def refaire_le_lien(auteur: Auteur, compte: UUID) -> LienCree:
    """Donne un nouveau lien à qui a oublié son mot de passe, ou est bloqué.

    La double authentification reste, et l'ancien mot de passe marche tant que le lien
    n'est pas employé.

    Args:
        auteur: Personne qui agit.
        compte: Compte visé.

    Returns:
        Le lien à lui envoyer.
    """
    vise = await cible(auteur, compte)
    _exiger_actif(vise)
    # Jamais entrée, elle n'a encore rien ajouté.
    if vise.mot_de_passe is not None and vise.id != auteur.compte.id:
        auteur.exiger_l_acces(vise)
    await limites.debloquer(auteur.session, vise.email)
    jeton = await liens.creer(auteur.session, vise.id)
    auteur.noter(f"nouveau lien pour le compte {vise.id}")
    await tracer(auteur.session, vise, "Nouveau lien créé")
    invitee = vise.mot_de_passe is None
    return await _lien(auteur, vise, jeton, Raison.INVITATION if invitee else Raison.NOUVEAU_LIEN)


async def depanner(auteur: Auteur, compte: UUID) -> LienCree:
    """Rend l'accès à qui a perdu son téléphone et ses codes de secours.

    Args:
        auteur: Personne qui agit.
        compte: Compte visé. Il perd son mot de passe, sa double authentification et
            ses clés d'accès.

    Returns:
        Le lien à lui envoyer.

    Raises:
        ProblemeError: C'est son propre compte : réponse 409. Elle est connectée, et
            peut changer de téléphone elle-même.
    """
    vise = await cible(auteur, compte)
    _exiger_actif(vise)
    if vise.id == auteur.compte.id:
        raise ProblemeError(409, "Pour changer de téléphone, passez par la page « Mon compte ».")
    auteur.exiger_l_acces(vise)
    vise, jeton = await gestion.depanner(auteur.session, vise.email)
    auteur.noter(
        f"compte {vise.id} dépanné : double authentification et clés retirées, nouveau lien"
    )
    # Jamais par e-mail : sans double authentification, la messagerie de la personne suffirait à
    # entrer. Qui dépanne lui donne le lien après avoir vérifié que c'est bien elle.
    return await _lien(auteur, vise, jeton, None)


def _exiger_actif(compte: Compte) -> None:
    """Refuse de donner un lien qui ne marcherait pas.

    Args:
        compte: Le compte.

    Raises:
        ProblemeError: Il est désactivé : réponse 409.
    """
    if not compte.actif:
        raise ProblemeError(409, "Ce compte est désactivé : réactivez-le d'abord.")


async def _garder_un_administrateur(auteur: Auteur, compte: Compte) -> None:
    """Refuse que le dernier administrateur perde son rôle ou son accès.

    Args:
        auteur: Personne qui agit, et qui a réservé les droits du client.
        compte: Administrateur sur le point de l'être moins.

    Raises:
        ProblemeError: Aucun autre ne peut se connecter : réponse 409.
    """
    if not compte.actif or compte.mot_de_passe is None:
        return
    autre = await auteur.session.scalar(
        sa.select(Compte.id)
        .where(
            sa.exists().where(
                RoleDuCompte.compte_id == Compte.id, RoleDuCompte.role == ADMINISTRATEUR
            ),
            Compte.actif,
            Compte.mot_de_passe.is_not(None),
            Compte.id != compte.id,
        )
        .limit(1)
    )
    if autre is None:
        raise ProblemeError(
            409,
            "C'est le dernier administrateur qui peut se connecter. Donnez d'abord ce rôle à une "
            "autre personne.",
        )


async def _lien(auteur: Auteur, compte: Compte, jeton: str, raison: Raison | None) -> LienCree:
    """Prépare un lien à montrer, et l'envoie par e-mail si l'application le peut.

    Args:
        auteur: Personne qui l'a créé.
        compte: Compte à qui il sert.
        jeton: Jeton qui vient d'être créé.
        raison: Pourquoi il est créé. None s'il ne doit pas partir par e-mail.

    Returns:
        Le lien.
    """
    chemin, expire_le = gestion.chemin(jeton), horloge.maintenant() + liens.DUREE
    envoye = raison is not None and await courriels.envoyer_un_lien(
        auteur.session, compte, chemin, expire_le, raison, auteur=auteur.compte
    )
    return LienCree(compte, chemin, expire_le, envoye)
