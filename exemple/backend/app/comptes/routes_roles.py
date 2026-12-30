"""Routes de la gestion des rôles, décrites dans contrats/roles.yaml.

Elles lisent la demande et laissent « roles » décider.
"""

from collections.abc import Mapping
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request

from app.base.client import SessionDuClient
from app.base.portees import TOUTES, Limites, Portee
from app.comptes import administration, roles
from app.comptes.acces import LesDroits, LesPolitiques, Moi, droit
from app.comptes.administration import Auteur
from app.comptes.departs import comparer_les_roles
from app.comptes.droits import GERER_LES_ROLES
from app.comptes.suivi import lire_le_suivi, montrer_les_limites
from app.contrats.commun import Limite
from app.contrats.roles import (
    DroitDuCatalogue,
    DroitPerdu,
    ModuleDeDroits,
    Reste,
    RoleCree,
    RoleDuClient,
    RoleModifie,
    RolePropose,
    RoleSaisi,
    VersionDuRole,
)
from app.contrats.roles import Portee as PorteeDuDroit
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


def _de_depart(requete: Request) -> Mapping[str, Limites]:
    """Donne à une route les rôles que l'application donne au départ.

    Args:
        requete: La demande reçue.

    Returns:
        Les droits de chacun, par nom.
    """
    return cast("Mapping[str, Limites]", requete.app.state.roles_de_depart)


# « function » : comme SessionDuClient, qui ne vit pas plus longtemps que la route.
LAuteur = Annotated[Auteur, Depends(_auteur, scope="function")]
LeCatalogue = Annotated[Catalogue, Depends(_catalogue)]
DeDepart = Annotated[Mapping[str, Limites], Depends(_de_depart)]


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
    miens = droits.portees(moi.compte.roles)
    return [
        ModuleDeDroits(
            titre=titre,
            droits=[
                DroitDuCatalogue(
                    nom=declare.nom,
                    phrase=declare.phrase,
                    sensible=declare.sensible,
                    permis=declare.nom in miens,
                    portee=PorteeDuDroit(
                        miens.get(declare.nom, TOUTES) if declare.portee else "fixe"
                    ),
                )
                for declare in declares
            ],
        )
        for titre, declares in catalogue.modules()
    ]


@routeur.get("/roles", operation_id="listerRoles", dependencies=[droit(GERER_LES_ROLES)])
async def lister_roles(
    session: SessionDuClient,
    moi: Moi,
    droits: LesDroits,
    catalogue: LeCatalogue,
    de_depart: DeDepart,
) -> list[RoleDuClient]:
    """Liste les rôles du client.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.
        catalogue: Droits déclarés par les modules.
        de_depart: Les rôles que l'application donne au départ.

    Returns:
        Les rôles fournis, puis ceux que le client a créés, par ordre alphabétique.
    """
    nombres = await roles.compter(session)
    versions = {role.cle: role.version for role in droits.crees}
    proposes = {
        str(role_id): RolePropose(
            droits=sorted(propose.droits),
            limites=montrer_les_limites(propose.droits),
            nouveau=propose.nouveau,
        )
        for role_id, propose in (await comparer_les_roles(session, catalogue, de_depart)).items()
    }
    auteur = Auteur(session, moi.compte, droits)
    return [
        RoleDuClient(
            cle=cle,
            nom=droits.nom(cle),
            fourni=cle in ROLES,
            droits=sorted(droits.droits([cle])),
            limites=montrer_les_limites(droits.limites([cle])),
            comptes=nombres.get(cle, 0),
            modifiable=cle not in ROLES and auteur.domine([cle]),
            version=versions.get(cle, 0),
            # Qui ne peut pas le modifier n'a rien à choisir, et n'apprend pas ses droits d'ici.
            propose=proposes.get(cle) if auteur.domine([cle]) else None,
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
    return RoleCree(
        cle=await roles.creer(auteur, catalogue, recu.nom, recu.droits, _lire(recu.limites))
    )


@routeur.put(
    "/roles/{cle}",
    operation_id="modifierRole",
    status_code=204,
    dependencies=[droit(GERER_LES_ROLES, preuve=True)],
)
async def modifier_role(
    cle: str, recu: RoleModifie, catalogue: LeCatalogue, auteur: LAuteur
) -> None:
    """Change le nom et les droits d'un rôle.

    Args:
        cle: Clé du rôle.
        recu: Son nom, tous ses droits, et la version que la page montrait.
        catalogue: Droits déclarés par les modules.
        auteur: Personne qui agit.
    """
    limites = _lire(recu.limites)
    await roles.modifier(
        auteur, catalogue, cle, recu.nom, recu.droits, limites, version=recu.version
    )


@routeur.post(
    "/roles/{cle}/apercu", operation_id="prevoirRole", dependencies=[droit(GERER_LES_ROLES)]
)
async def prevoir_role(
    cle: str,
    recu: RoleSaisi,
    catalogue: LeCatalogue,
    session: SessionDuClient,
    moi: Moi,
    droits: LesDroits,
) -> list[DroitPerdu]:
    """Dit qui perdrait un droit si le rôle changeait ainsi.

    Args:
        cle: Clé du rôle.
        recu: Son nom et tous ses droits.
        catalogue: Droits déclarés par les modules.
        session: Session de la base. Rien n'est réservé : personne n'attend un aperçu.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Les droits perdus.
    """
    auteur = Auteur(session, moi.compte, droits)
    limites = _lire(recu.limites)
    return [
        DroitPerdu(
            phrase=catalogue[perte.droit].phrase,
            reste=Reste(perte.reste or "rien"),
            noms=perte.noms,
            nombre=perte.nombre,
            moi=perte.moi,
            administrateurs_seuls=perte.administrateurs_seuls,
        )
        for perte in await roles.prevoir(auteur, catalogue, cle, recu.nom, recu.droits, limites)
    ]


@routeur.get(
    "/roles/{cle}/versions", operation_id="listerLesVersions", dependencies=[droit(GERER_LES_ROLES)]
)
async def lister_versions(
    cle: str, session: SessionDuClient, moi: Moi, droits: LesDroits
) -> list[VersionDuRole]:
    """Donne les dernières versions d'un rôle.

    Args:
        cle: Clé du rôle.
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Les versions, la plus récente d'abord.
    """
    lues = await roles.lister_les_versions(Auteur(session, moi.compte, droits), cle)
    suivis = await lire_le_suivi(session, lues)
    return [
        VersionDuRole(
            numero=version.numero,
            nom=version.nom,
            droits=version.droits,
            limites=montrer_les_limites(version.limites),
            le=suivi.ajoute_le,
            auteur=suivi.ajoute_par,
        )
        for version, suivi in zip(lues, suivis, strict=True)
    ]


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


def _lire(limites: list[Limite] | None) -> dict[str, Portee] | None:
    """Lit les limites reçues.

    Args:
        limites: Les limites, dans la forme du contrat.

    Returns:
        La portée de chaque droit limité, ou None si la demande n'en dit rien.
    """
    if limites is None:
        return None
    return {limite.droit: limite.portee.value for limite in limites}
