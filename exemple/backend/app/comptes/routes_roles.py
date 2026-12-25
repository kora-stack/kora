"""Routes de la gestion des rôles, décrites dans contrats/roles.yaml.

Elles lisent la demande et laissent « roles » décider.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.base.client import SessionDuClient
from app.comptes import administration, roles
from app.comptes.acces import LesDroits, LesPolitiques, Moi, droit
from app.comptes.administration import Auteur
from app.comptes.droits import GERER_LES_ROLES
from app.contrats.roles import DroitDuCatalogue, ModuleDeDroits, RoleCree, RoleDuClient, RoleSaisi
from app.droits.catalogue import Catalogue, catalogue_de
from app.droits.modeles import ROLES

routeur = APIRouter(prefix="/api")


async def _auteur(session: SessionDuClient, moi: Moi, politiques: LesPolitiques) -> Auteur:
    """Commence un geste sur les rôles.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        politiques: Droits des clients.

    Returns:
        La personne, relue. Les comptes et les rôles du client lui sont réservés.
    """
    return await administration.ouvrir(session, moi, GERER_LES_ROLES, politiques)


def _catalogue(requete: Request) -> Catalogue:
    """Donne à une route les droits que les modules déclarent.

    Args:
        requete: La demande reçue.

    Returns:
        Le catalogue.
    """
    return catalogue_de(requete.app)


# « function » : comme SessionDuClient, qui ne vit pas plus longtemps que la route.
LAuteur = Annotated[Auteur, Depends(_auteur, scope="function")]
LeCatalogue = Annotated[Catalogue, Depends(_catalogue)]


@routeur.get("/droits", operation_id="listerDroits", dependencies=[droit(GERER_LES_ROLES)])
async def lister_droits(
    catalogue: LeCatalogue, moi: Moi, droits: LesDroits
) -> list[ModuleDeDroits]:
    """Liste tous les droits de l'application.

    Args:
        catalogue: Droits déclarés par les modules.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Les droits, par module.
    """
    miens = droits.droits(moi.compte.cle_du_role)
    return [
        ModuleDeDroits(
            titre=titre,
            droits=[
                DroitDuCatalogue(
                    nom=declare.nom,
                    phrase=declare.phrase,
                    sensible=declare.sensible,
                    permis=declare.nom in miens,
                )
                for declare in declares
            ],
        )
        for titre, declares in catalogue.modules()
    ]


@routeur.get("/roles", operation_id="listerRoles", dependencies=[droit(GERER_LES_ROLES)])
async def lister_roles(session: SessionDuClient, moi: Moi, droits: LesDroits) -> list[RoleDuClient]:
    """Liste les rôles du client.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Les rôles fournis, puis ceux que le client a créés, par ordre alphabétique.
    """
    nombres = await roles.compter(session)
    auteur = Auteur(session, moi.compte, droits)
    return [
        RoleDuClient(
            cle=cle,
            nom=droits.nom(cle),
            fourni=cle in ROLES,
            droits=sorted(droits.droits(cle)),
            comptes=nombres.get(cle, 0),
            modifiable=cle not in ROLES and auteur.domine(cle),
        )
        for cle in droits.cles()
    ]


@routeur.post(
    "/roles",
    operation_id="creerRole",
    status_code=201,
    dependencies=[droit(GERER_LES_ROLES, preuve=True)],
)
async def creer_role(recu: RoleSaisi, catalogue: LeCatalogue, auteur: LAuteur) -> RoleCree:
    """Crée un rôle.

    Args:
        recu: Son nom et ses droits.
        catalogue: Droits déclarés par les modules.
        auteur: Personne qui agit.

    Returns:
        La clé du rôle.
    """
    return RoleCree(cle=await roles.creer(auteur, catalogue, recu.nom, recu.droits))


@routeur.put(
    "/roles/{cle}",
    operation_id="modifierRole",
    status_code=204,
    dependencies=[droit(GERER_LES_ROLES, preuve=True)],
)
async def modifier_role(cle: str, recu: RoleSaisi, catalogue: LeCatalogue, auteur: LAuteur) -> None:
    """Change le nom et les droits d'un rôle.

    Args:
        cle: Clé du rôle.
        recu: Son nom et tous ses droits.
        catalogue: Droits déclarés par les modules.
        auteur: Personne qui agit.
    """
    await roles.modifier(auteur, catalogue, cle, recu.nom, recu.droits)


@routeur.delete(
    "/roles/{cle}",
    operation_id="supprimerRole",
    status_code=204,
    dependencies=[droit(GERER_LES_ROLES, preuve=True)],
)
async def supprimer_role(cle: str, auteur: LAuteur) -> None:
    """Supprime un rôle que personne n'a.

    Args:
        cle: Clé du rôle.
        auteur: Personne qui agit.
    """
    await roles.supprimer(auteur, cle)
