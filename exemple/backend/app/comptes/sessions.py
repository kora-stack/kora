"""Sessions : les navigateurs où une personne est connectée.

Le navigateur garde un jeton, la base son empreinte. Une session finit après
8 heures sans activité, 7 jours au plus, ou dès que son compte est désactivé.
"""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, with_expression
from sqlalchemy.orm.attributes import set_committed_value

from app import horloge
from app.comptes import jetons
from app.comptes.modeles import Compte, SessionOuverte
from app.droits.politique import version_en_cours
from app.secours.copie import SessionCopiee

INACTIVITE = timedelta(hours=8)
DUREE_MAXIMALE = timedelta(days=7)
ATTENTE_DU_CODE = timedelta(minutes=10)
"""Temps laissé pour donner le code du téléphone après le mot de passe."""

PREUVE = timedelta(minutes=15)
"""Temps pendant lequel un geste sensible ne redemande pas le mot de passe."""

_PRECISION = timedelta(minutes=1)
"""Écart entre deux écritures de la dernière activité. Chaque page fait plusieurs
demandes : les écrire toutes chargerait la base pour rien."""


@dataclass(frozen=True, slots=True)
class Visiteur:
    """D'où vient une demande.

    Attributes:
        adresse: Adresse du visiteur sur le réseau.
        navigateur: Ce que son navigateur annonce, qu'il peut inventer.
    """

    adresse: str
    navigateur: str


async def ouvrir(
    session: AsyncSession, compte: Compte, visiteur: Visiteur, *, complete: bool
) -> str:
    """Connecte une personne dont le mot de passe, la clé d'accès ou le lien vient d'être vérifié.

    Args:
        session: Session de la base.
        compte: Son compte.
        visiteur: D'où elle vient.
        complete: Faux si elle doit encore donner le code du téléphone. La session
            n'ouvre alors rien, et finit au bout de ATTENTE_DU_CODE.

    Returns:
        Le jeton à confier au navigateur.
    """
    maintenant = horloge.maintenant()
    # Le bon moment pour faire le ménage : la personne est là.
    await session.execute(
        sa.delete(SessionOuverte).where(SessionOuverte.compte_id == compte.id, sa.not_(_en_cours()))
    )
    jeton, empreinte = jetons.nouveau()
    session.add(
        SessionOuverte(
            compte_id=compte.id,
            jeton=empreinte,
            complete=complete,
            cree_le=maintenant,
            vue_le=maintenant,
            preuve_le=maintenant,
            adresse=visiteur.adresse,
            navigateur=visiteur.navigateur[:300],
        )
    )
    await session.flush()
    return jeton


async def retrouver(
    session: AsyncSession, jeton: str, *, active: bool = True
) -> SessionOuverte | None:
    """Trouve la session d'un navigateur, et note son activité.

    Args:
        session: Session de la base.
        jeton: Jeton reçu du navigateur.
        active: Faux si la page fait cette demande seule. La session ne dure alors pas plus
            longtemps : personne n'est peut-être devant l'écran.

    Returns:
        La session avec son compte, ou None si le jeton est inconnu chez ce client, si
        la session est finie ou si le compte est désactivé. Regarder « complete »
        avant d'ouvrir quoi que ce soit.
    """
    trouvee = await session.scalar(
        sa.select(SessionOuverte)
        .join(SessionOuverte.compte)
        .options(
            contains_eager(SessionOuverte.compte),
            with_expression(SessionOuverte.version_des_droits, version_en_cours()),
        )
        .where(SessionOuverte.jeton == jetons.empreinte(jeton), Compte.actif, _en_cours())
    )
    if active and trouvee is not None and trouvee.vue_le <= horloge.maintenant() - _PRECISION:
        await _noter_l_activite(session, trouvee)
    return trouvee


async def _noter_l_activite(session: AsyncSession, ouverte: SessionOuverte) -> None:
    """Écrit l'heure de la dernière demande.

    La ligne reste réservée jusqu'à la fin de la demande, qui peut durer. Une page en
    lance plusieurs à la fois : si une autre s'en occupe déjà, celle-ci n'attend pas.

    Args:
        session: Session de la base.
        ouverte: Session à mettre à jour.
    """
    maintenant = horloge.maintenant()
    libre = (
        sa.select(SessionOuverte.id)
        .where(SessionOuverte.id == ouverte.id)
        .with_for_update(skip_locked=True)
    )
    await session.execute(
        sa.update(SessionOuverte)
        .where(SessionOuverte.id.in_(libre))
        .values(vue_le=maintenant)
        .execution_options(synchronize_session=False)
    )
    set_committed_value(ouverte, "vue_le", maintenant)


async def completer(session: AsyncSession, ouverte: SessionOuverte) -> str:
    """Ouvre vraiment une session, une fois le code du téléphone accepté.

    Args:
        session: Session de la base.
        ouverte: Session en attente du code.

    Returns:
        Un nouveau jeton. Celui d'avant n'ouvre plus rien : le voler pendant
        l'attente ne sert à rien.
    """
    jeton, ouverte.jeton = jetons.nouveau()
    ouverte.complete = True
    ouverte.cree_le = ouverte.vue_le = ouverte.preuve_le = horloge.maintenant()
    await session.flush()
    return jeton


async def lister(session: AsyncSession, compte: UUID) -> list[SessionOuverte]:
    """Liste les navigateurs où une personne est connectée.

    Args:
        session: Session de la base.
        compte: Identifiant de son compte.

    Returns:
        Les sessions complètes et en cours, la plus récente d'abord.
    """
    return list(
        await session.scalars(
            sa.select(SessionOuverte)
            .where(SessionOuverte.compte_id == compte, SessionOuverte.complete, _en_cours())
            .order_by(SessionOuverte.vue_le.desc(), SessionOuverte.id.desc())
        )
    )


async def copier(session: AsyncSession) -> tuple[SessionCopiee, ...]:
    """Donne toutes les personnes connectées du client, pour la copie de secours.

    Args:
        session: Session de la base.

    Returns:
        Les sessions que « retrouver » accepterait, une fois le code du téléphone donné.
        Dans un ordre fixe : deux lectures se comparent.
    """
    trouvees = await session.scalars(
        sa.select(SessionOuverte)
        .join(SessionOuverte.compte)
        .options(contains_eager(SessionOuverte.compte))
        .where(SessionOuverte.complete, Compte.actif, _en_cours())
        .order_by(SessionOuverte.id)
    )
    return tuple(
        SessionCopiee(
            id=ouverte.id,
            empreinte=ouverte.jeton.hex(),
            compte=ouverte.compte_id,
            email=ouverte.compte.email,
            nom=ouverte.compte.nom,
            roles=tuple(ouverte.compte.roles),
            double_active=ouverte.compte.double_active,
            cree_le=ouverte.cree_le,
            vue_le=ouverte.vue_le,
            preuve_le=ouverte.preuve_le,
        )
        for ouverte in trouvees
    )


def de_la_copie(client: UUID, version: int, copiee: SessionCopiee) -> SessionOuverte:
    """Rend une session telle que « retrouver » la donnerait, d'après une copie de secours.

    Args:
        client: Client de la session.
        version: Numéro des droits de la copie.
        copiee: La session copiée.

    Returns:
        La session et son compte, à lire seulement : ils ne viennent pas de la base. Ce que
        la copie ne porte pas y est vide.
    """
    compte = Compte(
        id=copiee.compte,
        tenant_id=client,
        email=copiee.email,
        nom=copiee.nom,
        actif=True,
    )
    set_committed_value(compte, "roles", [*copiee.roles])
    compte.double_sans_secret = copiee.double_active
    ouverte = SessionOuverte(
        id=copiee.id,
        tenant_id=client,
        compte_id=copiee.compte,
        jeton=bytes.fromhex(copiee.empreinte),
        complete=True,
        cree_le=copiee.cree_le,
        vue_le=copiee.vue_le,
        preuve_le=copiee.preuve_le,
        adresse="",
        navigateur="",
    )
    set_committed_value(ouverte, "compte", compte)
    set_committed_value(ouverte, "version_des_droits", version)
    return ouverte


async def fermer(session: AsyncSession, ouverte: SessionOuverte) -> None:
    """Déconnecte un navigateur.

    Args:
        session: Session de la base.
        ouverte: Session à fermer.
    """
    await session.execute(sa.delete(SessionOuverte).where(SessionOuverte.id == ouverte.id))


async def fermer_les_autres(session: AsyncSession, gardee: SessionOuverte) -> None:
    """Déconnecte une personne partout ailleurs. À faire quand son mot de passe change.

    Args:
        session: Session de la base.
        gardee: Session d'où vient la demande.
    """
    await session.execute(
        sa.delete(SessionOuverte).where(
            SessionOuverte.compte_id == gardee.compte_id, SessionOuverte.id != gardee.id
        )
    )


async def fermer_toutes(session: AsyncSession, compte: UUID) -> None:
    """Déconnecte une personne partout.

    Args:
        session: Session de la base.
        compte: Identifiant de son compte.
    """
    await session.execute(sa.delete(SessionOuverte).where(SessionOuverte.compte_id == compte))


def preuve_recente(ouverte: SessionOuverte) -> bool:
    """Dit si un geste sensible est permis sans redemander mot de passe ni clé d'accès.

    Args:
        ouverte: Session de la personne.

    Returns:
        Vrai si l'un des deux a été donné depuis moins de PREUVE.
    """
    return horloge.maintenant() < ouverte.preuve_le + PREUVE


def _en_cours() -> sa.ColumnElement[bool]:
    """Écrit la condition d'une session qui n'est pas finie.

    Returns:
        La condition, à mettre dans une requête sur « SessionOuverte ».
    """
    maintenant = horloge.maintenant()
    return sa.case(
        (
            SessionOuverte.complete,
            sa.and_(
                SessionOuverte.vue_le > maintenant - INACTIVITE,
                SessionOuverte.cree_le > maintenant - DUREE_MAXIMALE,
            ),
        ),
        else_=SessionOuverte.cree_le > maintenant - ATTENTE_DU_CODE,
    )
