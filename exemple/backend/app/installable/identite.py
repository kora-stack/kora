"""Nom et icône de l'application, pour le client d'une demande.

Un appareil garde longtemps ce qu'il a reçu en installant l'application. Mieux vaut donc une erreur
qu'une réponse approchante : si la base manque, personne ne reçoit le nom ou l'icône du projet à la
place des siens.
"""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast

import sqlalchemy as sa
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import projet
from app.base.client import EN_TETE, client_courant, nom_du_client
from app.base.connexion import Base
from app.contrats.installable import FormeDIcone
from app.installable import icone
from app.installable.modeles import Identite
from app.reglages import RACINE, Reglages

NOM_DU_FICHIER = "apple-icon"
"""Icône du projet, sans son extension : le nom que Next.js demande, dans frontend/src/app/."""

_EXTENSIONS = (".png", ".jpg", ".jpeg")
_TITRE = sa.text("select public.kora_titre_du_client()")


@dataclass(frozen=True, slots=True)
class Apparence:
    """Ce qu'un appareil montre de l'application.

    Attributes:
        nom: Le nom sous l'icône.
        icone: L'image, à passer à « icone.decliner ».
        empreinte: Change avec l'image.
    """

    nom: str
    icone: bytes
    empreinte: str


def adresse_de_l_icone(forme: FormeDIcone, apparence: Apparence) -> str:
    """Donne l'adresse d'une icône.

    Args:
        forme: Son usage.
        apparence: Nom et icône du client.

    Returns:
        L'adresse. Elle change avec l'image : un appareil sait ainsi qu'il doit la reprendre.
    """
    return f"/api/installable/icones/{forme.value}?v={apparence.empreinte[:16]}"


async def du_visiteur(requete: Request) -> Apparence:
    """Donne le nom et l'icône à montrer à qui demande cette adresse.

    Args:
        requete: La demande reçue. Personne n'a besoin d'être connecté.

    Returns:
        Ceux du client, et l'icône du projet s'il n'a pas mis la sienne. Quand le client est dans un
        en-tête que la demande n'a pas, comme celle d'un navigateur, ceux du projet.

    Raises:
        HTTPException: Aucun client ne correspond à cette adresse : réponse 404.
        BaseIndisponibleError: La base manque : réponse 503.
    """
    reglages = cast("Reglages", requete.app.state.reglages)
    # Un en-tête mal écrit n'est pas un en-tête absent : il aura un refus.
    absent = not requete.headers.get(EN_TETE, "").strip()
    if (
        reglages.resolution == "en-tete"
        and absent
        and nom_du_client(requete.headers, reglages) is None
    ):
        return du_projet(reglages)
    client = await client_courant(requete)
    base = cast("Base", requete.app.state.base)
    async with base.session(client) as session:
        return await du_client(session, reglages)


async def du_client(session: AsyncSession, reglages: Reglages) -> Apparence:
    """Donne le nom et l'icône d'un client.

    Args:
        session: Session de la base, donc le client.
        reglages: Réglages de l'application.

    Returns:
        Les siens. Le nom est celui du projet si l'application n'a qu'un client.
    """
    nom = projet.NOM
    if reglages.resolution != "aucune":
        nom = str(await session.scalar(_TITRE) or nom)
    sienne = await session.scalar(sa.select(Identite))
    if sienne is None:
        return Apparence(nom, *_icone_du_projet(reglages, nom))
    return Apparence(nom, sienne.icone, sienne.empreinte)


def du_projet(reglages: Reglages) -> Apparence:
    """Donne le nom et l'icône du projet.

    Args:
        reglages: Réglages de l'application.

    Returns:
        NOM, dans app/projet.py, et l'image frontend/src/app/apple-icon.png.
    """
    return Apparence(projet.NOM, *_icone_du_projet(reglages, projet.NOM))


def _icone_du_projet(reglages: Reglages, nom: str) -> tuple[bytes, str]:
    """Lit l'icône du projet.

    Args:
        reglages: Réglages de l'application.
        nom: Nom à montrer, pour un projet qui a retiré son icône.

    Returns:
        L'image et son empreinte. Sans fichier, la première lettre du nom sur la couleur du projet.
    """
    # Sous « kora dev », les pages ne sont pas compilées.
    dossier = RACINE / "frontend/src/app" if reglages.developpement else reglages.front
    for extension in _EXTENSIONS:
        fichier = dossier / f"{NOM_DU_FICHIER}{extension}"
        if fichier.is_file():
            return _lire(fichier, fichier.stat().st_mtime_ns)
    contenu = icone.initiale(nom)
    return contenu, empreinte(contenu)


@lru_cache(maxsize=8)
def _lire(fichier: Path, change: int) -> tuple[bytes, str]:
    """Lit une image, une seule fois tant qu'elle ne change pas.

    Args:
        fichier: Le fichier.
        change: Quand il a changé : une nouvelle image du même nom est ainsi relue.

    Returns:
        Son contenu et son empreinte.
    """
    contenu = fichier.read_bytes()
    return contenu, empreinte(contenu)


def empreinte(contenu: bytes) -> str:
    """Calcule l'empreinte d'une image.

    Args:
        contenu: L'image.

    Returns:
        Son SHA-256, en 64 signes.
    """
    return hashlib.sha256(contenu).hexdigest()
