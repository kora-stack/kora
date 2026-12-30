"""Parcours de connexion : mot de passe, code du téléphone, clé d'accès, lien.

Les routes (« routes ») lisent la demande et posent le cookie ; tout ce qui décide
est ici.

Un calcul de mot de passe est lent. La session de la base est toujours validée juste
avant, pour rendre sa connexion : sinon, quelques connexions en même temps
priveraient les autres pages de la base.

Pendant ce calcul, le compte peut changer : autre mot de passe, double authentification
activée, compte désactivé. Il est donc relu et réservé après, avant de décider. Sans
cela, une connexion commencée avec l'ancien mot de passe survivrait à son changement.
"""

import logging
import unicodedata
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.connexion import agir_pour
from app.comptes import cles, double, liens, limites, motdepasse, sessions
from app.comptes.acces import CONNEXION, double_exigee
from app.comptes.modeles import Compte, SessionOuverte, normaliser_email
from app.comptes.sessions import Visiteur
from app.comptes.suivi import montrer_les_limites
from app.comptes.trace import tracer
from app.contrats.cles_d_acces import SignatureDeCle
from app.contrats.commun import ErreurDeChamp
from app.contrats.comptes import CeQuiManque, MonCompte, SessionCourante
from app.droits.politique import Politique, Politiques
from app.erreurs import ProblemeError
from app.installable.choix import CHOIX
from app.reglages import Reglages
from app.secret import SecretIllisibleError

journal = logging.getLogger("app")


class ChampRefuseError(ProblemeError):
    """Un champ ne convient pas : réponse 422, comme FastAPI le ferait d'après le contrat."""

    def __init__(self, champ: str, raison: str, *, code: int = 422, place: str = "body") -> None:
        """Prépare le refus.

        Args:
            champ: Nom du champ dans la demande.
            raison: Ce qui ne va pas, pour la personne.
            code: 409 si la valeur est bonne, mais déjà prise.
            place: « query » si le champ est dans l'adresse.
        """
        super().__init__(
            code, raison, erreurs=[ErreurDeChamp(champ=f"{place}.{champ}", message=raison)]
        )


class SessionFermeeError(ProblemeError):
    """La session s'est fermée pendant la demande : réponse 401, qui mène à la connexion."""

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(401, "Votre connexion a été fermée. Reconnectez-vous.", genre=CONNEXION)


class LienPerduError(ProblemeError):
    """Un lien ne sert plus : réponse 404, la même quelle que soit la raison."""

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(
            404,
            "Ce lien n'est plus valable : il a déjà servi, il a plus de 24 heures, ou un autre "
            "l'a remplacé. Pour en avoir un nouveau, ouvrez la page de connexion, puis « Mot de "
            "passe oublié ? ».",
        )


async def reserver(session: AsyncSession, moi: SessionOuverte) -> Compte:
    """Relit le compte d'une session et le garde pour soi jusqu'à la fin de la demande.

    À appeler avant de modifier un compte, ou de décider d'après ce qu'il contient. Deux
    gestes simultanés sur le même compte passent ainsi l'un après l'autre.

    Args:
        session: Session de la base. Ce qu'elle a déjà écrit est validé : garder une autre
            ligne en attendant celle-ci pourrait bloquer deux demandes l'une par l'autre.
        moi: Session de la personne, complète ou en attente du code. Son « compte » est
            mis à jour.

    Returns:
        Le compte.

    Raises:
        SessionFermeeError: La session a été fermée entre-temps, ou le compte désactivé.
    """
    await session.commit()
    return await garder(session, moi)


async def garder(session: AsyncSession, moi: SessionOuverte) -> Compte:
    """Fait comme « reserver », sans valider ce que la session a déjà écrit ou réservé.

    À n'employer que si la demande n'a encore réservé aucun compte.

    Args:
        session: Session de la base.
        moi: Session de la personne.

    Returns:
        Le compte.

    Raises:
        SessionFermeeError: La session a été fermée entre-temps, ou le compte désactivé.
    """
    compte = await _relire(session, moi.compte_id)
    encore = await session.scalar(
        sa.select(SessionOuverte.id).where(SessionOuverte.id == moi.id).with_for_update()
    )
    if compte is None or encore is None:
        raise SessionFermeeError
    return compte


async def decrire(
    session: AsyncSession,
    compte: Compte,
    politiques: Politiques,
    reglages: Reglages,
    *,
    complete: bool,
    version: int | None = None,
) -> SessionCourante:
    """Dit à la page où en est la connexion.

    Args:
        session: Session de la base.
        compte: Compte qui se connecte.
        politiques: Droits des clients.
        reglages: Réglages de l'application.
        complete: Faux si le code du téléphone est encore attendu.
        version: Numéro des droits lu avec la session, s'il est connu : il évite de
            relire les rôles.

    Returns:
        L'état à rendre. Le compte n'y est pas tant que la connexion est incomplète :
        qui n'a que le mot de passe n'apprend rien de plus.
    """
    if not complete:
        return sans_compte(CeQuiManque.code)
    if version is None:
        droits = await politiques.lire(session, compte.tenant_id)
    else:
        droits = await politiques.du_client(session, compte.tenant_id, version)
    return _presenter(
        compte, droits, reglages, codes=await double.codes_restants(session, compte.id)
    )


def sans_compte(manque: CeQuiManque, *, secours: bool = False) -> SessionCourante:
    """Décrit une session où personne n'est encore connecté.

    Args:
        manque: Ce qui manque pour l'être.
        secours: Vrai si la base est arrêtée.

    Returns:
        L'état à rendre.
    """
    return SessionCourante(
        manque=manque, compte=None, secours=secours, telephone=CHOIX.pour_la_page()
    )


def decrire_en_secours(
    ouverte: SessionOuverte | None, droits: Politique, reglages: Reglages
) -> SessionCourante:
    """Fait comme « decrire » pendant une panne, d'après la copie de secours.

    Args:
        ouverte: Session du navigateur, ou None si la copie ne la connaît pas.
        droits: Droits de la copie.
        reglages: Réglages de l'application.

    Returns:
        L'état à rendre, qui dit à la page que la base manque.
    """
    if ouverte is None:
        return sans_compte(CeQuiManque.connexion, secours=True)
    return _presenter(ouverte.compte, droits, reglages, codes=None)


def _presenter(
    compte: Compte, droits: Politique, reglages: Reglages, *, codes: int | None
) -> SessionCourante:
    """Présente une personne connectée.

    Args:
        compte: Son compte.
        droits: Droits des rôles de son client.
        reglages: Réglages de l'application.
        codes: Codes de secours qui lui restent, ou None pendant une panne.

    Returns:
        L'état à rendre.
    """
    exigee, active = double_exigee(droits, compte, reglages), compte.double_active
    return SessionCourante(
        manque=CeQuiManque.protection if exigee and not active else CeQuiManque.rien,
        compte=MonCompte(
            id=compte.id,
            email=compte.email,
            nom=compte.nom,
            roles=[droits.nom(role) for role in compte.roles],
            droits=sorted(droits.droits(compte.roles)),
            limites=montrer_les_limites(droits.limites(compte.roles)),
            double_active=active,
            double_obligatoire=exigee,
            codes_restants=codes,
        ),
        secours=codes is None,
        telephone=CHOIX.pour_la_page(),
    )


async def par_mot_de_passe(
    session: AsyncSession, email: str, mot_de_passe: str, visiteur: Visiteur
) -> tuple[Compte, str]:
    """Connecte une personne avec son mot de passe.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        email: Adresse saisie.
        mot_de_passe: Mot de passe saisi.
        visiteur: D'où vient la demande.

    Returns:
        Le compte, et le jeton de la session. Elle attend le code du téléphone si la
        double authentification est active.

    Raises:
        ProblemeError: Le compte est inconnu, désactivé, sans mot de passe, ou le mot
            de passe est faux : même réponse, après le même temps.
        TropDEssaisError: Trop d'essais ratés.
    """
    exiger_du_texte("email", email)
    compte = await session.scalar(
        sa.select(Compte).where(Compte.email == normaliser_email(email), Compte.actif)
    )
    await _compter(session, compte, email, visiteur)
    verifiee = compte.mot_de_passe if compte else None
    correct = await motdepasse.convient(verifiee, mot_de_passe)
    if compte is not None and correct:
        compte = await _relire(session, compte.id)
        correct = compte is not None and compte.mot_de_passe == verifiee
    if compte is None or not correct:
        # L'adresse e-mail saisie n'est pas écrite : c'est parfois un mot de passe.
        journal.warning(
            "✗ Connexion refusée : compte %s, depuis %s",
            compte.id if compte else "inconnu",
            visiteur.adresse,
        )
        raise ProblemeError(401, "Adresse e-mail ou mot de passe incorrect.")
    complete = compte.secret_du_code is None
    jeton = await sessions.ouvrir(session, compte, visiteur, complete=complete)
    if complete:
        await limites.reussir(session, email, visiteur.adresse)
        noter(compte, f"connecté depuis {visiteur.adresse}")
        await agir_pour(session, compte.id)
        await tracer(session, compte, "Connexion")
    else:
        await limites.annuler(session, email, visiteur.adresse)
    return compte, jeton


async def par_code(
    session: AsyncSession,
    attente: SessionOuverte | None,
    code: str,
    visiteur: Visiteur,
    reglages: Reglages,
) -> tuple[Compte, str]:
    """Termine une connexion avec le code du téléphone, ou un code de secours.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        attente: Session du navigateur, après le mot de passe.
        code: Code saisi.
        visiteur: D'où vient la demande.
        reglages: Réglages de l'application.

    Returns:
        Le compte, et le nouveau jeton de la session.

    Raises:
        ProblemeError: Aucune connexion n'attend de code, ou il n'est pas bon, ou il a
            déjà servi.
        SessionFermeeError: La session a été fermée pendant la demande.
        TropDEssaisError: Trop d'essais ratés.
    """
    if attente is None or attente.complete:
        raise ProblemeError(
            401, "Cette connexion a expiré. Redonnez votre mot de passe.", genre=CONNEXION
        )
    await _compter(session, attente.compte, attente.compte.email, visiteur)
    compte = await reserver(session, attente)
    try:
        employe = await double.accepter(session, compte, code, reglages)
    except SecretIllisibleError as erreur:
        journal.error(
            "✗ Compte %s : la double authentification ne se lit plus, KORA_SECRET a changé. "
            "Remettez l'ancien secret, ou employez « kora-wrapper compte depanner ».",
            compte.id,
        )
        raise ProblemeError(
            409,
            "Le serveur ne peut plus lire votre double authentification. Donnez un code de "
            "secours, ou demandez à votre administrateur de la remettre à zéro.",
        ) from erreur
    if employe is None:
        journal.warning("✗ Code refusé : compte %s, depuis %s", compte.id, visiteur.adresse)
        raise ProblemeError(
            401,
            "Ce code n'est pas bon, ou il a déjà servi. Attendez le suivant, et vérifiez que "
            "l'heure du téléphone est juste. S'il est toujours refusé, demandez à votre "
            "administrateur de vérifier l'heure du serveur.",
        )
    jeton = await sessions.completer(session, attente)
    await limites.reussir(session, compte.email, visiteur.adresse)
    noter(compte, f"connecté depuis {visiteur.adresse}, avec {employe}")
    await agir_pour(session, compte.id)
    await tracer(session, compte, f"Connexion, avec {employe}")
    return compte, jeton


async def par_cle(
    session: AsyncSession,
    signature: SignatureDeCle,
    lieu: cles.Lieu,
    visiteur: Visiteur,
    reglages: Reglages,
) -> tuple[Compte, str]:
    """Connecte une personne avec une clé d'accès, sans mot de passe ni code.

    L'appareil a vérifié la personne : la double authentification est faite. Les essais ratés ne
    sont pas comptés, car une signature ne se devine pas. Un compte bloqué par quelqu'un qui essaie
    des mots de passe reste donc ouvert à sa clé, et ce compte-là n'est pas remis à zéro.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        signature: Ce que l'appareil a signé.
        lieu: Où est la personne.
        visiteur: D'où vient la demande.
        reglages: Réglages de l'application.

    Returns:
        Le compte, et le jeton de la session.

    Raises:
        CleRefuseeError: La clé est inconnue, retirée ou mal employée, ou le compte est désactivé :
            même réponse.
    """
    vise = await cles.a_qui(session, signature)
    compte = await _relire(session, vise) if vise else None
    if compte is None:
        journal.warning("✗ Clé d'accès inconnue ou compte désactivé, depuis %s", visiteur.adresse)
        raise cles.CleRefuseeError
    await cles.verifier(session, compte, signature, lieu, reglages)
    jeton = await sessions.ouvrir(session, compte, visiteur, complete=True)
    noter(compte, f"connecté depuis {visiteur.adresse}, avec une clé d'accès")
    await agir_pour(session, compte.id)
    await tracer(session, compte, "Connexion, avec une clé d'accès")
    return compte, jeton


async def prouver_par_cle(
    session: AsyncSession,
    moi: SessionOuverte,
    signature: SignatureDeCle,
    lieu: cles.Lieu,
    reglages: Reglages,
) -> None:
    """Vérifie de nouveau l'identité d'une personne connectée, avec sa clé d'accès.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        moi: Session de la personne.
        signature: Ce que l'appareil a signé.
        lieu: Où est la personne.
        reglages: Réglages de l'application.

    Raises:
        ProblemeError: La clé ne convient pas : réponse 403. Un 401 enverrait la page se
            reconnecter.
    """
    compte = await reserver(session, moi)
    try:
        await cles.verifier(session, compte, signature, lieu, reglages)
    except cles.CleRefuseeError as refus:
        raise ProblemeError(
            403, "Cette clé d'accès ne convient pas. Redonnez votre mot de passe."
        ) from refus
    moi.preuve_le = horloge.maintenant()


async def prouver(
    session: AsyncSession, moi: SessionOuverte, mot_de_passe: str, visiteur: Visiteur
) -> None:
    """Vérifie de nouveau le mot de passe d'une personne connectée.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        moi: Session de la personne.
        mot_de_passe: Mot de passe saisi.
        visiteur: D'où vient la demande.

    Raises:
        ProblemeError: Le mot de passe est faux.
        SessionFermeeError: La session a été fermée pendant la demande.
        TropDEssaisError: Trop d'essais ratés, comptés avec ceux de la connexion : un
            navigateur laissé ouvert ne permet pas d'en essayer plus.
    """
    compte = moi.compte
    await _compter(session, compte, compte.email, visiteur)
    verifiee = compte.mot_de_passe
    correct = await motdepasse.convient(verifiee, mot_de_passe)
    compte = await reserver(session, moi)
    if not correct or compte.mot_de_passe != verifiee:
        journal.warning("✗ Mot de passe refusé : compte %s, depuis %s", compte.id, visiteur.adresse)
        raise ProblemeError(403, "Mot de passe incorrect.")
    moi.preuve_le = horloge.maintenant()
    await limites.reussir(session, compte.email, visiteur.adresse)


async def lien_valable(session: AsyncSession, jeton: str) -> Compte:
    """Trouve le compte d'un lien.

    Args:
        session: Session de la base.
        jeton: Jeton du lien.

    Returns:
        Le compte.

    Raises:
        LienPerduError: Le lien ne sert plus, ou n'a jamais existé.
    """
    compte = await liens.lire(session, jeton)
    if compte is None:
        raise LienPerduError
    return compte


async def par_lien(
    session: AsyncSession, jeton: str, nom: str, mot_de_passe: str, visiteur: Visiteur
) -> tuple[Compte, str]:
    """Donne à une personne le mot de passe qu'elle choisit, et la connecte.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        jeton: Jeton du lien.
        nom: Nom de la personne.
        mot_de_passe: Mot de passe choisi.
        visiteur: D'où vient la demande.

    Returns:
        Le compte, et le jeton de la session. Elle attend le code du téléphone si la
        double authentification est active : un lien ne la retire pas.

    Raises:
        LienPerduError: Le lien ne sert plus.
        ChampRefuseError: Le nom manque, ou le mot de passe ne convient pas.
    """
    compte = await lien_valable(session, jeton)
    nom = nom.strip()
    if not nom:
        raise ChampRefuseError("nom", "Donnez votre nom.")
    exiger_du_texte("nom", nom)
    empreinte = await _choisir(session, compte, mot_de_passe)
    compte = await _relire(session, compte.id)
    cree_le = await liens.employer(session, jeton) if compte else None
    if compte is None or cree_le is None:
        raise LienPerduError
    # Personne n'est connecté, mais qui tient le lien est cette personne : le journal d'audit la
    # nomme, au lieu de l'application.
    await agir_pour(session, compte.id)
    compte.nom, compte.mot_de_passe = nom, empreinte
    # Un autre, demandé deux minutes avant, attend peut-être encore dans une messagerie.
    await liens.retirer(session, compte.id)
    await sessions.fermer_toutes(session, compte.id)
    await limites.debloquer(session, compte.email, visiteur.adresse)
    noter(
        compte,
        f"mot de passe choisi avec un lien du {cree_le:%d/%m/%Y à %H:%M %Z}, "
        f"depuis {visiteur.adresse}",
    )
    complete = compte.secret_du_code is None
    if complete:
        await tracer(session, compte, "Connexion, avec un lien")
    return compte, await sessions.ouvrir(session, compte, visiteur, complete=complete)


async def changer_mot_de_passe(
    session: AsyncSession, moi: SessionOuverte, mot_de_passe: str
) -> None:
    """Change le mot de passe d'une personne connectée, et la déconnecte ailleurs.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        moi: Session de la personne.
        mot_de_passe: Mot de passe choisi.

    Raises:
        ChampRefuseError: Le mot de passe est trop facile à deviner, ou trop long.
        SessionFermeeError: La session a été fermée pendant la demande.
    """
    empreinte = await _choisir(session, moi.compte, mot_de_passe)
    compte = await reserver(session, moi)
    compte.mot_de_passe = empreinte
    await liens.retirer(session, compte.id)
    await sessions.fermer_les_autres(session, moi)
    noter(moi.compte, "mot de passe changé")


def noter(compte: Compte, fait: str) -> None:
    """Écrit au journal technique ce qui arrive à un compte.

    Le journal d'audit, lu dans la page « Journal », est à part : « app.comptes.trace ».

    Args:
        compte: Le compte. Seul son identifiant est écrit.
        fait: Ce qui s'est passé. Jamais un jeton, un code ni un mot de passe.
    """
    journal.info("Compte %s, client %s : %s", compte.id, compte.tenant_id, fait)


def exiger_du_texte(champ: str, valeur: str, *, place: str = "body") -> None:
    """Refuse un caractère de contrôle, ou coupé en deux, que PostgreSQL n'accepte pas toujours.

    Args:
        champ: Nom du champ dans la demande.
        valeur: Ce qui a été saisi.
        place: « query » si le champ est dans l'adresse.

    Raises:
        ChampRefuseError: Il y en a un.
    """
    if any(unicodedata.category(caractere) in {"Cc", "Cs"} for caractere in valeur):
        raise ChampRefuseError(champ, "Ce texte contient un caractère interdit.", place=place)


async def _relire(session: AsyncSession, compte: UUID) -> Compte | None:
    """Lit un compte tel qu'il est maintenant, et le réserve jusqu'à la fin de la demande.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Returns:
        Le compte, ou None s'il est désactivé.
    """
    return await session.scalar(
        sa.select(Compte).where(Compte.id == compte, Compte.actif).with_for_update(),
        # Un compte déjà lu par cette session serait sinon rendu tel quel.
        execution_options={"populate_existing": True},
    )


async def _compter(
    session: AsyncSession, compte: Compte | None, email: str, visiteur: Visiteur
) -> None:
    """Compte un essai, et écrit au journal s'il est refusé sans être vérifié.

    Args:
        session: Session de la base, où rien n'est encore écrit.
        compte: Compte visé, ou None s'il n'existe pas.
        email: Adresse saisie.
        visiteur: D'où vient la demande.

    Raises:
        TropDEssaisError: Trop d'essais ratés.
    """
    try:
        await limites.compter(session, email, visiteur.adresse)
    except limites.TropDEssaisError as refus:
        journal.warning(
            "✗ Essai refusé sans être vérifié : compte %s, depuis %s, %s",
            compte.id if compte else "inconnu",
            visiteur.adresse,
            "bloqué jusqu'à un nouveau lien"
            if refus.attente is None
            else f"encore {refus.attente.total_seconds():.0f} s d'attente",
        )
        raise


async def _choisir(session: AsyncSession, compte: Compte, mot_de_passe: str) -> str:
    """Contrôle un nouveau mot de passe et calcule son empreinte.

    Args:
        session: Session de la base, dont la connexion est rendue pendant le calcul.
        compte: Le compte.
        mot_de_passe: Mot de passe choisi.

    Returns:
        L'empreinte à garder.

    Raises:
        ChampRefuseError: Le mot de passe est trop facile à deviner, ou trop long.
    """
    try:
        motdepasse.verifier_regles(mot_de_passe, compte.email)
    except motdepasse.MotDePasseRefuseError as refus:
        raise ChampRefuseError("mot_de_passe", str(refus)) from refus
    await session.commit()
    return await motdepasse.empreinte(mot_de_passe)
