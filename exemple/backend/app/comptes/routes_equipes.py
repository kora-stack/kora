"""Routes des équipes, décrites dans contrats/equipes.yaml.

Elles lisent la demande et laissent « equipes » décider.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.base.client import SessionDuClient
from app.base.listes import PAR_PAGE, Nombre, Page, compter_les_pages
from app.comptes import administration, equipes
from app.comptes.acces import LesPolitiques, Moi, droit
from app.comptes.administration import Auteur
from app.comptes.droits import GERER_LES_EQUIPES
from app.comptes.modeles import Compte
from app.contrats.equipes import Equipe, Equipes, EquipeSaisie, Membre, Membres

routeur = APIRouter(prefix="/api/equipes")

LECTURE = [droit(GERER_LES_EQUIPES)]
ECRITURE = [droit(GERER_LES_EQUIPES, preuve=True)]


async def _auteur(session: SessionDuClient, moi: Moi, politiques: LesPolitiques) -> Auteur:
    """Commence un geste sur les équipes.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        politiques: Droits des clients.

    Returns:
        La personne, relue. Les comptes et les équipes du client lui sont réservés.
    """
    return await administration.ouvrir(session, moi, GERER_LES_EQUIPES, politiques)


# « function » : comme SessionDuClient, qui ne vit pas plus longtemps que la route.
LAuteur = Annotated[Auteur, Depends(_auteur, scope="function")]
Recherche = Annotated[str, Query(max_length=200)]


@routeur.get("", operation_id="listerEquipes", dependencies=LECTURE)
async def lister_equipes(
    session: SessionDuClient,
    recherche: Recherche = "",
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> Equipes:
    """Liste les équipes du client.

    Args:
        session: Session de la base.
        recherche: Mots du nom, avec ou sans accents.
        page: Numéro de la page.
        nombre: Nombre d'équipes d'une page.

    Returns:
        La page, et le nombre total d'équipes trouvées.
    """
    total, trouvees = await equipes.lister(session, recherche, nombre, page)
    return Equipes(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            Equipe(id=equipe.id, nom=equipe.nom, membres=membres) for equipe, membres in trouvees
        ],
    )


@routeur.post("", operation_id="creerEquipe", status_code=201, dependencies=ECRITURE)
async def creer_equipe(recu: EquipeSaisie, auteur: LAuteur) -> Equipe:
    """Crée une équipe.

    Args:
        recu: Son nom.
        auteur: Personne qui agit.

    Returns:
        L'équipe, encore vide.
    """
    equipe = await equipes.creer(auteur, recu.nom)
    return Equipe(id=equipe.id, nom=equipe.nom, membres=0)


@routeur.put("/{equipe_id}", operation_id="renommerEquipe", status_code=204, dependencies=ECRITURE)
async def renommer_equipe(equipe_id: UUID, recu: EquipeSaisie, auteur: LAuteur) -> None:
    """Change le nom d'une équipe.

    Args:
        equipe_id: L'équipe.
        recu: Son nouveau nom.
        auteur: Personne qui agit.
    """
    await equipes.renommer(auteur, equipe_id, recu.nom)


@routeur.delete(
    "/{equipe_id}", operation_id="supprimerEquipe", status_code=204, dependencies=ECRITURE
)
async def supprimer_equipe(equipe_id: UUID, auteur: LAuteur) -> None:
    """Supprime une équipe.

    Args:
        equipe_id: L'équipe.
        auteur: Personne qui agit.
    """
    await equipes.supprimer(auteur, equipe_id)


@routeur.get("/{equipe_id}/membres", operation_id="listerLesMembres", dependencies=LECTURE)
async def lister_membres(
    equipe_id: UUID, session: SessionDuClient, page: Page = 1, nombre: Nombre = PAR_PAGE
) -> Membres:
    """Liste les personnes d'une équipe.

    Args:
        equipe_id: L'équipe.
        session: Session de la base.
        page: Numéro de la page.
        nombre: Nombre de personnes d'une page.

    Returns:
        La page, et le nombre total de personnes.
    """
    total, comptes = await equipes.lister_les_membres(session, equipe_id, nombre, page)
    return _membres(total, nombre, comptes)


@routeur.get("/{equipe_id}/candidats", operation_id="chercherCandidats", dependencies=LECTURE)
async def chercher_candidats(
    equipe_id: UUID,
    session: SessionDuClient,
    recherche: Recherche = "",
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> Membres:
    """Cherche des personnes à mettre dans une équipe.

    Args:
        equipe_id: L'équipe.
        session: Session de la base.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents.
        page: Numéro de la page.
        nombre: Nombre de personnes d'une page.

    Returns:
        La page des personnes qui n'y sont pas encore, et leur nombre total.
    """
    total, comptes = await equipes.chercher_des_candidats(
        session, equipe_id, recherche, nombre, page
    )
    return _membres(total, nombre, comptes)


@routeur.put(
    "/{equipe_id}/membres/{compte_id}",
    operation_id="ajouterMembre",
    status_code=204,
    dependencies=ECRITURE,
)
async def ajouter_membre(equipe_id: UUID, compte_id: UUID, auteur: LAuteur) -> None:
    """Met une personne dans une équipe.

    Args:
        equipe_id: L'équipe.
        compte_id: Compte de la personne.
        auteur: Personne qui agit.
    """
    await equipes.ajouter(auteur, equipe_id, compte_id)


@routeur.delete(
    "/{equipe_id}/membres/{compte_id}",
    operation_id="retirerMembre",
    status_code=204,
    dependencies=ECRITURE,
)
async def retirer_membre(equipe_id: UUID, compte_id: UUID, auteur: LAuteur) -> None:
    """Retire une personne d'une équipe.

    Args:
        equipe_id: L'équipe.
        compte_id: Compte de la personne.
        auteur: Personne qui agit.
    """
    await equipes.retirer(auteur, equipe_id, compte_id)


def _membres(total: int, nombre: int, comptes: list[Compte]) -> Membres:
    """Met une page de comptes dans la forme du contrat.

    Args:
        total: Nombre de personnes, toutes pages comprises.
        nombre: Nombre de personnes d'une page.
        comptes: Celles de la page.

    Returns:
        La réponse.
    """
    return Membres(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            Membre(id=compte.id, nom=compte.nom, email=compte.email, actif=compte.actif)
            for compte in comptes
        ],
    )
