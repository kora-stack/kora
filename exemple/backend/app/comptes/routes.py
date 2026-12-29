"""Routes des comptes, décrites dans contrats/comptes.yaml.

Elles lisent la demande, posent ou retirent le cookie, et laissent « connexion » et
« double » décider.
"""

from typing import Annotated, cast
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Request, Response

from app.base.client import DonneesDuClient, SessionDuClient
from app.comptes import cles, connexion, double, oubli, sessions
from app.comptes.acces import (
    LesDroits,
    LesPolitiques,
    Moi,
    SessionFacultative,
    connecte,
    double_exigee,
    nom_du_cookie,
    publique,
)
from app.comptes.modeles import SessionOuverte
from app.comptes.sessions import DUREE_MAXIMALE, Visiteur
from app.comptes.trace import tracer
from app.contrats.comptes import (
    AdresseOubliee,
    CeQuiManque,
    CodeSaisi,
    CodesDeSecours,
    EmploiDuLien,
    Identifiants,
    LienLu,
    LienRecu,
    Navigateur,
    NouveauMotDePasse,
    Oubli,
    Preuve,
    ReglageDuTelephone,
    SessionCourante,
)
from app.courriel import poste
from app.erreurs import ProblemeError
from app.reglages import Reglages
from app.secours.mode import ClientEnSecours, Secours
from app.secret import SecretIllisibleError

routeur = APIRouter()


def _reglages(requete: Request) -> Reglages:
    """Donne à une route les réglages de l'application.

    Args:
        requete: La demande reçue.

    Returns:
        Les réglages.
    """
    return cast("Reglages", requete.app.state.reglages)


def _visiteur(requete: Request) -> Visiteur:
    """Dit d'où vient une demande.

    Args:
        requete: La demande reçue. Derrière le wrapper, le serveur y a déjà mis
            l'adresse du vrai visiteur.

    Returns:
        Le visiteur.
    """
    adresse = requete.client.host if requete.client else "inconnue"
    return Visiteur(adresse=adresse, navigateur=requete.headers.get("user-agent", ""))


LesReglages = Annotated[Reglages, Depends(_reglages)]
LeVisiteur = Annotated[Visiteur, Depends(_visiteur)]


def confier(reponse: Response, jeton: str, reglages: Reglages) -> None:
    """Pose le cookie de session.

    Args:
        reponse: Réponse à compléter.
        jeton: Jeton de la session.
        reglages: Réglages de l'application.
    """
    reponse.set_cookie(
        nom_du_cookie(reglages),
        jeton,
        # La fin réelle est décidée par la base ; celle-ci fait le ménage.
        max_age=int(DUREE_MAXIMALE.total_seconds()),
        path="/",
        secure=reglages.domaine is not None,
        # Aucun script ne peut le lire.
        httponly=True,
        samesite="lax",
    )


@routeur.get("/api/session", operation_id="lireSession", dependencies=[publique()])
async def lire_session(
    donnees: DonneesDuClient,
    ouverte: SessionFacultative,
    reglages: LesReglages,
    politiques: LesPolitiques,
) -> SessionCourante:
    """Dit qui est connecté, et ce qui lui manque pour continuer.

    Args:
        donnees: Base du client, ou sa copie de secours.
        ouverte: Session du navigateur.
        reglages: Réglages de l'application.
        politiques: Droits des clients.

    Returns:
        L'état de la connexion. Ne pas être connecté n'est pas une erreur ici.
    """
    if isinstance(donnees, ClientEnSecours):
        return connexion.decrire_en_secours(ouverte, donnees.politique, reglages)
    if ouverte is None:
        return SessionCourante(manque=CeQuiManque.connexion, compte=None, secours=False)
    return await connexion.decrire(
        donnees,
        ouverte.compte,
        politiques,
        reglages,
        complete=ouverte.complete,
        version=ouverte.version_des_droits,
    )


@routeur.post("/api/session", operation_id="seConnecter", dependencies=[publique()])
async def se_connecter(
    recu: Identifiants,
    session: SessionDuClient,
    reglages: LesReglages,
    politiques: LesPolitiques,
    visiteur: LeVisiteur,
    reponse: Response,
) -> SessionCourante:
    """Connecte avec une adresse e-mail et un mot de passe.

    Args:
        recu: Adresse et mot de passe.
        session: Session de la base.
        reglages: Réglages de l'application.
        politiques: Droits des clients.
        visiteur: D'où vient la demande.
        reponse: Réponse, qui reçoit le cookie.

    Returns:
        L'état de la connexion, qui dit s'il manque encore le code du téléphone.
    """
    compte, jeton = await connexion.par_mot_de_passe(
        session, recu.email, recu.mot_de_passe, visiteur
    )
    confier(reponse, jeton, reglages)
    return await connexion.decrire(
        session, compte, politiques, reglages, complete=compte.secret_du_code is None
    )


@routeur.post("/api/session/code", operation_id="donnerCode", dependencies=[publique()])
async def donner_code(
    recu: CodeSaisi,
    session: SessionDuClient,
    ouverte: SessionFacultative,
    reglages: LesReglages,
    politiques: LesPolitiques,
    visiteur: LeVisiteur,
    reponse: Response,
) -> SessionCourante:
    """Termine la connexion avec un code.

    La route est publique parce que personne n'est encore connecté ; sans session en
    attente du code, elle refuse.

    Args:
        recu: Code du téléphone, ou de secours.
        session: Session de la base.
        ouverte: Session en attente.
        reglages: Réglages de l'application.
        politiques: Droits des clients.
        visiteur: D'où vient la demande.
        reponse: Réponse, qui reçoit le nouveau cookie.

    Returns:
        L'état de la connexion.
    """
    compte, jeton = await connexion.par_code(session, ouverte, recu.code, visiteur, reglages)
    confier(reponse, jeton, reglages)
    return await connexion.decrire(session, compte, politiques, reglages, complete=True)


@routeur.post(
    "/api/session/preuve",
    operation_id="prouverIdentite",
    status_code=204,
    dependencies=[connecte(sans_protection=True)],
)
async def prouver_identite(
    recu: Preuve, session: SessionDuClient, moi: Moi, visiteur: LeVisiteur
) -> None:
    """Vérifie de nouveau le mot de passe, avant un geste sensible.

    Args:
        recu: Mot de passe.
        session: Session de la base.
        moi: Session de la personne.
        visiteur: D'où vient la demande.
    """
    await connexion.prouver(session, moi, recu.mot_de_passe, visiteur)


@routeur.delete(
    "/api/session",
    operation_id="seDeconnecter",
    status_code=204,
    # Même pendant une panne : sur un poste partagé, la personne suivante serait sinon
    # chez la précédente.
    dependencies=[connecte(sans_protection=True, sans_base=True)],
)
async def se_deconnecter(
    requete: Request, donnees: DonneesDuClient, moi: Moi, reglages: LesReglages, reponse: Response
) -> None:
    """Déconnecte ce navigateur.

    Args:
        requete: La demande reçue.
        donnees: Base du client, ou sa copie de secours.
        moi: Session de la personne.
        reglages: Réglages de l'application.
        reponse: Réponse, qui retire le cookie.
    """
    if isinstance(donnees, ClientEnSecours):
        cast("Secours", requete.app.state.secours).fermer(donnees, moi.id)
    else:
        await sessions.fermer(donnees, moi)
        await tracer(donnees, moi.compte, "Déconnexion")
    reponse.delete_cookie(
        nom_du_cookie(reglages), path="/", secure=reglages.domaine is not None, httponly=True
    )
    connexion.noter(moi.compte, "déconnecté")


@routeur.post("/api/liens/lecture", operation_id="lireLien", dependencies=[publique()])
async def lire_lien(recu: LienRecu, session: SessionDuClient) -> LienLu:
    """Dit à quel compte sert un lien, sans l'employer.

    Args:
        recu: Jeton du lien.
        session: Session de la base.

    Returns:
        L'adresse et le nom du compte.
    """
    compte = await connexion.lien_valable(session, recu.jeton)
    return LienLu(email=compte.email, nom=compte.nom)


@routeur.post("/api/liens/emploi", operation_id="employerLien", dependencies=[publique()])
async def employer_lien(
    recu: EmploiDuLien,
    session: SessionDuClient,
    reglages: LesReglages,
    politiques: LesPolitiques,
    visiteur: LeVisiteur,
    reponse: Response,
) -> SessionCourante:
    """Enregistre le mot de passe choisi, et connecte la personne.

    Args:
        recu: Jeton, nom et mot de passe.
        session: Session de la base.
        reglages: Réglages de l'application.
        politiques: Droits des clients.
        visiteur: D'où vient la demande.
        reponse: Réponse, qui reçoit le cookie.

    Returns:
        L'état de la connexion.
    """
    compte, jeton = await connexion.par_lien(
        session, recu.jeton, recu.nom, recu.mot_de_passe, visiteur
    )
    confier(reponse, jeton, reglages)
    return await connexion.decrire(
        session, compte, politiques, reglages, complete=compte.secret_du_code is None
    )


@routeur.get("/api/liens/oubli", operation_id="lireOubli", dependencies=[publique()])
async def lire_oubli(session: SessionDuClient) -> Oubli:
    """Dit si « Mot de passe oublié ? » peut envoyer un lien.

    Args:
        session: Session de la base.

    Returns:
        Vrai si l'application envoie des e-mails. Sinon, la page dit à qui demander.
    """
    return Oubli(par_courriel=poste.est_ouvert(session, bouton=True))


@routeur.post(
    "/api/liens/oubli",
    operation_id="demanderUnLien",
    status_code=204,
    dependencies=[publique()],
)
async def demander_un_lien(
    recu: AdresseOubliee, session: SessionDuClient, visiteur: LeVisiteur
) -> None:
    """Envoie un lien à qui a oublié son mot de passe.

    Args:
        recu: Adresse saisie.
        session: Session de la base.
        visiteur: D'où vient la demande.
    """
    await oubli.demander(session, recu.email, visiteur)


@routeur.get(
    "/api/compte/sessions",
    operation_id="listerSessions",
    dependencies=[connecte(sans_protection=True)],
)
async def lister_sessions(session: SessionDuClient, moi: Moi) -> list[Navigateur]:
    """Liste les navigateurs où la personne est connectée.

    Args:
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        Ses sessions, la plus récente d'abord.
    """
    return [
        Navigateur(
            id=ouverte.id,
            adresse=ouverte.adresse,
            navigateur=ouverte.navigateur,
            cree_le=ouverte.cree_le,
            vue_le=ouverte.vue_le,
            courant=ouverte.id == moi.id,
        )
        for ouverte in await sessions.lister(session, moi.compte_id)
    ]


@routeur.delete(
    "/api/compte/sessions/{session_id}",
    operation_id="fermerSession",
    status_code=204,
    dependencies=[connecte(sans_protection=True)],
)
async def fermer_session(session_id: UUID, session: SessionDuClient, moi: Moi) -> None:
    """Déconnecte un autre navigateur de la même personne.

    Args:
        session_id: Session à fermer.
        session: Session de la base.
        moi: Session de la personne.

    Raises:
        ProblemeError: Cette session n'existe pas, ou elle est à quelqu'un d'autre :
            réponse 404 dans les deux cas.
    """
    # Le compte d'abord, comme partout : deux gestes ne se bloquent pas l'un l'autre.
    await connexion.reserver(session, moi)
    fermee = await session.scalar(
        sa.delete(SessionOuverte)
        .where(SessionOuverte.id == session_id, SessionOuverte.compte_id == moi.compte_id)
        .returning(SessionOuverte.id)
    )
    if fermee is None:
        raise ProblemeError(404, "Cette session n'est plus ouverte.")
    connexion.noter(moi.compte, "une autre session fermée")
    await tracer(session, moi.compte, "Autre navigateur déconnecté")


@routeur.put(
    "/api/compte/mot-de-passe",
    operation_id="changerMotDePasse",
    status_code=204,
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def changer_mot_de_passe(recu: NouveauMotDePasse, session: SessionDuClient, moi: Moi) -> None:
    """Change le mot de passe de la personne.

    Args:
        recu: Nouveau mot de passe.
        session: Session de la base.
        moi: Session de la personne.
    """
    await connexion.changer_mot_de_passe(session, moi, recu.mot_de_passe)


@routeur.post(
    "/api/compte/double-authentification",
    operation_id="preparerDouble",
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def preparer_double(
    session: SessionDuClient, moi: Moi, reglages: LesReglages
) -> ReglageDuTelephone:
    """Donne de quoi régler l'application de codes du téléphone.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        reglages: Réglages de l'application.

    Returns:
        L'image à scanner et le secret. Rien ne change avant un premier code.
    """
    image, secret = await double.preparer(session, await connexion.reserver(session, moi), reglages)
    return ReglageDuTelephone(image=image, secret=secret)


@routeur.post(
    "/api/compte/double-authentification/activation",
    operation_id="activerDouble",
    dependencies=[connecte(sans_protection=True, preuve=True)],
)
async def activer_double(
    recu: CodeSaisi, session: SessionDuClient, moi: Moi, reglages: LesReglages
) -> CodesDeSecours:
    """Active la double authentification, et déconnecte la personne ailleurs.

    La première fois, ses clés d'accès sont retirées : le mot de passe seul suffisait à en ajouter
    une, et celle d'un intrus entrerait encore, sans code. Changer de téléphone n'y touche pas.

    Args:
        recu: Premier code du téléphone.
        session: Session de la base.
        moi: Session de la personne.
        reglages: Réglages de l'application.

    Returns:
        Les codes de secours, montrés cette seule fois.

    Raises:
        ProblemeError: Le code n'est pas bon : réponse 422. Ou le secret de l'application
            a changé depuis que l'image est affichée : réponse 409.
    """
    compte = await connexion.reserver(session, moi)
    premiere_fois = compte.secret_du_code is None
    try:
        codes = await double.activer(session, compte, recu.code, reglages)
    except SecretIllisibleError as erreur:
        raise ProblemeError(
            409, "Cette image ne sert plus. Recommencez l'activation pour en avoir une autre."
        ) from erreur
    if codes is None:
        raise ProblemeError(
            422, "Ce code n'est pas bon. Vérifiez que l'heure du téléphone est juste."
        )
    await sessions.fermer_les_autres(session, moi)
    if premiere_fois and await cles.tout_retirer(session, compte.id):
        connexion.noter(compte, "clés d'accès retirées")
        await tracer(session, compte, "Clés d'accès retirées")
    connexion.noter(moi.compte, "double authentification activée")
    await tracer(session, compte, "Double authentification activée")
    return CodesDeSecours(codes=codes)


@routeur.post(
    "/api/compte/double-authentification/codes",
    operation_id="refaireCodes",
    dependencies=[connecte(preuve=True)],
)
async def refaire_codes(session: SessionDuClient, moi: Moi) -> CodesDeSecours:
    """Remplace les codes de secours.

    Args:
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        Les nouveaux codes, montrés cette seule fois.

    Raises:
        ProblemeError: La double authentification n'est pas active : réponse 409.
    """
    compte = await connexion.reserver(session, moi)
    if compte.secret_du_code is None:
        raise ProblemeError(409, "La double authentification n'est pas active.")
    codes = await double.refaire_les_codes(session, moi.compte_id)
    connexion.noter(moi.compte, "codes de secours refaits")
    await tracer(session, compte, "Codes de secours refaits")
    return CodesDeSecours(codes=codes)


@routeur.delete(
    "/api/compte/double-authentification",
    operation_id="retirerDouble",
    status_code=204,
    dependencies=[connecte(preuve=True)],
)
async def retirer_double(
    session: SessionDuClient, moi: Moi, droits: LesDroits, reglages: LesReglages
) -> None:
    """Retire la double authentification.

    Args:
        session: Session de la base.
        moi: Session de la personne.
        droits: Droits des rôles du client.
        reglages: Réglages de l'application.

    Raises:
        ProblemeError: Le rôle de la personne l'exige : réponse 403.
    """
    if double_exigee(droits, moi.compte, reglages):
        raise ProblemeError(403, "Un de vos rôles exige la double authentification.")
    compte = await connexion.reserver(session, moi)
    await double.retirer(session, compte)
    connexion.noter(moi.compte, "double authentification retirée")
    await tracer(session, compte, "Double authentification retirée")
