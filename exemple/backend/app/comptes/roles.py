"""Rôles créés par un client.

Les rôles fournis sont dans le code (app/droits/modeles.py) et ne se modifient pas. Chaque
changement augmente le numéro des droits : l'application relit alors les règles.
"""

import unicodedata
from collections.abc import Collection
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.comptes.administration import Auteur
from app.comptes.connexion import ChampRefuseError, exiger_du_texte
from app.comptes.modeles import RoleDuCompte
from app.droits.catalogue import Catalogue
from app.droits.modeles import NOM_MAXIMAL, ROLES, DroitDuRole, Role, VersionDesDroits
from app.erreurs import ProblemeError


async def compter(session: AsyncSession) -> dict[str, int]:
    """Compte les personnes de chaque rôle.

    Args:
        session: Session de la base.

    Returns:
        Le nombre de comptes, actifs ou non, par clé de rôle. Une personne compte dans
        chacun de ses rôles ; un rôle sans personne n'y est pas.
    """
    lignes = await session.execute(
        sa.select(RoleDuCompte.cle, sa.func.count()).group_by(RoleDuCompte.cle)
    )
    return dict(lignes.all())


async def creer(auteur: Auteur, catalogue: Catalogue, nom: str, droits: Collection[str]) -> str:
    """Crée un rôle.

    Args:
        auteur: Personne qui agit.
        catalogue: Droits déclarés par les modules.
        nom: Nom saisi.
        droits: Noms des droits à donner.

    Returns:
        La clé du rôle.
    """
    _exiger_les_droits(auteur, catalogue, droits)
    role = Role(nom=await _nom_libre(auteur.session, nom))
    auteur.session.add(role)
    await auteur.session.flush()
    await _donner(auteur.session, role.id, droits)
    auteur.noter(f"rôle « {role.nom} » ({role.id}) créé : {_en_clair(droits)}")
    return str(role.id)


async def modifier(
    auteur: Auteur, catalogue: Catalogue, cle: str, nom: str, droits: Collection[str]
) -> None:
    """Change le nom et les droits d'un rôle. Cela vaut dès la demande suivante de chacun.

    Args:
        auteur: Personne qui agit. Elle peut s'ôter un droit à elle-même.
        catalogue: Droits déclarés par les modules.
        cle: Clé du rôle.
        nom: Nom saisi.
        droits: Tous les droits qu'il doit avoir ; ceux qui n'y sont pas lui sont retirés.
    """
    role = await _trouver(auteur, cle)
    _exiger_les_droits(auteur, catalogue, droits)
    role.nom = await _nom_libre(auteur.session, nom, sauf=role.id)
    du_role = DroitDuRole.role_id == role.id
    # Ceux qui restent ne sont pas réécrits : le journal d'audit dirait qu'ils ont changé.
    await auteur.session.execute(
        sa.delete(DroitDuRole).where(du_role, DroitDuRole.droit.not_in(droits))
    )
    gardes = await auteur.session.scalars(sa.select(DroitDuRole.droit).where(du_role))
    await _donner(auteur.session, role.id, set(droits).difference(gardes))
    auteur.noter(f"rôle « {role.nom} » ({role.id}) modifié : {_en_clair(droits)}")


async def supprimer(auteur: Auteur, cle: str) -> None:
    """Supprime un rôle que personne n'a.

    Args:
        auteur: Personne qui agit.
        cle: Clé du rôle.

    Raises:
        ProblemeError: Des comptes l'ont encore : réponse 409, avec leur nombre.
    """
    role = await _trouver(auteur, cle)
    if nombre := (await compter(auteur.session)).get(str(role.id)):
        raise ProblemeError(
            409,
            "Une personne a encore ce rôle. Retirez-le-lui d'abord."
            if nombre == 1
            else f"{nombre} personnes ont encore ce rôle. Retirez-le-leur d'abord.",
        )
    # Ses droits partent avec lui (« on delete cascade »).
    await auteur.session.execute(sa.delete(Role).where(Role.id == role.id))
    await _changer_de_version(auteur.session)
    auteur.noter(f"rôle « {role.nom} » ({role.id}) supprimé")


async def _trouver(auteur: Auteur, cle: str) -> Role:
    """Trouve un rôle que la personne peut modifier.

    Args:
        auteur: Personne qui agit.
        cle: Clé reçue.

    Returns:
        Le rôle.

    Raises:
        ProblemeError: C'est un rôle fourni : réponse 409. Il n'existe pas : 404. Il a un
            droit que la personne n'a pas : 403.
    """
    if cle in ROLES:
        raise ProblemeError(
            409, "Ce rôle est fourni avec l'application et ne se modifie pas. Copiez-le."
        )
    try:
        role = await auteur.session.scalar(sa.select(Role).where(Role.id == UUID(cle)))
    except ValueError:
        role = None
    if role is None:
        raise ProblemeError(404, "Ce rôle n'existe pas, ou plus.")
    # Jamais la clé reçue : elle peut s'écrire de plusieurs façons, que la politique ignore.
    if not auteur.domine([str(role.id)]):
        raise ProblemeError(
            403, "Ce rôle donne des droits que vous n'avez pas : vous ne pouvez pas le modifier."
        )
    return role


def _exiger_les_droits(auteur: Auteur, catalogue: Catalogue, droits: Collection[str]) -> None:
    """Refuse un droit inconnu, ou que la personne n'a pas.

    Args:
        auteur: Personne qui agit.
        catalogue: Droits déclarés par les modules.
        droits: Droits à donner.

    Raises:
        ChampRefuseError: L'un d'eux n'existe pas : réponse 422.
        ProblemeError: Il en manque un à la personne : réponse 403.
    """
    if inconnus := sorted(set(droits) - set(catalogue)):
        raise ChampRefuseError("droits", f"Droit inconnu : {', '.join(inconnus)[:200]}.")
    if not auteur.a_tous(droits):
        raise ProblemeError(403, "Vous ne pouvez pas donner un droit que vous n'avez pas.")


async def _nom_libre(session: AsyncSession, nom: str, sauf: UUID | None = None) -> str:
    """Contrôle le nom d'un rôle.

    Args:
        session: Session de la base, qui réserve les droits du client : aucun autre rôle
            ne peut prendre ce nom pendant ce temps.
        nom: Nom saisi.
        sauf: Rôle qui a le droit de porter déjà ce nom.

    Returns:
        Le nom, sans espace autour.

    Raises:
        ChampRefuseError: Il est vide, trop long, ou contient un caractère interdit :
            réponse 422. Un autre rôle le porte : réponse 409.
    """
    # Un accent s'écrit de deux façons, que rien ne distingue à l'écran.
    nom = unicodedata.normalize("NFC", nom).strip()
    exiger_du_texte("nom", nom)
    if any(unicodedata.category(caractere) == "Cf" for caractere in nom):
        raise ChampRefuseError("nom", "Ce nom contient un caractère invisible.")
    if not nom:
        raise ChampRefuseError("nom", "Donnez un nom à ce rôle.")
    if len(nom) > NOM_MAXIMAL:
        raise ChampRefuseError("nom", f"{NOM_MAXIMAL} caractères au plus.")
    pris = nom.lower() in {texte.lower() for role in ROLES.items() for texte in role}
    if not pris:
        # PostgreSQL compare : ses minuscules ne sont pas toujours celles de Python.
        meme = sa.func.lower(Role.nom) == sa.func.lower(nom)
        if sauf is not None:
            meme = sa.and_(meme, Role.id != sauf)
        pris = await session.scalar(sa.select(Role.id).where(meme)) is not None
    if pris:
        raise ChampRefuseError("nom", "Un autre rôle porte déjà ce nom.", code=409)
    return nom


async def _donner(session: AsyncSession, role: UUID, droits: Collection[str]) -> None:
    """Donne des droits à un rôle.

    Args:
        session: Session de la base.
        role: Le rôle.
        droits: Des droits qu'il n'a pas.
    """
    session.add_all(DroitDuRole(role_id=role, droit=droit) for droit in sorted(set(droits)))
    await session.flush()
    await _changer_de_version(session)


async def _changer_de_version(session: AsyncSession) -> None:
    """Dit à l'application que ses règles ne sont plus à jour.

    Args:
        session: Session de la base, où « administration.ouvrir » a créé la ligne.
    """
    await session.execute(
        sa.update(VersionDesDroits)
        .values(version=VersionDesDroits.version + 1)
        .execution_options(synchronize_session=False)
    )


def _en_clair(droits: Collection[str]) -> str:
    """Écrit une liste de droits pour le journal.

    Args:
        droits: Noms des droits.

    Returns:
        Leurs noms, ou « aucun droit ».
    """
    return ", ".join(sorted(set(droits))) or "aucun droit"
