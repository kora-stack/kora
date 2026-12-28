"""Routes de la gestion des utilisateurs, décrites dans contrats/utilisateurs.yaml.

Elles lisent la demande et laissent « administration » décider.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.base.client import SessionDuClient
from app.base.listes import PAR_PAGE, Nombre, Page, compter_les_pages
from app.comptes import administration, limites
from app.comptes.acces import LesDroits, LesPolitiques, Moi, droit
from app.comptes.administration import Auteur, LienCree
from app.comptes.droits import GERER_LES_COMPTES
from app.comptes.modeles import Compte
from app.contrats.utilisateurs import (
    Activation,
    ChangementDeRoles,
    EtatDuCompte,
    Invitation,
    LienAEnvoyer,
    RoleADonner,
    Utilisateur,
    Utilisateurs,
)

routeur = APIRouter(prefix="/api/utilisateurs")


async def _auteur(session: SessionDuClient, moi: Moi, politiques: LesPolitiques) -> Auteur:
    """Commence un geste sur les comptes.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        politiques: Droits des clients.

    Returns:
        La personne, relue. Les comptes et les rôles du client lui sont réservés.
    """
    return await administration.ouvrir(session, moi, GERER_LES_COMPTES, politiques)


# « function » : comme SessionDuClient, qui ne vit pas plus longtemps que la route.
LAuteur = Annotated[Auteur, Depends(_auteur, scope="function")]


@routeur.get("", operation_id="listerUtilisateurs", dependencies=[droit(GERER_LES_COMPTES)])
async def lister_utilisateurs(
    session: SessionDuClient,
    moi: Moi,
    droits: LesDroits,
    politiques: LesPolitiques,
    recherche: Annotated[str, Query(max_length=200)] = "",
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> Utilisateurs:
    """Liste les utilisateurs du client.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.
        politiques: Droits des clients.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents.
        page: Numéro de la page.
        nombre: Nombre de personnes d'une page.

    Returns:
        La page, et le nombre total de personnes trouvées.
    """
    total, comptes = await administration.lister(session, recherche, nombre, page)
    if not {role for compte in comptes for role in compte.roles} <= set(droits.cles()):
        # Un collègue vient de créer un rôle et de le donner.
        droits = await politiques.lire(session, moi.tenant_id)
    bloques = await limites.bloques(session, [compte.email for compte in comptes])
    auteur = Auteur(session, moi.compte, droits)
    return Utilisateurs(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            Utilisateur(
                id=compte.id,
                email=compte.email,
                nom=compte.nom,
                roles=[RoleADonner(cle=cle, nom=droits.nom(cle)) for cle in compte.roles],
                etat=_etat(compte, bloque=compte.email in bloques),
                double_active=compte.secret_du_code is not None,
                moi=compte.id == moi.compte_id,
                modifiable=auteur.domine(compte.roles),
            )
            for compte in comptes
        ],
    )


def _etat(compte: Compte, *, bloque: bool) -> EtatDuCompte:
    """Résume l'état d'un compte en un mot.

    Args:
        compte: Le compte.
        bloque: Vrai si trop d'échecs l'ont bloqué.

    Returns:
        Ce qui compte le plus pour qui le gère.
    """
    if not compte.actif:
        return EtatDuCompte.desactive
    if compte.mot_de_passe is None:
        return EtatDuCompte.invite
    return EtatDuCompte.bloque if bloque else EtatDuCompte.actif


@routeur.get(
    "/roles", operation_id="listerLesRolesADonner", dependencies=[droit(GERER_LES_COMPTES)]
)
async def lister_roles_a_donner(
    session: SessionDuClient, moi: Moi, droits: LesDroits
) -> list[RoleADonner]:
    """Liste les rôles que la personne peut donner.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Ceux qui ne donnent aucun droit qui lui manque.
    """
    auteur = Auteur(session, moi.compte, droits)
    return [
        RoleADonner(cle=cle, nom=droits.nom(cle)) for cle in droits.cles() if auteur.domine([cle])
    ]


@routeur.post(
    "",
    operation_id="inviterUtilisateur",
    status_code=201,
    dependencies=[droit(GERER_LES_COMPTES, preuve=True)],
)
async def inviter_utilisateur(recu: Invitation, auteur: LAuteur) -> LienAEnvoyer:
    """Invite une personne.

    Args:
        recu: Son adresse et ses rôles.
        auteur: Personne qui invite.

    Returns:
        Le lien à lui envoyer.
    """
    return _a_envoyer(await administration.inviter(auteur, recu.email, recu.roles))


@routeur.put(
    "/{compte_id}/roles",
    operation_id="changerRoles",
    status_code=204,
    dependencies=[droit(GERER_LES_COMPTES, preuve=True)],
)
async def changer_roles(compte_id: UUID, recu: ChangementDeRoles, auteur: LAuteur) -> None:
    """Change les rôles d'une personne.

    Args:
        compte_id: Compte visé.
        recu: Tous ses rôles, et ceux que la page montrait.
        auteur: Personne qui agit.
    """
    await administration.changer_les_roles(auteur, compte_id, recu.roles, recu.avant)


@routeur.put(
    "/{compte_id}/actif",
    operation_id="activerUtilisateur",
    status_code=204,
    dependencies=[droit(GERER_LES_COMPTES, preuve=True)],
)
async def activer_utilisateur(compte_id: UUID, recu: Activation, auteur: LAuteur) -> None:
    """Désactive un compte, ou le réactive.

    Args:
        compte_id: Compte visé.
        recu: Ce qu'il doit devenir.
        auteur: Personne qui agit.
    """
    await administration.activer(auteur, compte_id, actif=recu.actif)


@routeur.post(
    "/{compte_id}/lien",
    operation_id="refaireLien",
    status_code=201,
    dependencies=[droit(GERER_LES_COMPTES, preuve=True)],
)
async def refaire_lien(compte_id: UUID, auteur: LAuteur) -> LienAEnvoyer:
    """Donne un nouveau lien à une personne.

    Args:
        compte_id: Compte visé.
        auteur: Personne qui agit.

    Returns:
        Le lien à lui envoyer.
    """
    return _a_envoyer(await administration.refaire_le_lien(auteur, compte_id))


@routeur.post(
    "/{compte_id}/depannage",
    operation_id="depannerUtilisateur",
    status_code=201,
    dependencies=[droit(GERER_LES_COMPTES, preuve=True)],
)
async def depanner_utilisateur(compte_id: UUID, auteur: LAuteur) -> LienAEnvoyer:
    """Rend l'accès à une personne qui a perdu son téléphone.

    Args:
        compte_id: Compte visé.
        auteur: Personne qui agit.

    Returns:
        Le lien à lui envoyer.
    """
    return _a_envoyer(await administration.depanner(auteur, compte_id))


def _a_envoyer(lien: LienCree) -> LienAEnvoyer:
    """Met un lien dans la forme du contrat.

    Args:
        lien: Le lien.

    Returns:
        La réponse.
    """
    return LienAEnvoyer(
        email=lien.compte.email,
        chemin=lien.chemin,
        expire_le=lien.expire_le,
        envoye=lien.envoye,
    )
