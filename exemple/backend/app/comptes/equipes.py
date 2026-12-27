"""Équipes d'un client : des personnes qui peuvent voir les éléments les unes des autres.

Une équipe ne donne aucun droit. Elle dit seulement qui sont « les éléments de l'équipe », pour
un rôle qui y limite un droit (app/base/portees.py). Un changement vaut dès la demande suivante :
la base relit les équipes à chaque fois.
"""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.listes import lire_page
from app.base.recherche import contient, sans_accent
from app.comptes.administration import Auteur
from app.comptes.connexion import ChampRefuseError, exiger_du_texte
from app.comptes.modeles import Compte
from app.comptes.roles import nettoyer_le_nom
from app.droits.modeles import Equipe, MembreDeLEquipe
from app.erreurs import ProblemeError


async def lister(
    session: AsyncSession, recherche: str, nombre: int, page: int
) -> tuple[int, list[tuple[Equipe, int]]]:
    """Liste les équipes, par nom.

    Args:
        session: Session de la base.
        recherche: Mots du nom, avec ou sans accents. Vide : toutes.
        nombre: Nombre d'équipes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre d'équipes trouvées, puis celles de la page, chacune avec son nombre de personnes.
    """
    recherche = recherche.strip()
    exiger_du_texte("recherche", recherche, place="query")
    total, equipes = await lire_page(
        session,
        # Deux noms ne sont jamais égaux ainsi : un index l'interdit.
        sa.select(Equipe)
        .where(contient(recherche, sans_accent(Equipe.nom)))
        .order_by(sa.func.lower(Equipe.nom)),
        nombre,
        page,
    )
    comptes = await session.execute(
        sa.select(MembreDeLEquipe.equipe_id, sa.func.count())
        .where(MembreDeLEquipe.equipe_id.in_([equipe.id for equipe in equipes]))
        .group_by(MembreDeLEquipe.equipe_id)
    )
    membres = dict(comptes.all())
    return total, [(equipe, membres.get(equipe.id, 0)) for equipe in equipes]


async def creer(auteur: Auteur, nom: str) -> Equipe:
    """Crée une équipe, sans personne dedans.

    Args:
        auteur: Personne qui agit.
        nom: Nom saisi.

    Returns:
        L'équipe.
    """
    equipe = Equipe(nom=await _nom_libre(auteur.session, nom))
    auteur.session.add(equipe)
    await auteur.session.flush()
    auteur.noter(f"équipe « {equipe.nom} » ({equipe.id}) créée")
    return equipe


async def renommer(auteur: Auteur, equipe: UUID, nom: str) -> None:
    """Change le nom d'une équipe.

    Args:
        auteur: Personne qui agit.
        equipe: L'équipe.
        nom: Nom saisi.
    """
    trouvee = await trouver(auteur.session, equipe)
    trouvee.nom = await _nom_libre(auteur.session, nom, sauf=equipe)
    auteur.noter(f"équipe {equipe} renommée « {trouvee.nom} »")


async def supprimer(auteur: Auteur, equipe: UUID) -> None:
    """Supprime une équipe. Ses membres gardent leur compte et ce qu'ils ont ajouté.

    Args:
        auteur: Personne qui agit.
        equipe: L'équipe.
    """
    trouvee = await trouver(auteur.session, equipe)
    # Avant l'équipe, et non par « on delete cascade » : le journal d'audit la nomme encore.
    await auteur.session.execute(
        sa.delete(MembreDeLEquipe).where(MembreDeLEquipe.equipe_id == equipe)
    )
    await auteur.session.execute(sa.delete(Equipe).where(Equipe.id == equipe))
    auteur.noter(f"équipe « {trouvee.nom} » ({equipe}) supprimée")


async def lister_les_membres(
    session: AsyncSession, equipe: UUID, nombre: int, page: int
) -> tuple[int, list[Compte]]:
    """Liste les personnes d'une équipe, par nom puis par adresse.

    Args:
        session: Session de la base.
        equipe: L'équipe.
        nombre: Nombre de personnes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre de personnes, et celles de la page, comptes désactivés compris.
    """
    await trouver(session, equipe)
    return await lire_page(session, _par_nom(Compte.id.in_(_dedans(equipe))), nombre, page)


async def chercher_des_candidats(
    session: AsyncSession, equipe: UUID, recherche: str, nombre: int, page: int
) -> tuple[int, list[Compte]]:
    """Cherche des personnes qui ne sont pas encore dans une équipe.

    Args:
        session: Session de la base.
        equipe: L'équipe.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents.
        nombre: Nombre de personnes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre de personnes trouvées, et celles de la page. Jamais un compte désactivé.
    """
    await trouver(session, equipe)
    recherche = recherche.strip()
    exiger_du_texte("recherche", recherche, place="query")
    voulus = _par_nom(
        Compte.actif.is_(True),
        Compte.id.not_in(_dedans(equipe)),
        contient(recherche, sans_accent(Compte.nom, Compte.email)),
    )
    return await lire_page(session, voulus, nombre, page)


async def ajouter(auteur: Auteur, equipe: UUID, compte: UUID) -> None:
    """Met une personne dans une équipe. Ne fait rien si elle y est déjà.

    Args:
        auteur: Personne qui agit. Elle peut se mettre elle-même dans une équipe.
        equipe: L'équipe.
        compte: Compte de la personne.

    Raises:
        ProblemeError: Le compte n'existe pas chez ce client : réponse 404. Il est désactivé :
            réponse 409.
    """
    trouvee = await trouver(auteur.session, equipe)
    # « ouvrir » a réservé les comptes et les équipes du client : personne ne l'ajoute en même
    # temps, et personne ne désactive ce compte.
    if await auteur.session.scalar(_dedans(equipe).where(MembreDeLEquipe.compte_id == compte)):
        return
    actif = await auteur.session.scalar(sa.select(Compte.actif).where(Compte.id == compte))
    if actif is None:
        raise ProblemeError(404, "Ce compte n'existe pas.")
    if not actif:
        raise ProblemeError(409, "Ce compte est désactivé : réactivez-le d'abord.")
    auteur.session.add(MembreDeLEquipe(equipe_id=equipe, compte_id=compte))
    await auteur.session.flush()
    auteur.noter(f"compte {compte} mis dans l'équipe « {trouvee.nom} » ({equipe})")


async def retirer(auteur: Auteur, equipe: UUID, compte: UUID) -> None:
    """Retire une personne d'une équipe. Ne fait rien si elle n'y est pas.

    Args:
        auteur: Personne qui agit.
        equipe: L'équipe.
        compte: Compte de la personne.
    """
    trouvee = await trouver(auteur.session, equipe)
    retire = await auteur.session.scalar(
        sa.delete(MembreDeLEquipe)
        .where(MembreDeLEquipe.equipe_id == equipe, MembreDeLEquipe.compte_id == compte)
        .returning(MembreDeLEquipe.compte_id)
    )
    if retire is not None:
        auteur.noter(f"compte {compte} retiré de l'équipe « {trouvee.nom} » ({equipe})")


async def trouver(session: AsyncSession, equipe: UUID) -> Equipe:
    """Trouve une équipe du client.

    Args:
        session: Session de la base.
        equipe: Identifiant reçu.

    Returns:
        L'équipe.

    Raises:
        ProblemeError: Elle n'existe pas chez ce client : réponse 404.
    """
    trouvee = await session.scalar(sa.select(Equipe).where(Equipe.id == equipe))
    if trouvee is None:
        raise ProblemeError(404, "Cette équipe n'existe pas, ou plus.")
    return trouvee


def _dedans(equipe: UUID) -> sa.Select[UUID]:
    """Écrit la requête des comptes d'une équipe.

    Args:
        equipe: L'équipe.

    Returns:
        La requête, qui rend leurs identifiants.
    """
    return sa.select(MembreDeLEquipe.compte_id).where(MembreDeLEquipe.equipe_id == equipe)


def _par_nom(*conditions: sa.ColumnElement[bool]) -> sa.Select[Compte]:
    """Écrit la requête de comptes rangés comme dans la page « Utilisateurs ».

    Args:
        *conditions: Celles que chaque compte remplit.

    Returns:
        La requête. L'adresse remplace le nom de qui n'en a pas, et départage deux homonymes.
    """
    qui = sa.func.lower(sa.func.coalesce(sa.func.nullif(Compte.nom, ""), Compte.email))
    return sa.select(Compte).where(*conditions).order_by(qui, Compte.email)


async def _nom_libre(session: AsyncSession, nom: str, sauf: UUID | None = None) -> str:
    """Contrôle le nom d'une équipe.

    Args:
        session: Session de la base, qui réserve les droits du client : aucune autre équipe ne
            peut prendre ce nom pendant ce temps.
        nom: Nom saisi.
        sauf: Équipe qui a le droit de porter déjà ce nom.

    Returns:
        Le nom, sans espace autour.

    Raises:
        ChampRefuseError: Une autre équipe le porte : réponse 409.
    """
    nom = nettoyer_le_nom(nom, "Donnez un nom à cette équipe.")
    meme = sa.select(Equipe.id).where(sa.func.lower(Equipe.nom) == sa.func.lower(nom))
    if sauf is not None:
        meme = meme.where(Equipe.id != sauf)
    if await session.scalar(meme) is not None:
        raise ChampRefuseError("nom", "Une autre équipe porte déjà ce nom.", code=409)
    return nom
