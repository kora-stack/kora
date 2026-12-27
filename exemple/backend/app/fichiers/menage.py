"""Effacement des fichiers que plus rien ne désigne.

C'est le cas d'un envoi que la personne n'a pas enregistré, d'un fichier remplacé, et de celui d'un
élément effacé de la corbeille. Fait avant chaque envoi : aucune tâche de nuit n'est à installer.
"""

import logging
import math
import time
from datetime import timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app import horloge
from app.base.connexion import Base
from app.base.corbeille import ouvrir_la_corbeille, que_rien_ne_designe
from app.base.portees import sans_limite
from app.fichiers.champ import GARDE
from app.fichiers.modeles import LigneFichier
from app.fichiers.rangement import Rangement, RangementIndisponibleError, RangementRefuseError

journal = logging.getLogger("app")

NOMBRE = 20
"""Fichiers effacés au plus à chaque fois."""

_MARGE = timedelta(hours=1)
"""Ajoutée au temps laissé pour enregistrer : un enregistrement commencé à la dernière seconde
finit avant que son fichier ne soit effacé."""


async def nettoyer(base: Base, rangement: Rangement, client: UUID, *, fin: float = math.inf) -> int:
    """Efface des fichiers d'un client que rien ne désigne, les plus vieux d'abord.

    La session est à part, et n'agit pour personne : le journal ne doit pas dire que Koffi a effacé
    le fichier d'Awa parce qu'il en envoyait un autre.

    Args:
        base: La base.
        rangement: Où sont les fichiers.
        client: Le client.
        fin: Heure de « time.monotonic » où s'arrêter, après un fichier au moins. Un stockage lent
            retiendrait sinon une connexion à la base.

    Returns:
        Le nombre de fichiers effacés.
    """
    effaces = 0
    async with (
        base.session(client) as session,
        sans_limite(session),
        ouvrir_la_corbeille(session),
    ):
        vieux = (
            sa.select(LigneFichier.id)
            .where(
                LigneFichier.envoye_le < horloge.maintenant() - GARDE - _MARGE,
                *await que_rien_ne_designe(session, LigneFichier),
            )
            .order_by(LigneFichier.envoye_le)
            .limit(NOMBRE)
            .with_for_update(skip_locked=True)
        )
        for id in list(await session.scalars(vieux)):
            # La ligne d'abord : si une autre la désigne malgré tout, PostgreSQL refuse, et le
            # fichier reste. Si c'est lui qui ne s'efface pas, la ligne revient, pour réessayer.
            try:
                async with session.begin_nested():
                    await session.execute(sa.delete(LigneFichier).where(LigneFichier.id == id))
                    await rangement.effacer(client, id)
                effaces += 1
            except RangementRefuseError as refus:
                journal.warning("✗ Vieux fichier %s non effacé : le stockage %s", id, refus)
            except RangementIndisponibleError as panne:
                # Les suivants attendraient autant, pour rien.
                journal.warning("✗ Vieux fichiers non effacés : le stockage %s", panne)
                break
            except IntegrityError, OSError:
                pass
            if time.monotonic() >= fin:
                break
    return effaces
