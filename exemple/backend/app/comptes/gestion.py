"""Création et dépannage des comptes, par la personne qui administre.

Aucune de ces fonctions ne donne un mot de passe : elles donnent un lien, avec lequel
la personne choisit le sien.
"""

import unicodedata
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app import horloge
from app.comptes import double, liens, limites, sessions
from app.comptes.modeles import Compte, RoleDuCompte, normaliser_email
from app.comptes.trace import tracer
from app.droits.modeles import ADMINISTRATEUR, ROLES, Role, VersionDesDroits
from app.droits.politique import Roles


class GestionRefuseeError(Exception):
    """Un geste sur un compte n'est pas possible. Le message dit pourquoi, et quoi faire.

    Il est écrit pour la commande ; « administration » a les siens pour les pages.
    """


class EmailRefuseError(GestionRefuseeError):
    """L'adresse saisie n'est pas une adresse e-mail."""


class DejaInscritError(GestionRefuseeError):
    """La personne a déjà choisi son mot de passe : l'inviter n'aurait pas de sens."""


class CompteDesactiveError(GestionRefuseeError):
    """Le compte est désactivé : un lien n'y changerait rien."""


async def reserver_les_droits(session: AsyncSession) -> None:
    """Fait passer un par un les gestes sur les comptes et les rôles d'un client.

    À appeler avant de réserver un compte : tous les gestes prennent ainsi les lignes
    dans le même ordre, et aucun ne bloque l'autre.

    Args:
        session: Session de la base, ouverte sur le client. La réservation dure jusqu'à la
            fin de son travail.
    """
    await session.execute(
        insert(VersionDesDroits)
        .values(version=0)
        .on_conflict_do_update(
            index_elements=[VersionDesDroits.tenant_id],
            # Ne change rien, mais réserve la ligne qui existait.
            set_={"version": VersionDesDroits.version},
        )
    )


async def donner_les_roles(session: AsyncSession, compte: Compte, roles: Roles) -> None:
    """Change les rôles d'un compte.

    Args:
        session: Session de la base, ouverte sur le client du compte.
        compte: Le compte, déjà dans la base. « compte.roles » donne ensuite les nouveaux.
        roles: Clés de tous les rôles qu'il doit avoir ; un autre est retiré. Ils existent chez
            le client : l'appelant l'a vérifié.

    Raises:
        ValueError: Il n'y a aucun rôle : la personne ne pourrait plus rien faire.
    """
    if not roles:
        raise ValueError("un compte a toujours au moins un rôle")
    du_compte = RoleDuCompte.compte_id == compte.id
    # Ceux qui restent ne sont pas réécrits : le journal d'audit dirait qu'ils ont changé.
    await session.execute(sa.delete(RoleDuCompte).where(du_compte, RoleDuCompte.cle.not_in(roles)))
    gardes = list(
        await session.scalars(
            sa.select(RoleDuCompte.cle).where(du_compte).order_by(RoleDuCompte.id)
        )
    )
    ajoutes = [cle for cle in dict.fromkeys(roles) if cle not in gardes]
    for cle in ajoutes:
        fourni = cle in ROLES
        session.add(
            RoleDuCompte(
                compte_id=compte.id,
                role=cle if fourni else None,
                role_id=None if fourni else UUID(cle),
            )
        )
    await session.flush()
    set_committed_value(compte, "roles", gardes + ajoutes)


async def inviter(
    session: AsyncSession, email: str, roles: Roles | None = None
) -> tuple[Compte, str]:
    """Crée un compte et son lien, ou refait le lien d'une personne qui ne s'en est pas servie.

    Args:
        session: Session de la base, ouverte sur le client de la personne.
        email: Adresse e-mail de la personne.
        roles: Clés de rôles du client, comme « trouver_le_role » les rend. None :
            administrateur pour un compte neuf, et les rôles déjà donnés sinon.

    Returns:
        Le compte et le jeton du lien.

    Raises:
        EmailRefuseError: L'adresse ne convient pas.
        CompteDesactiveError: Le compte existe et il est désactivé.
        DejaInscritError: La personne a déjà choisi son mot de passe.
    """
    email = normaliser_email(email)
    if not _ressemble_a_un_email(email):
        raise EmailRefuseError(f"« {email} » n'est pas une adresse e-mail.")
    # Sans effet si le compte existe : deux invitations simultanées n'en font qu'un.
    await session.execute(
        insert(Compte)
        .values(email=email, cree_le=horloge.maintenant())
        .on_conflict_do_nothing(index_elements=[Compte.tenant_id, Compte.email])
    )
    compte = await _trouver(session, email)
    if compte.mot_de_passe is not None:
        raise DejaInscritError(
            f"{email} a déjà un compte et un mot de passe. Si la personne ne peut plus se "
            "connecter, dépannez son compte avec « kora-wrapper compte depanner »."
        )
    if roles is not None or not compte.roles:
        await donner_les_roles(session, compte, roles or [ADMINISTRATEUR])
    # Des essais ont pu être comptés contre cette adresse avant que le compte existe.
    await limites.debloquer(session, email)
    await tracer(session, compte, "Lien d'invitation créé")
    return compte, await liens.creer(session, compte.id)


async def depanner(session: AsyncSession, email: str) -> tuple[Compte, str]:
    """Rend l'accès à une personne qui a tout perdu : mot de passe, téléphone et codes.

    La double authentification est retirée, les sessions sont fermées et l'ancien mot de
    passe ne marche plus. Sans cela, qui connaît ce mot de passe entrerait sans code.

    Args:
        session: Session de la base, ouverte sur le client de la personne.
        email: Adresse e-mail de la personne.

    Returns:
        Le compte et le jeton du lien.

    Raises:
        GestionRefuseeError: Le compte n'existe pas, ou il est désactivé.
    """
    email = normaliser_email(email)
    compte = await _trouver(session, email)
    compte.mot_de_passe = None
    await double.retirer(session, compte)
    await sessions.fermer_toutes(session, compte.id)
    await limites.debloquer(session, email)
    await tracer(session, compte, "Accès perdu : tout est retiré, nouveau lien créé")
    return compte, await liens.creer(session, compte.id)


async def personne_n_est_entre(session: AsyncSession) -> bool:
    """Dit si aucun compte du client n'a encore de mot de passe.

    Args:
        session: Session de la base.

    Returns:
        Vrai si personne ne peut se connecter : il faut un premier lien.
    """
    return (
        await session.scalar(sa.select(Compte.id).where(Compte.mot_de_passe.is_not(None)).limit(1))
        is None
    )


async def trouver_le_role(session: AsyncSession, nom: str) -> str:
    """Trouve un rôle d'après ce que l'administrateur a tapé.

    Args:
        session: Session de la base, ouverte sur le client.
        nom: Clé d'un rôle fourni, ou nom d'un rôle du client. Les majuscules ne comptent
            pas.

    Returns:
        La clé du rôle.

    Raises:
        GestionRefuseeError: Aucun rôle ne porte ce nom. Le message liste ceux qui
            existent.
    """
    nom = unicodedata.normalize("NFC", nom).strip()
    if nom.lower() in ROLES:
        return nom.lower()
    role = await session.scalar(
        sa.select(Role.id).where(sa.func.lower(Role.nom) == sa.func.lower(nom))
    )
    if role is None:
        crees = await session.scalars(sa.select(Role.nom).order_by(sa.func.lower(Role.nom)))
        raise GestionRefuseeError(
            f"Rôle « {nom} » inconnu. Rôles possibles : {', '.join([*ROLES, *crees])}."
        )
    return str(role)


async def nommer_les_roles(session: AsyncSession, compte: Compte) -> str:
    """Donne les noms des rôles d'un compte, tels que « trouver_le_role » les accepte.

    Args:
        session: Session de la base.
        compte: Le compte.

    Returns:
        La clé des rôles fournis et le nom de ceux du client, séparés par une virgule.
    """
    crees = [UUID(cle) for cle in compte.roles if cle not in ROLES]
    lus = await session.execute(sa.select(Role.id, Role.nom).where(Role.id.in_(crees)))
    noms = {str(id): nom for id, nom in lus}
    return ", ".join(noms.get(cle, cle) for cle in compte.roles)


def chemin(jeton: str) -> str:
    """Compose la fin de l'adresse d'un lien.

    Args:
        jeton: Jeton du lien.

    Returns:
        Le chemin de la page qui l'emploie. Le jeton suit « # » : il n'est jamais envoyé
        au serveur avec l'adresse.
    """
    return f"/activer/#{jeton}"


async def _trouver(session: AsyncSession, email: str) -> Compte:
    """Cherche un compte, et le réserve jusqu'à la fin du travail.

    Args:
        session: Session de la base.
        email: Adresse rendue par « normaliser_email ».

    Returns:
        Le compte.

    Raises:
        GestionRefuseeError: Le compte n'existe pas.
        CompteDesactiveError: Il est désactivé.
    """
    compte = await session.scalar(
        sa.select(Compte).where(Compte.email == email).with_for_update(),
        # Déjà lu dans cette session, il a pu changer depuis.
        execution_options={"populate_existing": True},
    )
    if compte is None:
        raise GestionRefuseeError(f"Aucun compte n'a l'adresse {email} chez ce client.")
    if not compte.actif:
        raise CompteDesactiveError(f"Le compte {email} est désactivé.")
    return compte


def _ressemble_a_un_email(email: str) -> bool:
    """Écarte une faute de frappe évidente. Seul un envoi prouverait que l'adresse existe.

    Args:
        email: Adresse sans espace autour.

    Returns:
        Vrai pour « awa@exemple.ci » comme pour « awa@serveur ».
    """
    nom, _, domaine = email.rpartition("@")
    return (
        bool(nom and domaine)
        and "@" not in nom
        and len(email) <= 254
        and email.isprintable()
        and " " not in email
    )
