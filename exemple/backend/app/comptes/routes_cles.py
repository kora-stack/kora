"""Routes des clés d'accès, décrites dans contrats/cles_d_acces.yaml.

Elles lisent la demande et posent le cookie ; « cles » vérifie, « connexion » décide.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.base.client import SessionDuClient, domaine_demande
from app.comptes import cles, connexion
from app.comptes.acces import LesPolitiques, Moi, connecte, publique
from app.comptes.cles import Lieu, Usage
from app.comptes.modeles import Cle
from app.comptes.routes import LesReglages, LeVisiteur, confier
from app.comptes.trace import tracer
from app.contrats.cles_d_acces import (
    CleACreer,
    CleDAcces,
    CreationDeCle,
    DefiASigner,
    SignatureDeCle,
)
from app.contrats.comptes import SessionCourante
from app.erreurs import ProblemeError
from app.securite import vient_de_l_application

routeur = APIRouter()


def _domaine(requete: Request, reglages: LesReglages) -> str:
    """Donne à une route le nom du serveur visité.

    Args:
        requete: La demande reçue.
        reglages: Réglages de l'application.

    Returns:
        Le nom, sans port.

    Raises:
        ProblemeError: L'application est ouverte par une adresse IP : réponse 409.
    """
    domaine = domaine_demande(requete.headers, reglages)
    if domaine is None:
        raise ProblemeError(
            409,
            "Les clés d'accès demandent une adresse avec un nom, comme « clinique.exemple.ci ». "
            "Cette page est ouverte par une adresse IP.",
        )
    return domaine


LeDomaine = Annotated[str, Depends(_domaine)]


def _lieu(requete: Request, reglages: LesReglages, domaine: LeDomaine) -> Lieu:
    """Dit à une route où se trouve une personne qui se connecte.

    Args:
        requete: La demande reçue.
        reglages: Réglages de l'application.
        domaine: Nom du serveur visité.

    Returns:
        Le lieu, pour une connexion. « _de_ma_session » en fait celui d'un autre usage.
    """
    entetes = dict(requete.headers)

    def est_ici(origine: object) -> bool:
        """Compare l'adresse signée par le navigateur à l'adresse visitée.

        Args:
            origine: Adresse de la page, comme « https://acme.exemple.ci ». Lue dans du JSON venu
                d'ailleurs, elle peut être autre chose qu'un texte.

        Returns:
            Vrai si c'est la même.
        """
        return isinstance(origine, str) and vient_de_l_application(
            {**entetes, "origin": origine}, requete.url.scheme, reglages
        )

    return Lieu(domaine=domaine, est_ici=est_ici, usage=Usage.CONNEXION)


LeLieu = Annotated[Lieu, Depends(_lieu)]


def _de_ma_session(lieu: Lieu, moi: Moi, usage: Usage) -> Lieu:
    """Réserve un défi à une session et à un usage.

    Args:
        lieu: Où est la personne.
        moi: Sa session.
        usage: Ce qu'elle fait.

    Returns:
        Le lieu à donner à « cles ».
    """
    return Lieu(lieu.domaine, lieu.est_ici, usage, moi.id.bytes)


@routeur.get("/api/session/cle", operation_id="demanderUnDefi", dependencies=[publique()])
async def demander_un_defi(
    session: SessionDuClient, lieu: LeLieu, reglages: LesReglages
) -> DefiASigner:
    """Donne un défi à qui veut se connecter.

    Args:
        session: Session de la base. Rien n'y est écrit.
        lieu: Où est la personne.
        reglages: Réglages de l'application.

    Returns:
        Le défi.
    """
    return await cles.inviter_a_signer(session, lieu, reglages)


@routeur.post("/api/session/cle", operation_id="seConnecterAvecUneCle", dependencies=[publique()])
async def se_connecter_avec_une_cle(
    recue: SignatureDeCle,
    session: SessionDuClient,
    lieu: LeLieu,
    reglages: LesReglages,
    politiques: LesPolitiques,
    visiteur: LeVisiteur,
    reponse: Response,
) -> SessionCourante:
    """Connecte avec une clé d'accès.

    Args:
        recue: Ce que l'appareil a signé.
        session: Session de la base.
        lieu: Où est la personne.
        reglages: Réglages de l'application.
        politiques: Droits des clients.
        visiteur: D'où vient la demande.
        reponse: Réponse, qui reçoit le cookie.

    Returns:
        L'état de la connexion.
    """
    compte, jeton = await connexion.par_cle(session, recue, lieu, visiteur, reglages)
    confier(reponse, jeton, reglages)
    return await connexion.decrire(session, compte, politiques, reglages, complete=True)


@routeur.get(
    "/api/session/preuve/cle",
    operation_id="demanderUnDefiDePreuve",
    dependencies=[connecte(sans_protection=True)],
)
async def demander_un_defi_de_preuve(
    session: SessionDuClient, moi: Moi, lieu: LeLieu, reglages: LesReglages
) -> DefiASigner:
    """Donne un défi à une personne connectée, avant un geste sensible.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        lieu: Où elle est.
        reglages: Réglages de l'application.

    Returns:
        Le défi, et les clés qui conviennent.
    """
    lieu = _de_ma_session(lieu, moi, Usage.PREUVE)
    return await cles.inviter_a_signer(session, lieu, reglages, moi.compte_id)


@routeur.post(
    "/api/session/preuve/cle",
    operation_id="prouverAvecUneCle",
    status_code=204,
    dependencies=[connecte(sans_protection=True)],
)
async def prouver_avec_une_cle(
    recue: SignatureDeCle, session: SessionDuClient, moi: Moi, lieu: LeLieu, reglages: LesReglages
) -> None:
    """Remplace le mot de passe redonné avant un geste sensible.

    Args:
        recue: Ce que l'appareil a signé.
        session: Session de la base.
        moi: Session de la personne.
        lieu: Où elle est.
        reglages: Réglages de l'application.
    """
    lieu = _de_ma_session(lieu, moi, Usage.PREUVE)
    await connexion.prouver_par_cle(session, moi, recue, lieu, reglages)


@routeur.get(
    "/api/compte/cles",
    operation_id="listerLesClesDAcces",
    dependencies=[connecte(sans_protection=True)],
)
async def lister_cles(
    requete: Request, session: SessionDuClient, moi: Moi, reglages: LesReglages
) -> list[CleDAcces]:
    """Liste les clés de la personne.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Session de la personne.
        reglages: Réglages de l'application.

    Returns:
        Ses clés, même celles d'une ancienne adresse.
    """
    # Sans « LeDomaine » : par une adresse IP, la liste se lit quand même.
    domaine = domaine_demande(requete.headers, reglages)
    return [_montrer(sienne, domaine) for sienne in await cles.lister(session, moi.compte_id)]


@routeur.post(
    "/api/compte/cles/defi",
    operation_id="preparerCleDAcces",
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def preparer_cle(
    session: SessionDuClient, moi: Moi, lieu: LeLieu, reglages: LesReglages
) -> CleACreer:
    """Donne à l'appareil de quoi créer une clé.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        lieu: Où elle est.
        reglages: Réglages de l'application.

    Returns:
        Ce que l'appareil doit savoir.
    """
    lieu = _de_ma_session(lieu, moi, Usage.AJOUT)
    return await cles.preparer(session, moi.compte, lieu, reglages)


@routeur.post(
    "/api/compte/cles",
    operation_id="ajouterCleDAcces",
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def ajouter_cle(
    recue: CreationDeCle, session: SessionDuClient, moi: Moi, lieu: LeLieu, reglages: LesReglages
) -> CleDAcces:
    """Enregistre la clé que l'appareil vient de créer.

    Args:
        recue: Ce que l'appareil a répondu.
        session: Session de la base.
        moi: Session de la personne.
        lieu: Où elle est.
        reglages: Réglages de l'application.

    Returns:
        La clé.

    Raises:
        ChampRefuseError: Le nom est vide.
    """
    connexion.exiger_du_texte("nom", recue.nom)
    recue.nom = recue.nom.strip()
    if not recue.nom:
        raise connexion.ChampRefuseError("nom", "Donnez un nom à cette clé.")
    compte = await connexion.reserver(session, moi)
    lieu = _de_ma_session(lieu, moi, Usage.AJOUT)
    ajoutee = await cles.ajouter(session, compte, recue, lieu, reglages)
    connexion.noter(compte, "clé d'accès ajoutée")
    await tracer(session, compte, f"Clé d'accès ajoutée : {ajoutee.nom}")
    return _montrer(ajoutee, lieu.domaine)


@routeur.delete(
    "/api/compte/cles/{cle_id}",
    operation_id="retirerCleDAcces",
    status_code=204,
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def retirer_cle(cle_id: UUID, session: SessionDuClient, moi: Moi) -> None:
    """Retire une clé de la personne.

    Args:
        cle_id: Clé à retirer.
        session: Session de la base.
        moi: Session de la personne.

    Raises:
        ProblemeError: Cette clé n'existe pas, ou elle est à quelqu'un d'autre : réponse 404 dans
            les deux cas.
    """
    compte = await connexion.reserver(session, moi)
    nom = await cles.retirer(session, compte.id, cle_id)
    if nom is None:
        raise ProblemeError(404, "Cette clé d'accès est déjà retirée.")
    connexion.noter(compte, "clé d'accès retirée")
    await tracer(session, compte, f"Clé d'accès retirée : {nom}")


def _montrer(sienne: Cle, domaine: str | None) -> CleDAcces:
    """Présente une clé.

    Args:
        sienne: La clé.
        domaine: Nom du serveur visité, ou None pour une adresse IP.

    Returns:
        La clé telle que la page la montre. Son numéro n'y est pas.
    """
    return CleDAcces(
        id=sienne.id,
        nom=sienne.nom,
        domaine=sienne.domaine,
        ici=sienne.domaine == domaine,
        cree_le=sienne.cree_le,
        employee_le=sienne.employee_le,
    )
