"""Portée d'un droit : les éléments d'une personne, ceux de son équipe, ou tous.

Un rôle dit « Voir les factures : les siennes ». PostgreSQL applique lui-même cette limite aux
tables que « app.base.tables.limiter » a préparées : une requête écrite à la main, un total ou une
recherche ne peut pas en montrer trop.

L'élément d'une personne est celui qu'elle a ajouté. Celui de son équipe a été ajouté par une
personne qui partage une équipe avec elle : si elle change d'équipe, ses éléments la suivent.

Hors d'une demande (commande du serveur, tâche de fond, migration), rien n'est limité : il n'y a
personne dont limiter la vue. Dès que « agir_pour » nomme une personne, ses limites doivent être
dites aussi ; sinon, elle ne voit rien dans ces tables.
"""

import contextlib
import json
from collections.abc import AsyncGenerator, Mapping
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.tables import COMPTE, LIMITES, RESERVE, SANS_LIMITE
from app.forme import tous_les_champs
from app.saisie import SaisieRefuseeError

type Portee = Literal["siennes", "equipe", "toutes"]
"""Éléments qu'un droit permet de toucher, du moins au plus."""

SIENNES: Portee = "siennes"
EQUIPE: Portee = "equipe"
TOUTES: Portee = "toutes"

PORTEES: tuple[Portee, ...] = (SIENNES, EQUIPE, TOUTES)
"""Toutes les portées, de la plus étroite à la plus large."""

type Limites = Mapping[str, Portee]
"""Portée des droits limités d'une personne, par nom de droit. Un droit absent vaut pour tout.

Le droit d'un champ réservé y est aussi, avec « toutes », quand la personne l'a. Absent, il est
refusé (app.base.tables.reserver)."""

REFUSE = "Vos rôles ne permettent pas de changer ce champ."
"""Ce que lit une personne qui change un champ réservé à un droit qu'elle n'a pas."""

_REGLER = sa.text("select set_config(:reglage, :valeur, true)")


class HorsDePorteeError(Exception):
    """Une personne change un élément que ses droits ne lui laissent pas changer.

    L'API répond 403 avec ce message, et rien n'est enregistré.
    """

    def __init__(self, portee: str) -> None:
        """Explique le refus.

        Args:
            portee: Portée du droit qu'il aurait fallu : « siennes » ou « equipe ».
        """
        super().__init__(
            "Cet élément n'est pas à vous : vous ne pouvez changer que "
            + ("ceux de votre équipe." if portee == EQUIPE else "les vôtres.")
        )


async def dire_les_limites(session: AsyncSession, limites: Limites) -> None:
    """Dit à PostgreSQL ce que la personne de la session peut toucher, jusqu'à sa fin.

    Une route réservée n'a rien à appeler : « droit » et « connecte » s'en chargent. Une tâche de
    fond qui appelle « agir_pour » l'appelle aussi.

    Args:
        session: Session de la base, rendue par « Base.session ».
        limites: Limites de la personne, telles que « Politique.limites » les donne.

    Example:
        ::

            async with base.session(client) as session:
                await agir_pour(session, compte.id)
                await dire_les_limites(session, droits.limites(compte.roles))
    """
    texte = json.dumps(dict(limites))
    # Relu au début de chaque transaction : voir « app.base.connexion.attacher ».
    session.info[LIMITES] = texte
    await session.execute(_REGLER, {"reglage": LIMITES, "valeur": texte})


@contextlib.asynccontextmanager
async def sans_limite(session: AsyncSession) -> AsyncGenerator[None]:
    """Fait voir et changer tous les éléments du client, et leurs champs réservés, dans un bloc.

    Pour ce que l'application fait elle-même, et non la personne : le paiement ajouté par Awa
    marque réglée une facture ajoutée par Koffi, ou l'application calcule la marge d'une facture.
    Ne rendez pas ce que le bloc a lu à la personne. Une erreur défait ce que le bloc a fait, et
    remet les limites.

    Args:
        session: Session de la base.

    Yields:
        Rien.

    Example:
        ::

            async with sans_limite(session):
                await factures.marquer_reglee(session, paiement.facture)
    """
    # Un point de reprise, comme pour la corbeille : y revenir rend au réglage sa valeur d'avant,
    # même quand la base refuse toute autre requête après une erreur.
    async with session.begin_nested():
        # Le JSON aussi : une copie que l'application garde perdrait les champs réservés.
        with tous_les_champs():
            avant = await session.scalar(sa.select(sa.func.current_setting(LIMITES, True)))
            await session.execute(_REGLER, {"reglage": LIMITES, "valeur": SANS_LIMITE})
            yield
            await session.flush()
            await session.execute(_REGLER, {"reglage": LIMITES, "valeur": avant or ""})


async def permet(session: AsyncSession, droit: str) -> bool:
    """Dit si la session peut toucher un champ réservé à un droit.

    PostgreSQL refuse déjà de le changer. À demander quand la réponse, même sans rien changer,
    apprendrait quelque chose à la personne.

    Args:
        session: Session de la base.
        droit: Droit qui réserve le champ, comme « baux.contrat ».

    Returns:
        Vrai si la personne a ce droit, dans « sans_limite », ou si l'application agit seule.
    """
    if COMPTE not in session.info:
        return True
    # Lu dans la base, et non dans « session.info » : « sans_limite » ne change que là.
    texte = await session.scalar(sa.select(sa.func.current_setting(LIMITES, True)))
    limites = json.loads(texte or "{}")
    return TOUTES in (limites.get(droit), limites.get("*"))


async def dans_la_portee(session: AsyncSession, droit: str, auteur: UUID | None) -> bool:
    """Dit si un élément est de ceux qu'un droit permet de toucher, pour la personne de la session.

    PostgreSQL le contrôle déjà pour lire, modifier et supprimer. À demander pour un geste qui
    n'écrit pas dans la table de l'élément. Le droit lui-même se demande à part.

    Args:
        session: Session de la base.
        droit: Le droit, comme « factures.modifier ».
        auteur: Qui a ajouté l'élément. None si on ne le sait pas.

    Returns:
        Vrai si la portée de ce droit va jusqu'à lui.
    """
    auteurs = await session.scalar(
        sa.select(sa.func.public.kora_auteurs(droit, type_=sa.ARRAY(sa.Uuid)))
    )
    return auteurs is None or auteur in auteurs


def refus_du_champ(erreur: SQLAlchemyError) -> SaisieRefuseeError | None:
    """Reconnaît le refus de « kora_reserver » (app/base/tables.py).

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, qui nomme le champ, ou None si l'erreur dit autre chose.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != RESERVE:
        return None
    return SaisieRefuseeError({str(getattr(origine, "detail", "")): REFUSE})
