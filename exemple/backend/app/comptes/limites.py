"""Limites des essais de connexion : deviner un mot de passe devient trop long.

Un essai se compte et se valide avant d'être vérifié : vingt essais
lancés ensemble valent vingt essais, et une erreur en route n'en efface aucun.

Example:
    Vérifier un mot de passe ou un code::

        await limites.compter(session, email, adresse)
        if await motdepasse.convient(compte.mot_de_passe, mot_de_passe):
            await limites.reussir(session, email, adresse)
"""

import hashlib
import ipaddress
import math
from collections.abc import Collection
from datetime import datetime, timedelta
from uuid import uuid7

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.comptes.modeles import Echecs, normaliser_email

ECHECS_PAR_PAIRE = 5
"""Échecs sur un compte depuis une adresse, avant la première attente."""

ATTENTE_MAXIMALE = timedelta(minutes=15)

ECHECS_PAR_ADRESSE = 30
FENETRE = timedelta(minutes=15)
"""Échecs permis à une adresse pendant cette durée, tous comptes réunis."""

ECHECS_PAR_COMPTE = 100
"""Échecs de suite sur un compte, d'où qu'ils viennent, avant de le bloquer."""

LIENS_PAR_COMPTE = 3
LIENS_PAR_ADRESSE = 20
HEURE = timedelta(hours=1)
"""Liens demandés par « Mot de passe oublié ? » pendant cette durée, pour une adresse e-mail et
depuis une adresse de visiteur. Tout un bureau, au retour des congés, n'en a souvent qu'une."""

LIENS_PAR_JOUR = 10
JOUR = timedelta(days=1)
"""Liens demandés pendant cette durée, pour une adresse e-mail. Un lien sert 24 heures : la personne
que quelqu'un veut gêner en a donc toujours un bon dans sa messagerie."""

_OUBLI = timedelta(days=1)
_OUBLI_DU_COMPTE = timedelta(days=90)


class TropDEssaisError(HTTPException):
    """Un essai de connexion est refusé sans être vérifié : réponse 429.

    Attributes:
        attente: Temps à attendre. None si le compte est bloqué jusqu'à un nouveau
            lien. La même chose arrive à une adresse e-mail sans compte : la réponse
            n'apprend rien.
    """

    def __init__(self, attente: timedelta | None) -> None:
        """Prépare le refus.

        Args:
            attente: Temps à attendre, ou None.
        """
        self.attente = attente
        if attente is None:
            super().__init__(
                429,
                "Trop d'échecs : ce compte est bloqué. Il faut un nouveau lien : voyez « Mot de "
                "passe oublié ? ».",
            )
            return
        # Arrondi vers le haut : revenir à l'heure dite doit suffire.
        secondes = math.ceil(attente.total_seconds())
        minutes = math.ceil(secondes / 60)
        heures = math.ceil(minutes / 60)
        duree = (
            f"{heures} heures" if heures > 1 else f"{minutes} minute{'s' if minutes > 1 else ''}"
        )
        super().__init__(
            429,
            f"Trop d'essais. Réessayez dans {duree}.",
            {"retry-after": str(secondes)},
        )


async def compter(session: AsyncSession, email: str, adresse: str) -> None:
    """Compte un essai comme raté, avant de le vérifier.

    L'essai est validé tout de suite, avec ce que la session a déjà écrit : à appeler
    avant toute autre écriture. La connexion à la base est rendue, et ne reste donc pas
    prise pendant le calcul d'un mot de passe.

    S'il réussit, appeler ensuite « reussir », ou « annuler » si la connexion n'est
    pas encore complète. Pour un échec, il n'y a rien à faire.

    Args:
        session: Session de la base, qui peut servir ensuite.
        email: Adresse e-mail saisie, connue ou non.
        adresse: Adresse du visiteur.

    Raises:
        TropDEssaisError: L'essai n'est pas permis pour l'instant, et n'est pas compté.
    """
    maintenant = horloge.maintenant()
    await _oublier(session, maintenant)
    # Chaque ligne reste réservée jusqu'à la validation : les essais lancés ensemble
    # passent un par un. Toujours dans le même ordre, sinon deux essais pourraient
    # s'attendre l'un l'autre.
    compte, paire, provenance = [
        await _reserver(session, sorte, cible, maintenant)
        for sorte, cible in _cibles(email, adresse)
    ]
    if compte.nombre >= ECHECS_PAR_COMPTE:
        raise TropDEssaisError(None)
    if maintenant >= provenance.depuis + FENETRE:
        provenance.nombre, provenance.depuis, provenance.libre_le = 0, maintenant, None
    attentes = [e.libre_le - maintenant for e in (paire, provenance) if e.libre_le]
    if attentes and max(attentes) > timedelta(0):
        raise TropDEssaisError(max(attentes))
    for echecs in (compte, paire, provenance):
        echecs.nombre += 1
        echecs.dernier_le = maintenant
    if paire.nombre >= ECHECS_PAR_PAIRE:
        # 1, 2, 4, 8 puis 15 minutes. Borné : 2 puissance 1000 ne serait plus une durée.
        rang = min(paire.nombre - ECHECS_PAR_PAIRE, 4)
        paire.libre_le = maintenant + min(timedelta(minutes=2**rang), ATTENTE_MAXIMALE)
    if provenance.nombre >= ECHECS_PAR_ADRESSE:
        provenance.libre_le = provenance.depuis + FENETRE
    await session.commit()


async def compter_un_oubli(session: AsyncSession, email: str, adresse: str) -> None:
    """Compte une demande de « Mot de passe oublié ? » : personne n'en noie une autre d'e-mails.

    Args:
        session: Session de la base. La demande est comptée avec ce qu'elle enregistre.
        email: Adresse e-mail saisie, connue ou non : le refus n'apprend pas si elle a un compte.
        adresse: Adresse du visiteur.

    Raises:
        TropDEssaisError: Il y en a eu trop depuis une heure, ou depuis un jour. Celle-ci n'est pas
            comptée.
    """
    maintenant = horloge.maintenant()
    await _oublier(session, maintenant)
    (_, compte), _, (_, provenance) = _cibles(email, adresse)
    comptes = [
        (await _reserver(session, sorte, cible, maintenant), permis, duree)
        for sorte, cible, permis, duree in (
            ("oubli", compte, LIENS_PAR_COMPTE, HEURE),
            ("oubli_adresse", provenance, LIENS_PAR_ADRESSE, HEURE),
            ("oubli_jour", compte, LIENS_PAR_JOUR, JOUR),
        )
    ]
    for demandes, _, duree in comptes:
        if maintenant >= demandes.depuis + duree:
            demandes.nombre, demandes.depuis = 0, maintenant
    fins = [
        demandes.depuis + duree for demandes, permis, duree in comptes if demandes.nombre >= permis
    ]
    if fins:
        raise TropDEssaisError(max(fins) - maintenant)
    for demandes, _, _ in comptes:
        demandes.nombre += 1
        demandes.dernier_le = maintenant


async def reussir(session: AsyncSession, email: str, adresse: str) -> None:
    """Efface les échecs d'un compte, une fois la personne vraiment connectée.

    Ceux de l'adresse restent, moins cet essai : sinon, il suffirait d'avoir un
    compte pour essayer sans limite ceux des autres.

    Args:
        session: Session de la base.
        email: Adresse e-mail saisie.
        adresse: Adresse du visiteur.
    """
    compte, paire, provenance = _cibles(email, adresse)
    for cible in (compte, paire):
        await session.execute(sa.delete(Echecs).where(_est(*cible)))
    await _retirer_un(session, *provenance)


async def annuler(session: AsyncSession, email: str, adresse: str) -> None:
    """Retire un essai compté : le mot de passe est bon, mais le code manque encore.

    Args:
        session: Session de la base.
        email: Adresse e-mail saisie.
        adresse: Adresse du visiteur.
    """
    for cible in _cibles(email, adresse):
        await _retirer_un(session, *cible)


async def debloquer(session: AsyncSession, email: str, adresse: str | None = None) -> None:
    """Oublie les échecs d'un compte. À faire quand il reçoit un nouveau lien, ou l'emploie.

    Args:
        session: Session de la base.
        email: Adresse e-mail du compte.
        adresse: Adresse d'où le lien est employé, qui n'a plus à attendre pour ce compte.
            None quand le lien est seulement créé.
    """
    compte, paire, _ = _cibles(email, adresse or "")
    for cible in (compte, paire) if adresse else (compte,):
        await session.execute(sa.delete(Echecs).where(_est(*cible)))


async def bloques(session: AsyncSession, emails: Collection[str]) -> set[str]:
    """Trouve les comptes bloqués jusqu'à un nouveau lien.

    Args:
        session: Session de la base.
        emails: Adresses des comptes à regarder.

    Returns:
        Les adresses de ceux qui ont atteint ECHECS_PAR_COMPTE.
    """
    cibles = {_cibles(email, "")[0][1]: email for email in emails}
    trouvees = await session.scalars(
        sa.select(Echecs.cible).where(
            Echecs.sorte == "compte",
            Echecs.cible.in_(cibles),
            Echecs.nombre >= ECHECS_PAR_COMPTE,
        )
    )
    return {cibles[cible] for cible in trouvees}


def _cibles(email: str, adresse: str) -> list[tuple[str, bytes]]:
    """Donne les trois choses qu'un essai fait compter.

    Args:
        email: Adresse e-mail saisie.
        adresse: Adresse du visiteur.

    Returns:
        La sorte et l'empreinte du compte, de la paire, puis de l'adresse.
    """
    email, bloc = normaliser_email(email), _bloc(adresse)
    return [
        (sorte, hashlib.sha256(texte.encode()).digest())
        for sorte, texte in (
            ("compte", email),
            ("paire", f"{email}\n{bloc}"),
            ("adresse", bloc),
        )
    ]


def _bloc(adresse: str) -> str:
    """Ramène une adresse à ce que son propriétaire ne peut pas changer.

    Args:
        adresse: Adresse du visiteur.

    Returns:
        L'adresse IPv4 telle quelle. En IPv6, son bloc /64 : un abonné en dispose en
        entier, et changerait d'adresse à chaque essai.
    """
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return adresse
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    return str(ip.ipv4_mapped or ipaddress.ip_network((ip.packed, 64), strict=False))


def _est(sorte: str, cible: bytes) -> sa.ColumnElement[bool]:
    """Écrit la condition qui désigne une ligne.

    Args:
        sorte: Ce qui est compté.
        cible: Son empreinte.

    Returns:
        La condition, à mettre dans une requête sur « Echecs ».
    """
    return sa.and_(Echecs.sorte == sorte, Echecs.cible == cible)


async def _reserver(
    session: AsyncSession, sorte: str, cible: bytes, maintenant: datetime
) -> Echecs:
    """Lit une ligne en la réservant jusqu'à la fin du travail, et la crée s'il faut.

    Args:
        session: Session de la base.
        sorte: Ce qui est compté.
        cible: Son empreinte.
        maintenant: Heure de l'essai.

    Returns:
        La ligne, à jour des essais qui viennent de finir.
    """
    ajout = insert(Echecs).values(
        id=uuid7(), sorte=sorte, cible=cible, nombre=0, depuis=maintenant, dernier_le=maintenant
    )
    # Réécrire « sorte » ne change rien, mais réserve la ligne quand elle existe déjà.
    ordre = ajout.on_conflict_do_update(
        index_elements=["tenant_id", "sorte", "cible"], set_={"sorte": ajout.excluded.sorte}
    ).returning(Echecs)
    # Une ligne déjà lue par cette session serait sinon rendue telle quelle.
    options = {"populate_existing": True}
    return (await session.scalars(ordre, execution_options=options)).one()


async def _retirer_un(session: AsyncSession, sorte: str, cible: bytes) -> None:
    """Retire un essai à une ligne, et l'attente qu'il avait ajoutée.

    Args:
        session: Session de la base.
        sorte: Ce qui est compté.
        cible: Son empreinte.
    """
    await session.execute(
        sa.update(Echecs)
        .where(_est(sorte, cible))
        .values(nombre=sa.func.greatest(Echecs.nombre - 1, 0), libre_le=None)
    )


async def _oublier(session: AsyncSession, maintenant: datetime) -> None:
    """Efface les échecs trop vieux, pour que la table ne grossisse pas sans fin.

    Args:
        session: Session de la base.
        maintenant: Heure de l'essai.
    """
    vieux = (
        sa.select(Echecs.id)
        .where(
            sa.case(
                (
                    Echecs.sorte == "compte",
                    sa.and_(
                        Echecs.dernier_le < maintenant - _OUBLI_DU_COMPTE,
                        # Un compte bloqué le reste : seul un nouveau lien l'ouvre.
                        Echecs.nombre < ECHECS_PAR_COMPTE,
                    ),
                ),
                else_=Echecs.dernier_le < maintenant - _OUBLI,
            )
        )
        # Un autre essai s'occupe déjà de cette ligne : inutile de l'attendre.
        .with_for_update(skip_locked=True)
    )
    await session.execute(sa.delete(Echecs).where(Echecs.id.in_(vieux)))
