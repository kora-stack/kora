"""Rôles de départ : posés une fois chez chaque client, qui en fait ensuite ce qu'il veut.

Le développeur les écrit dans roles.yaml, et « kora gen » les traduit dans app/departs.py. Les
ouvriers appellent « poser_les_roles » en arrivant chez un client, au démarrage puis chaque heure.

La table « roles_poses » retient ce qui a été posé. Un rôle changé ou supprimé par le client ne
revient donc jamais.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app import horloge
from app.base.modeles import DuClient, Modele
from app.base.portees import TOUTES, Limites, Portee
from app.comptes import roles
from app.comptes.gestion import reserver_les_droits
from app.droits.catalogue import Catalogue
from app.droits.modeles import DroitDuRole, Role, VersionDuRole

journal = logging.getLogger("app")


class RolePose(DuClient, Modele):
    """Un rôle de départ déjà posé chez ce client. La migration 0024 crée la table.

    Attributes:
        nom: Son nom dans roles.yaml. Le client a pu renommer le sien depuis.
        role_id: Le rôle du client. None s'il l'a supprimé.
        pose_le: Quand il a été posé.
    """

    __tablename__ = "roles_poses"

    nom: Mapped[str]
    role_id: Mapped[UUID | None]
    pose_le: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


@dataclass(frozen=True, slots=True)
class RolePropose:
    """Ce que l'application donnerait aujourd'hui à un rôle de départ, si le client l'acceptait.

    Attributes:
        nom: Son nom dans roles.yaml. Le client a pu renommer le sien.
        droits: La portée de chaque droit.
        nouveau: Vrai si ce rôle n'a jamais eu ces droits-là chez ce client : une nouvelle version
            de l'application les propose. Faux s'il les a eus : le client a choisi autre chose.
    """

    nom: str
    droits: Limites
    nouveau: bool


async def poser_les_roles(
    session: AsyncSession, catalogue: Catalogue, departs: Mapping[str, Limites]
) -> list[str]:
    """Crée chez un client les rôles de départ jamais posés chez lui.

    Un rôle du même nom, créé par le client, est gardé tel quel : ses droits ne changent pas.
    Personne ne reçoit un rôle : l'administrateur les donne.

    Args:
        session: Session de la base, ouverte sur le client, sans personne.
        catalogue: Droits déclarés par les modules.
        departs: Les droits de chaque rôle, par nom, avec leur portée.

    Returns:
        Les noms des rôles créés.
    """
    if not await _manquants(session, departs):
        return []
    # Deux copies de l'application démarrent ensemble : la seconde attend, puis ne trouve plus rien.
    await reserver_les_droits(session)
    crees: list[str] = []
    for nom in await _manquants(session, departs):
        # Python et PostgreSQL n'ont pas toujours les mêmes minuscules : deux noms du fichier
        # peuvent n'en faire qu'un ici. Le premier suffit.
        if nom not in await _manquants(session, {nom: departs[nom]}):
            continue
        role = await session.scalar(
            sa.select(Role).where(sa.func.lower(Role.nom) == sa.func.lower(nom))
        )
        if role is None:
            connus = _connus(catalogue, departs[nom])
            if ecartes := sorted(departs[nom].keys() - connus.keys()):
                journal.warning("✗ Rôle de départ « %s » : sans %s", nom, ", ".join(ecartes))
            role = await roles.enregistrer(session, nom, connus)
            crees.append(nom)
        session.add(RolePose(nom=nom, role_id=role.id, pose_le=horloge.maintenant()))
        await session.flush()
    return crees


async def comparer_les_roles(
    session: AsyncSession, catalogue: Catalogue, departs: Mapping[str, Limites]
) -> dict[UUID, RolePropose]:
    """Dit quels rôles de départ n'ont plus chez un client les droits que l'application propose.

    Rien ne change ici : la page « Rôles » montre les deux, et la personne choisit.

    Args:
        session: Session de la base, ouverte sur le client.
        catalogue: Droits déclarés par les modules.
        departs: Les droits de chaque rôle, par nom, avec leur portée.

    Returns:
        Ce que l'application propose, par rôle du client. Un rôle qui a déjà ces droits, ou que le
        client a supprimé, n'y est pas.
    """
    if not departs:
        return {}
    # Un nom du fichier par ligne : PostgreSQL compare, comme pour poser les rôles.
    voulu = sa.func.unnest(sa.cast(list(departs), sa.ARRAY(sa.Text))).column_valued("voulu")
    poses = {
        nom: role_id
        for nom, role_id in await session.execute(
            sa.select(voulu, RolePose.role_id).join(
                RolePose, sa.func.lower(RolePose.nom) == sa.func.lower(voulu)
            )
        )
        if role_id is not None
    }
    donnes: dict[UUID, dict[str, str]] = {role_id: {} for role_id in poses.values()}
    for donne in await session.scalars(
        sa.select(DroitDuRole).where(DroitDuRole.role_id.in_(donnes))
    ):
        # Un module retiré laisse ses droits dans la base : ils ne donnent plus rien.
        if donne.droit in catalogue:
            donnes[donne.role_id][donne.droit] = donne.portee
    proposes: dict[UUID, RolePropose] = {}
    # PostgreSQL peut confondre deux noms du fichier : comme pour les poser, le premier compte.
    vus: set[UUID] = set()
    for nom, droits in departs.items():
        role_id = poses.get(nom)
        if role_id is None or role_id in vus:
            continue
        vus.add(role_id)
        connus = _connus(catalogue, droits)
        if donnes[role_id] == connus:
            continue
        gardees = await session.execute(
            sa.select(VersionDuRole.droits, VersionDuRole.limites).where(
                VersionDuRole.role_id == role_id
            )
        )
        deja_eus = any(
            connus == {d: limites.get(d, TOUTES) for d in droits_d_avant if d in catalogue}
            for droits_d_avant, limites in gardees
        )
        proposes[role_id] = RolePropose(nom=nom, droits=connus, nouveau=not deja_eus)
    return proposes


async def signaler_les_ecarts(
    session: AsyncSession, catalogue: Catalogue, departs: Mapping[str, Limites]
) -> None:
    """Écrit au journal les rôles posés dont les droits ne sont plus ceux de roles.yaml.

    Pour « kora dev » seulement : le développeur change le fichier, et croirait que l'application
    le suit. Chez un client, cet écart est normal : il a réglé ses rôles.

    Args:
        session: Session de la base, ouverte sur le client.
        catalogue: Droits déclarés par les modules.
        departs: Les droits de chaque rôle, par nom, avec leur portée.
    """
    if ecarts := (await comparer_les_roles(session, catalogue, departs)).values():
        journal.warning(
            "⚠ Déjà posé ici, un rôle ne suit plus roles.yaml : %s. Pour lui donner les nouveaux "
            "droits : page « Rôles », « Comparer ».",
            ", ".join(f"« {propose.nom} »" for propose in ecarts),
        )


async def _manquants(session: AsyncSession, departs: Mapping[str, Limites]) -> list[str]:
    """Dit quels rôles de départ n'ont jamais été posés chez un client.

    Args:
        session: Session de la base, ouverte sur le client.
        departs: Les rôles de départ, par nom.

    Returns:
        Leurs noms, dans l'ordre de roles.yaml.
    """
    if not departs:
        return []
    # PostgreSQL compare : ses minuscules ne sont pas toujours celles de Python.
    voulu = sa.func.unnest(sa.cast(list(departs), sa.ARRAY(sa.Text))).column_valued("voulu")
    pose = sa.exists().where(sa.func.lower(RolePose.nom) == sa.func.lower(voulu))
    manquants = set(await session.scalars(sa.select(voulu).where(~pose)))
    return [nom for nom in departs if nom in manquants]


def _connus(catalogue: Catalogue, droits: Limites) -> dict[str, Portee]:
    """Retire d'un rôle de départ ce que l'application ne sait pas donner.

    Un test livré avec le projet le refuse déjà. Ici, un droit écrit de travers en donne moins,
    jamais plus.

    Args:
        catalogue: Droits déclarés par les modules.
        droits: La portée de chaque droit écrit.

    Returns:
        La portée de ceux qui conviennent.
    """
    return {
        droit: portee
        for droit, portee in droits.items()
        if droit in catalogue and (portee == TOUTES or catalogue[droit].portee)
    }
