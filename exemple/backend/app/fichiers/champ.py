"""Champ d'un module qui reçoit des fichiers.

Example:
    Le « depot.py » des factures ::

        FICHIERS = {"scan": Champ("factures.scan")}

        await joindre(session, FichierDeFacture, FICHIERS, saisie, ligne.id)
        joints = await decrire(session, FichierDeFacture, FICHIERS, [ligne.id])
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.portees import REFUSE, permet
from app.base.recherche import RESERVES
from app.base.tables import COMPTE
from app.contrats.commun import FichierJoint, GenreAccepte, ReglesDeFichier
from app.fichiers.genres import PAR_MIME, TOUS, Genre
from app.fichiers.modeles import LigneFichier
from app.fichiers.tables import Joint
from app.saisie import SaisieRefuseeError

TAILLE = 20 * 1024 * 1024
"""Octets d'un fichier, au plus, si le champ n'en dit pas plus : 20 Mo."""

NOMBRE = 10
"""Fichiers d'un champ, au plus, s'il n'en dit pas plus."""

GARDE = timedelta(hours=24)
"""Temps laissé pour enregistrer l'élément après avoir envoyé son fichier."""

DECLARES: set[str] = set()
"""Noms des champs que l'application déclare. Vide : elle ne reçoit aucun fichier."""

PERDU = "Un fichier n'est plus disponible. Retirez-le, puis choisissez-le de nouveau."


@dataclass(frozen=True, slots=True)
class Champ:
    """Ce qu'un champ accepte.

    Attributes:
        nom: Sa table et sa colonne, comme « factures.scan ». Un fichier envoyé pour un champ ne
            sert pas à un autre, qui n'accepte pas forcément le même genre.
        genres: Genres acceptés, pris dans app/fichiers/genres.py.
        taille: Octets acceptés pour chaque fichier.
        nombre: Fichiers acceptés.
    """

    nom: str
    genres: tuple[Genre, ...] = TOUS
    taille: int = TAILLE
    nombre: int = NOMBRE

    def __post_init__(self) -> None:
        """Retient que l'application reçoit des fichiers : son antivirus est alors surveillé."""
        DECLARES.add(self.nom)

    def regles(self) -> ReglesDeFichier:
        """Donne ses limites à la page, qui refuse un fichier trop grand avant de l'envoyer.

        Returns:
            Les limites, dans la forme du contrat.
        """
        return ReglesDeFichier(
            taille=self.taille,
            nombre=self.nombre,
            genres=[
                GenreAccepte(nom=genre.nom, mime=genre.mime, extensions=list(genre.extensions))
                for genre in self.genres
            ],
        )


async def joindre(
    session: AsyncSession,
    table: type[Joint],
    champs: Mapping[str, Champ],
    saisie: BaseModel,
    element: UUID,
) -> None:
    """Met les fichiers d'un élément dans l'état que la saisie demande.

    À appeler une fois l'élément écrit : sa ligne, ainsi prise, empêche deux personnes de changer
    ses fichiers en même temps. Un champ absent de la saisie, ou « null », garde les siens : c'est
    ce que renvoie la page d'une personne qui ne peut pas les voir. Une liste vide les retire.

    Un champ réservé refuse toute liste de qui n'a pas son droit, même si elle ne change rien :
    l'accepter dirait quels fichiers il contient.

    Args:
        session: Session de la base.
        table: Table des fichiers du module.
        champs: Les champs qui reçoivent des fichiers, par nom.
        saisie: Ce que la personne envoie : pour chaque champ, les identifiants dans l'ordre.
        element: L'élément.

    Raises:
        SaisieRefuseeError: Un champ a trop de fichiers, un fichier que la personne ne vient pas
            d'envoyer pour lui, ou il est réservé à un droit qu'elle n'a pas. Elle nomme chaque
            champ.
    """
    refus: dict[str, str] = {}
    for nom, champ in champs.items():
        demandes: list[UUID] | None = getattr(saisie, nom)
        if nom not in saisie.model_fields_set or demandes is None:
            continue
        reserve = session.info[RESERVES].get(champ.nom)
        if reserve and not await permet(session, reserve):
            refus[nom] = REFUSE
            continue
        # Le même fichier deux fois ne compte qu'une fois.
        voulus = list(dict.fromkeys(demandes))
        siens = sa.select(table).where(table.element_id == element, table.champ == nom)
        avant = {joint.fichier_id: joint for joint in await session.scalars(siens)}
        # L'équipe a baissé la limite depuis : ce qui est déjà joint reste, et rien ne s'y ajoute.
        if len(voulus) > champ.nombre and not avant.keys() >= set(voulus):
            refus[nom] = f"{champ.nombre} fichier{'s' * (champ.nombre > 1)} au plus."
            continue
        neufs = await _trouver_les_neufs(
            session, table, champ, [id for id in voulus if id not in avant]
        )
        if neufs is None:
            refus[nom] = PERDU
            continue
        for id, joint in avant.items():
            if id not in voulus:
                await session.delete(joint)
        for rang, id in enumerate(voulus):
            if id in avant:
                avant[id].rang = rang
            else:
                joint = table()
                joint.element_id, joint.champ, joint.rang = element, nom, rang
                joint.fichier_id, joint.nom = id, neufs[id]
                session.add(joint)
        try:
            await session.flush()
        except IntegrityError:
            # Joint à un autre élément, ou effacé, à l'instant même. La transaction est perdue.
            refus[nom] = PERDU
            break
    if refus:
        raise SaisieRefuseeError(refus)


async def _trouver_les_neufs(
    session: AsyncSession, table: type[Joint], champ: Champ, ids: Collection[UUID]
) -> dict[UUID, str] | None:
    """Contrôle des fichiers à joindre pour la première fois.

    Sans ce contrôle, une personne pourrait joindre à sa propre facture le fichier d'une autre, dont
    elle aurait vu l'identifiant, puis l'ouvrir.

    Args:
        session: Session de la base.
        table: Table des fichiers du module.
        champ: Champ qui les reçoit.
        ids: Leurs identifiants.

    Returns:
        Leurs noms, par identifiant. None si l'un d'eux ne convient pas : envoyé par quelqu'un
        d'autre, pour un autre champ, il y a trop longtemps, ou déjà joint ailleurs.
    """
    if not ids:
        return {}
    # Aucune personne quand l'application agit seule : elle joint ce qu'elle veut de ce champ.
    personne = session.info.get(COMPTE)
    lus = await session.execute(
        sa.select(LigneFichier.id, LigneFichier.nom).where(
            LigneFichier.id.in_(ids),
            LigneFichier.champ == champ.nom,
            LigneFichier.envoye_le > horloge.maintenant() - GARDE,
            ~sa.exists().where(table.fichier_id == LigneFichier.id),
            *([LigneFichier.envoye_par == UUID(personne)] if personne else []),
        )
    )
    noms: dict[UUID, str] = {ligne.id: ligne.nom for ligne in lus}
    return noms if len(noms) == len(ids) else None


async def decrire(
    session: AsyncSession,
    table: type[Joint],
    champs: Mapping[str, Champ],
    elements: Sequence[UUID],
) -> list[dict[str, list[FichierJoint]]]:
    """Donne les fichiers d'éléments, dans leur ordre.

    À appeler une fois pour toute une page : il y a une seule requête, quel que soit le nombre
    d'éléments.

    Args:
        session: Session de la base.
        table: Table des fichiers du module.
        champs: Les champs qui reçoivent des fichiers, par nom.
        elements: Les éléments, que la personne a le droit de voir.

    Returns:
        Pour chaque élément, dans le même ordre, ses fichiers par champ.
    """
    joints: dict[UUID, dict[str, list[FichierJoint]]] = {
        element: {nom: [] for nom in champs} for element in elements
    }
    if elements:
        lus = await session.execute(
            sa.select(table, LigneFichier)
            .join(LigneFichier, LigneFichier.id == table.fichier_id)
            .where(table.element_id.in_(joints), table.champ.in_(champs))
            .order_by(table.rang)
        )
        for joint, fichier in lus:
            joints[joint.element_id][joint.champ].append(montrer(fichier))
    return [joints[element] for element in elements]


def montrer(fichier: LigneFichier) -> FichierJoint:
    """Met un fichier dans la forme du contrat.

    Args:
        fichier: Sa ligne.

    Returns:
        Ce que la page en montre.
    """
    genre = PAR_MIME.get(fichier.genre)
    return FichierJoint(
        id=fichier.id,
        nom=fichier.nom,
        genre=fichier.genre,
        taille=fichier.taille,
        montrable=genre is not None and genre.montrable,
    )
