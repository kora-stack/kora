"""Clés d'accès : entrer avec son doigt, son visage ou son téléphone (norme WebAuthn).

L'appareil garde un secret et signe un défi du serveur ; la base n'en a que la moitié publique. Il
vérifie lui-même la personne avant de signer : une clé vaut donc le mot de passe et le code du
téléphone réunis. « connexion » décide de ce qu'elle ouvre.

Un défi n'est gardé nulle part : le ranger laisserait n'importe qui remplir la base sans se
connecter. Il porte sa date et une signature faite avec KORA_SECRET. Pour qu'une réponse ne connecte
qu'une fois, chaque clé garde la date du dernier défi qu'elle a accepté.
"""

import hmac
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

import sqlalchemy as sa
from fido2.server import Fido2Server, reject_cross_origin
from fido2.utils import websafe_decode, websafe_encode
from fido2.webauthn import (
    AttestationConveyancePreference,
    AttestationObject,
    AttestedCredentialData,
    AuthenticationResponse,
    AuthenticatorAssertionResponse,
    AuthenticatorAttestationResponse,
    AuthenticatorData,
    CollectedClientData,
    PublicKeyCredentialRpEntity,
    RegistrationResponse,
    UserVerificationRequirement,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.comptes.modeles import Cle, Compte
from app.contrats.cles_d_acces import CleACreer, CreationDeCle, DefiASigner, SignatureDeCle
from app.erreurs import ProblemeError
from app.projet import NOM
from app.reglages import Reglages
from app.secret import cle

journal = logging.getLogger("app")
# Elle écrit « authenticated » avant que nous ayons contrôlé le défi et le compteur.
logging.getLogger("fido2").setLevel(logging.WARNING)

DUREE_DU_DEFI = timedelta(minutes=5)
"""Temps laissé pour poser son doigt, ou aller chercher son téléphone."""

NOMBRE_MAXIMAL = 20
"""Clés permises à une personne : bien plus que ses appareils, sans remplir la base."""

ALGORITHMES = (-7, -8, -257)
"""Signatures acceptées, en numéros COSE : ES256, EdDSA, et RS256 pour d'anciens Windows Hello."""

_NUMERO_MAXIMAL = 1023
"""Octets permis à un numéro de clé par la norme. Un plus long ne tiendrait pas dans l'index."""

_DATE, _HASARD = 8, 16
"""Taille en octets des deux premières parties d'un défi. La dernière est sa signature."""

_DEPART = datetime(1970, 1, 1, tzinfo=UTC)


class Usage(StrEnum):
    """Ce à quoi sert un défi. Celui d'un usage est refusé pour un autre."""

    CONNEXION = "connexion"
    PREUVE = "preuve"
    AJOUT = "ajout"


@dataclass(frozen=True, slots=True)
class Lieu:
    """Où la personne se trouve quand elle emploie une clé.

    Attributes:
        domaine: Nom du serveur, sans port. Une clé ne sert qu'à celui où elle est née.
        est_ici: Dit si l'adresse d'une page est celle de l'application.
        usage: Ce que la personne fait.
        lie_a: Identifiant de sa session, ou rien avant la connexion. Le défi donné à une session ne
            sert pas à une autre.
    """

    domaine: str
    est_ici: Callable[[str], bool]
    usage: Usage
    lie_a: bytes = b""


class CleRefuseeError(ProblemeError):
    """Une clé n'ouvre rien : réponse 401, la même quelle que soit la raison."""

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(
            401,
            "Cette clé d'accès n'ouvre aucun compte ici. Elle a pu être retirée : entrez avec "
            "votre mot de passe, puis créez-en une autre dans « Mon compte ».",
        )


class DefiPerimeError(ProblemeError):
    """Un défi a trop attendu, ou a déjà servi : réponse 409."""

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(409, "Cette demande a trop attendu. Recommencez.")


def defier(lieu: Lieu, reglages: Reglages) -> str:
    """Écrit un défi à signer.

    Args:
        lieu: Où est la personne, et ce qu'elle fait.
        reglages: Réglages, dont le secret marque ce défi comme le nôtre.

    Returns:
        Le défi, en base64url. Il sert pendant DUREE_DU_DEFI, et une clé n'y répond qu'une fois.
    """
    corps = _maintenant().to_bytes(_DATE) + secrets.token_bytes(_HASARD)
    return websafe_encode(corps + _sceller(corps, lieu, reglages))


async def inviter_a_signer(
    session: AsyncSession, lieu: Lieu, reglages: Reglages, compte: UUID | None = None
) -> DefiASigner:
    """Prépare ce qu'un appareil doit signer.

    Args:
        session: Session de la base.
        lieu: Où est la personne, et ce qu'elle fait.
        reglages: Réglages de l'application.
        compte: Compte dont seules les clés conviennent, ou None si l'on ne sait pas encore qui est
            là : l'appareil propose alors les siennes.

    Returns:
        Le défi, et les clés permises.
    """
    siennes = [] if compte is None else await _d_ici(session, compte, lieu)
    return DefiASigner(defi=defier(lieu, reglages), domaine=lieu.domaine, cles=siennes)


async def preparer(
    session: AsyncSession, compte: Compte, lieu: Lieu, reglages: Reglages
) -> CleACreer:
    """Donne à un appareil de quoi créer une clé. Rien ne change avant « ajouter ».

    Args:
        session: Session de la base.
        compte: Compte de la personne.
        lieu: Où elle est.
        reglages: Réglages de l'application.

    Returns:
        Ce que l'appareil doit savoir.
    """
    await _exiger_de_la_place(session, compte.id)
    return CleACreer(
        defi=defier(lieu, reglages),
        domaine=lieu.domaine,
        application=NOM,
        personne=websafe_encode(compte.id.bytes),
        email=compte.email,
        nom=compte.nom,
        algorithmes=[*ALGORITHMES],
        deja=await _d_ici(session, compte.id, lieu),
    )


async def ajouter(
    session: AsyncSession, compte: Compte, recue: CreationDeCle, lieu: Lieu, reglages: Reglages
) -> Cle:
    """Enregistre la clé qu'un appareil vient de créer.

    Args:
        session: Session de la base.
        compte: Compte de la personne, réservé : deux ajouts simultanés passent l'un après l'autre.
        recue: Ce que l'appareil a répondu.
        lieu: Où est la personne.
        reglages: Réglages de l'application.

    Returns:
        La clé, prête à servir.

    Raises:
        ProblemeError: La réponse ne convient pas (422), ou cette clé est déjà enregistrée (409).
        DefiPerimeError: L'appareil a répondu trop tard.
    """
    await _exiger_de_la_place(session, compte.id)
    try:
        defi, donnees, compteur = _lire_la_creation(recue, lieu)
    # Des octets venus d'ailleurs : la bibliothèque échoue de dix façons, toutes un refus.
    except Exception as erreur:
        journal.warning("✗ Clé d'accès refusée à la création : %s", _raison(erreur))
        raise ProblemeError(
            422, "Cet appareil n'a pas pu créer de clé valable. Essayez-en un autre."
        ) from erreur
    date = _dater(defi, lieu, reglages)
    identifiant = await session.scalar(
        insert(Cle)
        .values(
            compte_id=compte.id,
            identifiant=donnees.credential_id,
            publique=bytes(donnees),
            compteur=compteur,
            dernier_defi=date,
            nom=recue.nom,
            domaine=lieu.domaine,
            cree_le=horloge.maintenant(),
        )
        .on_conflict_do_nothing(index_elements=[Cle.tenant_id, Cle.identifiant])
        .returning(Cle.id)
    )
    if identifiant is None:
        raise ProblemeError(409, "Cette clé est déjà enregistrée.")
    return (await session.scalars(sa.select(Cle).where(Cle.id == identifiant))).one()


async def a_qui(session: AsyncSession, signature: SignatureDeCle) -> UUID | None:
    """Cherche à quel compte sert une clé. Ce n'est pas encore une preuve : voir « verifier ».

    Args:
        session: Session de la base.
        signature: Ce que l'appareil a répondu.

    Returns:
        L'identifiant du compte, ou None si la clé est inconnue chez ce client.
    """
    numero = _octets(signature.cle)
    return await session.scalar(sa.select(Cle.compte_id).where(Cle.identifiant == numero))


async def verifier(
    session: AsyncSession, compte: Compte, signature: SignatureDeCle, lieu: Lieu, reglages: Reglages
) -> Cle:
    """Vérifie qu'une clé d'un compte a bien signé un de nos défis, et le consomme.

    Args:
        session: Session de la base.
        compte: Le compte, réservé.
        signature: Ce que l'appareil a répondu.
        lieu: Où est la personne, et ce qu'elle fait.
        reglages: Réglages de l'application.

    Returns:
        La clé employée.

    Raises:
        CleRefuseeError: La clé n'est pas à ce compte, la signature est fausse, elle vient d'une
            autre adresse, l'appareil n'a pas vérifié la personne, ou la clé a été copiée.
        DefiPerimeError: Le défi a trop attendu, ou il a déjà servi.
    """
    gardee = await session.scalar(
        sa.select(Cle)
        .where(Cle.compte_id == compte.id, Cle.identifiant == _octets(signature.cle))
        .with_for_update(),
        execution_options={"populate_existing": True},
    )
    if gardee is None:
        raise CleRefuseeError
    try:
        defi, compteur = _lire_la_signature(signature, compte, gardee, lieu)
    # Des octets venus d'ailleurs : la bibliothèque échoue de dix façons, toutes un refus.
    except Exception as erreur:
        journal.warning("✗ Clé d'accès refusée : compte %s, %s", compte.id, _raison(erreur))
        raise CleRefuseeError from erreur
    date = _dater(defi, lieu, reglages)
    if date <= gardee.dernier_defi:
        if gardee.dernier_defi > _maintenant():
            journal.warning(
                "✗ Clé d'accès refusée : compte %s, elle a déjà servi à une heure qui n'est pas "
                "encore passée : l'heure du serveur a reculé. Retirez cette clé, puis créez-en "
                "une autre.",
                compte.id,
            )
        raise DefiPerimeError
    # Une clé partagée entre plusieurs appareils annonce toujours zéro.
    if (compteur or gardee.compteur) and compteur <= gardee.compteur:
        journal.error(
            "✗ Clé d'accès refusée : compte %s, son compteur recule de %s à %s. Elle a peut-être "
            "été copiée : retirez-la dans « Mon compte ».",
            compte.id,
            gardee.compteur,
            compteur,
        )
        raise CleRefuseeError
    gardee.dernier_defi, gardee.compteur = date, compteur
    gardee.employee_le = horloge.maintenant()
    await session.flush()
    return gardee


def _lire_la_creation(
    recue: CreationDeCle, lieu: Lieu
) -> tuple[bytes, AttestedCredentialData, int]:
    """Lit et contrôle la réponse d'un appareil qui crée une clé, selon la norme.

    Args:
        recue: La réponse.
        lieu: Où est la personne.

    Returns:
        Le défi signé, qui reste à reconnaître ; la moitié publique de la clé ; et son compteur.

    Raises:
        ValueError: Elle ne convient pas. La bibliothèque en lève d'autres sur des octets
            abîmés : l'appelant les prend toutes.
    """
    client = CollectedClientData(websafe_decode(recue.client))
    reponse = AuthenticatorAttestationResponse(
        client_data=client,
        attestation_object=AttestationObject(websafe_decode(recue.attestation)),
    )
    donnees = reponse.attestation_object.auth_data.credential_data
    if donnees is None:
        raise ValueError("aucune clé dans la réponse")
    if len(donnees.credential_id) > _NUMERO_MAXIMAL:
        raise ValueError(f"numéro de {len(donnees.credential_id)} octets")
    lu = _serveur(lieu).register_complete(  # pyright: ignore[reportUnknownMemberType]
        _etat(client), RegistrationResponse(raw_id=donnees.credential_id, response=reponse)
    )
    return client.challenge, donnees, lu.counter


def _lire_la_signature(
    signature: SignatureDeCle, compte: Compte, gardee: Cle, lieu: Lieu
) -> tuple[bytes, int]:
    """Contrôle la réponse d'un appareil qui signe, selon la norme.

    Args:
        signature: La réponse.
        compte: Compte à qui la clé appartient.
        gardee: La clé, telle que la base la garde.
        lieu: Où est la personne.

    Returns:
        Le défi signé, qui reste à reconnaître, et le compteur de la clé.

    Raises:
        ValueError: Elle ne convient pas. Comme pour « _lire_la_creation », il y en a d'autres.
    """
    client = CollectedClientData(websafe_decode(signature.client))
    appareil = AuthenticatorData(websafe_decode(signature.appareil))
    if signature.personne and websafe_decode(signature.personne) != compte.id.bytes:
        raise ValueError("la clé porte le numéro d'un autre compte")
    reponse = AuthenticatorAssertionResponse(
        client_data=client,
        authenticator_data=appareil,
        signature=websafe_decode(signature.signature),
    )
    _serveur(lieu).authenticate_complete(  # pyright: ignore[reportUnknownMemberType]
        _etat(client),
        [AttestedCredentialData(gardee.publique)],
        AuthenticationResponse(raw_id=gardee.identifiant, response=reponse),
    )
    return client.challenge, appareil.counter


def _etat(client: CollectedClientData) -> dict[str, str]:
    """Dit à la bibliothèque quoi exiger.

    Args:
        client: Ce que le navigateur a signé.

    Returns:
        L'état qu'elle attend. Le défi y est celui de la réponse : c'est « _dater » qui le
        reconnaît, puisque rien n'en est gardé.
    """
    return {
        "challenge": websafe_encode(client.challenge),
        "user_verification": UserVerificationRequirement.REQUIRED,
    }


async def lister(session: AsyncSession, compte: UUID) -> list[Cle]:
    """Liste les clés d'un compte, même celles d'une ancienne adresse du serveur.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Returns:
        Les clés, la plus ancienne d'abord.
    """
    return list(
        await session.scalars(sa.select(Cle).where(Cle.compte_id == compte).order_by(Cle.id))
    )


async def retirer(session: AsyncSession, compte: UUID, numero: UUID) -> str | None:
    """Retire une clé d'un compte.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.
        numero: Identifiant de la clé.

    Returns:
        Son nom, ou None si ce compte n'a pas cette clé.
    """
    return await session.scalar(
        sa.delete(Cle).where(Cle.id == numero, Cle.compte_id == compte).returning(Cle.nom)
    )


async def tout_retirer(session: AsyncSession, compte: UUID) -> bool:
    """Retire toutes les clés d'un compte : appareils perdus, ou clés ajoutées trop facilement.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Returns:
        Vrai s'il en avait.
    """
    retirees = await session.scalars(
        sa.delete(Cle).where(Cle.compte_id == compte).returning(Cle.id)
    )
    return bool(retirees.all())


async def _d_ici(session: AsyncSession, compte: UUID, lieu: Lieu) -> list[str]:
    """Donne les numéros des clés d'un compte qui servent à l'adresse visitée.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.
        lieu: Où est la personne.

    Returns:
        Les numéros, en base64url.
    """
    siennes = await lister(session, compte)
    return [websafe_encode(c.identifiant) for c in siennes if c.domaine == lieu.domaine]


async def _exiger_de_la_place(session: AsyncSession, compte: UUID) -> None:
    """Refuse une clé de trop.

    Args:
        session: Session de la base.
        compte: Identifiant du compte.

    Raises:
        ProblemeError: La personne en a déjà NOMBRE_MAXIMAL : réponse 409.
    """
    if len(await lister(session, compte)) >= NOMBRE_MAXIMAL:
        raise ProblemeError(
            409, f"Vous avez déjà {NOMBRE_MAXIMAL} clés d'accès. Retirez-en une d'abord."
        )


def _serveur(lieu: Lieu) -> Fido2Server:
    """Prépare la vérification selon la norme.

    Args:
        lieu: Où est la personne.

    Returns:
        De quoi vérifier une réponse. La marque de l'appareil n'est ni demandée ni contrôlée : elle
        dirait lequel la personne possède, sans rien ajouter à la sécurité.
    """
    return Fido2Server(
        PublicKeyCredentialRpEntity(name=NOM, id=lieu.domaine),
        attestation=AttestationConveyancePreference.NONE,
        verify_origin=lieu.est_ici,
        allowed_algorithms=ALGORITHMES,
        verify_top_origin=reject_cross_origin,
    )


def _dater(defi: bytes, lieu: Lieu, reglages: Reglages) -> int:
    """Reconnaît un de nos défis.

    Args:
        defi: Défi que l'appareil a signé.
        lieu: Où est la personne, et ce qu'elle fait.
        reglages: Réglages de l'application.

    Returns:
        Sa date, en microsecondes.

    Raises:
        DefiPerimeError: Il n'est pas de nous, il servait à autre chose, ou il a trop attendu.
    """
    corps, sceau = defi[: _DATE + _HASARD], defi[_DATE + _HASARD :]
    if not hmac.compare_digest(sceau, _sceller(corps, lieu, reglages)):
        raise DefiPerimeError
    date = int.from_bytes(corps[:_DATE])
    if timedelta(microseconds=_maintenant() - date) > DUREE_DU_DEFI:
        raise DefiPerimeError
    return date


def _sceller(corps: bytes, lieu: Lieu, reglages: Reglages) -> bytes:
    """Signe la date et le hasard d'un défi, avec ce à quoi il sert.

    Args:
        corps: Date et hasard.
        lieu: Où est la personne, et ce qu'elle fait.
        reglages: Réglages de l'application.

    Returns:
        La signature.
    """
    # Chaque partie est suivie d'un octet nul, absent d'un nom : aucune ne déborde sur l'autre.
    message = b"\0".join(
        (lieu.usage.encode(), lieu.domaine.encode(), lieu.lie_a.hex().encode(), corps)
    )
    return hmac.digest(cle(reglages.secret, "clés d'accès"), message, "sha256")


def _maintenant() -> int:
    """Lit l'heure en microsecondes, sans arrondi : deux défis n'ont pas la même date.

    Returns:
        Les microsecondes écoulées depuis 1970.
    """
    return (horloge.maintenant() - _DEPART) // timedelta(microseconds=1)


def _octets(texte: str) -> bytes:
    """Lit un numéro de clé.

    Args:
        texte: Le numéro, en base64url.

    Returns:
        Ses octets.

    Raises:
        CleRefuseeError: Ce n'est pas du base64url.
    """
    try:
        return websafe_decode(texte)
    except ValueError as erreur:
        raise CleRefuseeError from erreur


def _raison(erreur: Exception) -> str:
    """Résume un refus de la bibliothèque, pour le journal technique.

    Args:
        erreur: L'erreur reçue.

    Returns:
        Son genre et le début de son texte. Il ne contient jamais de secret : un appareil n'en
        envoie pas.
    """
    return f"{type(erreur).__name__} : {str(erreur)[:200]!r}"
