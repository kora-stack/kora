"""Rôles créés par un client.

Les rôles fournis sont dans le code (app/droits/modeles.py) et ne se modifient pas. Chaque
changement augmente le numéro des droits : l'application relit alors les règles. Il garde aussi
une version du rôle, à laquelle on peut revenir.
"""

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.portees import PORTEES, SIENNES, TOUTES, Limites, Portee
from app.comptes.administration import Auteur
from app.comptes.connexion import ChampRefuseError, exiger_du_texte
from app.comptes.modeles import Compte, RoleDuCompte
from app.droits.catalogue import Catalogue
from app.droits.modeles import (
    ADMINISTRATEUR,
    NOM_MAXIMAL,
    ROLES,
    DroitDuRole,
    Role,
    VersionDesDroits,
    VersionDuRole,
)
from app.erreurs import ProblemeError

NOMS_MONTRES = 5
"""Nombre de personnes nommées pour chaque droit perdu : au-delà, un nombre suffit."""

VERSIONS_MONTREES = 50
"""Nombre de versions d'un rôle rendues à la page. Les plus anciennes restent dans la base."""


@dataclass(frozen=True, slots=True)
class Perte:
    """Un droit que des personnes perdraient.

    Attributes:
        droit: Son nom.
        reste: Éléments pour lesquels elles l'auraient encore. None : elles le perdraient.
        noms: NOMS_MONTRES d'entre elles au plus, par ordre alphabétique.
        nombre: Combien elles sont.
        moi: Vrai si la personne qui agit en fait partie.
        administrateurs_seuls: Vrai si seuls les administrateurs l'auraient encore.
    """

    droit: str
    reste: Portee | None
    noms: list[str]
    nombre: int
    moi: bool
    administrateurs_seuls: bool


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


async def creer(
    auteur: Auteur,
    catalogue: Catalogue,
    nom: str,
    droits: Collection[str],
    limites: Limites | None = None,
) -> str:
    """Crée un rôle.

    Args:
        auteur: Personne qui agit.
        catalogue: Droits déclarés par les modules.
        nom: Nom saisi.
        droits: Noms des droits à donner.
        limites: Portée de ceux qui ne valent pas pour tous les éléments.

    Returns:
        La clé du rôle.
    """
    donnes = _reunir(auteur, catalogue, droits, limites or {})
    role = await enregistrer(auteur.session, await _nom_libre(auteur.session, nom), donnes)
    auteur.noter(f"rôle « {role.nom} » ({role.id}) créé : {_en_clair(donnes)}")
    return str(role.id)


async def enregistrer(session: AsyncSession, nom: str, droits: Limites) -> Role:
    """Écrit un nouveau rôle dans la base, avec sa première version. Ne contrôle rien.

    « creer » l'appelle après avoir contrôlé la personne et le nom, et « poser_les_roles »
    (app/comptes/departs.py) pour l'application elle-même.

    Args:
        session: Session de la base, qui réserve les droits du client.
        nom: Nom que personne ne porte chez lui.
        droits: La portée de chaque droit, « toutes » comprise.

    Returns:
        Le rôle.
    """
    role = Role(nom=nom)
    session.add(role)
    await session.flush()
    await _donner(session, role.id, droits)
    _garder(session, role, 1, droits)
    return role


async def modifier(
    auteur: Auteur,
    catalogue: Catalogue,
    cle: str,
    nom: str,
    droits: Collection[str],
    limites: Limites | None = None,
    *,
    version: int | None = None,
) -> None:
    """Change le nom et les droits d'un rôle. Cela vaut dès la demande suivante de chacun.

    Sans rien de changé, il n'y a pas de version de plus.

    Args:
        auteur: Personne qui agit. Elle peut s'ôter un droit à elle-même.
        catalogue: Droits déclarés par les modules.
        cle: Clé du rôle.
        nom: Nom saisi.
        droits: Tous les droits qu'il doit avoir ; ceux qui n'y sont pas lui sont retirés.
        limites: Portée de ceux qui ne valent pas pour tous les éléments. None : celles d'avant.
        version: Dernière version quand la personne l'a lu. None : ne pas comparer.

    Raises:
        ProblemeError: Quelqu'un d'autre a changé ce rôle depuis : réponse 409.
    """
    role = await _trouver(auteur, cle)
    du_role = DroitDuRole.role_id == role.id
    lus = await auteur.session.execute(
        sa.select(DroitDuRole.droit, DroitDuRole.portee).where(du_role)
    )
    avant: dict[str, Portee] = {droit: cast("Portee", portee) for droit, portee in lus}
    donnes = _reunir(auteur, catalogue, droits, avant if limites is None else limites)
    nouveau = await _nom_libre(auteur.session, nom, sauf=role.id)
    if (nouveau, donnes) == (role.nom, avant):
        return
    du_meme = sa.select(sa.func.max(VersionDuRole.numero)).where(VersionDuRole.role_id == role.id)
    derniere = await auteur.session.scalar(du_meme) or 0
    if version is not None and version != derniere:
        raise ProblemeError(
            409, "Quelqu'un vient de changer ce rôle. Fermez cette fenêtre et vérifiez-le."
        )
    role.nom = nouveau
    # Ceux qui restent ne sont pas réécrits : le journal d'audit dirait qu'ils ont changé.
    await auteur.session.execute(
        sa.delete(DroitDuRole).where(du_role, DroitDuRole.droit.not_in(donnes))
    )
    for droit in donnes.keys() & avant.keys():
        if donnes[droit] != avant[droit]:
            await auteur.session.execute(
                sa.update(DroitDuRole)
                .where(du_role, DroitDuRole.droit == droit)
                .values(portee=donnes[droit])
            )
    ajoutes: dict[str, Portee] = {d: donnes[d] for d in donnes.keys() - avant.keys()}
    await _donner(auteur.session, role.id, ajoutes)
    _garder(auteur.session, role, derniere + 1, donnes)
    auteur.noter(f"rôle « {role.nom} » ({role.id}) modifié : {_en_clair(donnes)}")


async def prevoir(
    auteur: Auteur,
    catalogue: Catalogue,
    cle: str,
    nom: str,
    droits: Collection[str],
    limites: Limites | None = None,
) -> list[Perte]:
    """Dit qui perdrait un droit, en tout ou en partie, si un rôle changeait. Ne change rien.

    Un changement qui serait refusé l'est déjà ici : personne ne confirme pour rien.

    Les autres rôles de chacun comptent. Un compte désactivé n'est pas compté.

    Args:
        auteur: Personne qui agit.
        catalogue: Droits déclarés par les modules.
        cle: Clé du rôle.
        nom: Nom saisi.
        droits: Tous les droits qu'il aurait.
        limites: Leur portée, comme pour « modifier ».

    Returns:
        Un élément par droit que quelqu'un perdrait, dans l'ordre du catalogue. Deux si certaines
        personnes le perdent et que d'autres le gardent pour moins d'éléments.
    """
    role = await _trouver(auteur, cle)
    cle = str(role.id)
    avant = auteur.droits.portees([cle])
    donnes = _reunir(auteur, catalogue, droits, avant if limites is None else limites)
    await _nom_libre(auteur.session, nom, sauf=role.id)
    reduits = [
        droit
        for droit in catalogue
        if droit in avant and _etendue(donnes.get(droit)) < _etendue(avant[droit])
    ]
    if not reduits:
        return []
    # Calculé une fois par groupe, et sans Casbin, qui relit toutes les règles à chaque question :
    # avec des milliers de groupes, l'application entière attendrait.
    groupes = [
        (roles, nombre, noms, auteur.droits.portees([autre for autre in roles if autre != cle]))
        for roles, nombre, noms in await _grouper(auteur.session)
    ]
    pertes: list[Perte] = []
    for droit in reduits:
        touches: dict[Portee | None, list[tuple[list[str], int, list[str]]]] = {}
        d_autres = False
        for roles, nombre, noms, ailleurs in groupes:
            du_role = donnes.get(droit) if cle in roles else None
            reste = max(ailleurs.get(droit), du_role, key=_etendue)
            d_autres |= reste is not None and ADMINISTRATEUR not in roles
            if cle in roles and _etendue(reste) < _etendue(avant[droit]):
                # « ailleurs » donnait déjà moins que ce rôle : la personne y perd vraiment.
                touches.setdefault(reste, []).append((roles, nombre, noms))
        pertes += [
            Perte(
                droit=droit,
                reste=reste,
                noms=sorted((n for _, _, noms in siens for n in noms), key=_rang)[:NOMS_MONTRES],
                nombre=sum(nombre for _, nombre, _ in siens),
                # Ses rôles sont ceux d'un des groupes : son compte est actif.
                moi=any(set(roles) == set(auteur.compte.roles) for roles, _, _ in siens),
                administrateurs_seuls=not d_autres,
            )
            for reste, siens in sorted(touches.items(), key=lambda paire: _etendue(paire[0]))
        ]
    return pertes


async def lister_les_versions(auteur: Auteur, cle: str) -> list[VersionDuRole]:
    """Donne les dernières versions d'un rôle.

    Args:
        auteur: Personne qui demande.
        cle: Clé du rôle.

    Returns:
        VERSIONS_MONTREES au plus, la plus récente d'abord.
    """
    role = await _trouver(auteur, cle)
    lues = await auteur.session.scalars(
        sa.select(VersionDuRole)
        .where(VersionDuRole.role_id == role.id)
        .order_by(VersionDuRole.numero.desc())
        .limit(VERSIONS_MONTREES)
    )
    return list(lues)


async def _grouper(session: AsyncSession) -> list[tuple[list[str], int, list[str]]]:
    """Réunit les personnes qui ont les mêmes rôles, pour ne pas les compter une par une.

    Args:
        session: Session de la base.

    Returns:
        Pour chaque sorte : les clés des rôles, combien de comptes actifs les ont, et
        NOMS_MONTRES de leurs noms au plus. L'adresse remplace un nom vide.
    """
    qui = sa.func.coalesce(sa.func.nullif(Compte.nom, ""), Compte.email)
    un = sa.select(Compte.roles.label("roles"), qui.label("nom")).where(Compte.actif).subquery("un")
    noms = sa.func.array_agg(
        aggregate_order_by(un.c.nom, sa.func.lower(un.c.nom)), type_=ARRAY(sa.Text)
    )
    lus = await session.execute(
        sa.select(un.c.roles, sa.func.count(), noms[1:NOMS_MONTRES]).group_by(un.c.roles)
    )
    return [(roles, nombre, premiers) for roles, nombre, premiers in lus]


def _etendue(portee: Portee | None) -> int:
    """Range les portées, pour les comparer.

    Args:
        portee: La portée, ou None sans le droit.

    Returns:
        0 sans le droit, puis d'autant plus qu'il vaut pour plus d'éléments.
    """
    return 0 if portee is None else 1 + PORTEES.index(portee)


def limites_de(droits: Limites) -> dict[str, Portee]:
    """Garde les droits qui ne valent pas pour tous les éléments.

    Args:
        droits: La portée de chaque droit, « toutes » comprise.

    Returns:
        La portée des autres.
    """
    return {droit: portee for droit, portee in droits.items() if portee != TOUTES}


def _rang(nom: str) -> str:
    """Donne de quoi ranger un nom comme dans un annuaire.

    Args:
        nom: Le nom.

    Returns:
        Le nom sans accent ni majuscule : « Éric » se range avant « Zoé ».
    """
    lettres = unicodedata.normalize("NFKD", nom)
    return "".join(c for c in lettres if not unicodedata.combining(c)).casefold()


def _garder(session: AsyncSession, role: Role, numero: int, droits: Limites) -> None:
    """Garde une version d'un rôle.

    Args:
        session: Session de la base, qui réserve les droits du client : deux versions ne
            prennent pas le même numéro.
        role: Le rôle, avec son nouveau nom.
        numero: Numéro de la version.
        droits: La portée de tous ses droits.
    """
    session.add(
        VersionDuRole(
            role_id=role.id,
            numero=numero,
            nom=role.nom,
            droits=sorted(droits),
            limites=limites_de(droits),
        )
    )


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


def _reunir(
    auteur: Auteur, catalogue: Catalogue, droits: Collection[str], limites: Limites
) -> dict[str, Portee]:
    """Réunit des droits et leur portée, et refuse ce que la personne ne peut pas donner.

    Args:
        auteur: Personne qui agit.
        catalogue: Droits déclarés par les modules.
        droits: Droits à donner.
        limites: Portée de ceux qui ne valent pas pour tous les éléments. Celle d'un droit qui
            n'est pas donné est ignorée.

    Returns:
        La portée de chaque droit, « toutes » comprise.

    Raises:
        ChampRefuseError: L'un d'eux n'existe pas, ou ne se limite pas : réponse 422.
        ProblemeError: Il en manque un à la personne, ou elle ne l'a que pour moins d'éléments :
            réponse 403.
    """
    if inconnus := sorted(set(droits) - set(catalogue)):
        raise ChampRefuseError("droits", f"Droit inconnu : {', '.join(inconnus)[:200]}.")
    donnes: dict[str, Portee] = {droit: limites.get(droit, TOUTES) for droit in droits}
    if fixes := sorted(droit for droit in limites_de(donnes) if not catalogue[droit].portee):
        raise ChampRefuseError(
            "limites", f"Ce droit vaut pour tous les éléments : {', '.join(fixes)[:200]}."
        )
    if not auteur.a_tous(dict.fromkeys(droits, SIENNES)):
        raise ProblemeError(403, "Vous ne pouvez pas donner un droit que vous n'avez pas.")
    if not auteur.a_tous(donnes):
        raise ProblemeError(
            403, "Vous ne pouvez pas donner un droit pour plus d'éléments que vous ne l'avez."
        )
    return donnes


def nettoyer_le_nom(nom: str, vide: str) -> str:
    """Contrôle un nom que d'autres liront pour choisir : celui d'un rôle ou d'une équipe.

    Args:
        nom: Nom saisi.
        vide: Ce qu'il faut répondre s'il n'y a rien.

    Returns:
        Le nom, sans espace autour, chaque accent écrit de la même façon.

    Raises:
        ChampRefuseError: Il est vide, trop long, ou contient un caractère interdit :
            réponse 422.
    """
    # Un accent s'écrit de deux façons, que rien ne distingue à l'écran.
    nom = unicodedata.normalize("NFC", nom).strip()
    exiger_du_texte("nom", nom)
    if any(unicodedata.category(caractere) == "Cf" for caractere in nom):
        raise ChampRefuseError("nom", "Ce nom contient un caractère invisible.")
    if not nom:
        raise ChampRefuseError("nom", vide)
    if len(nom) > NOM_MAXIMAL:
        raise ChampRefuseError("nom", f"{NOM_MAXIMAL} caractères au plus.")
    return nom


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
    nom = nettoyer_le_nom(nom, "Donnez un nom à ce rôle.")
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


async def _donner(session: AsyncSession, role: UUID, droits: Limites) -> None:
    """Donne des droits à un rôle.

    Args:
        session: Session de la base.
        role: Le rôle.
        droits: La portée de droits qu'il n'a pas.
    """
    session.add_all(
        DroitDuRole(role_id=role, droit=droit, portee=portee)
        for droit, portee in sorted(droits.items())
    )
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


def _en_clair(droits: Limites) -> str:
    """Écrit une liste de droits pour le journal.

    Args:
        droits: La portée de chacun.

    Returns:
        Leurs noms, ou « aucun droit ».
    """
    return (
        ", ".join(
            droit if portee == TOUTES else f"{droit} ({portee})"
            for droit, portee in sorted(droits.items())
        )
        or "aucun droit"
    )
