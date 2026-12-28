"""Haut d'un document imprimé : le nom, le logo, la couleur et les coordonnées."""

import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import sqlalchemy as sa
from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncSession

from app import projet
from app.courriel.message import COULEUR

_COTE = 600
"""Points du plus grand côté d'un logo imprimé : 45 mm bien nets. Une photo de téléphone, sans cela,
pèserait neuf mégaoctets dans chaque document."""


@dataclass(frozen=True, slots=True)
class Entete:
    """Ce qui est en haut d'un document.

    Attributes:
        nom: Qui le donne, comme « Cinéma Lagune ».
        coordonnees: Une ligne chacune : l'adresse, le téléphone, le numéro de contribuable.
        logo: Fichier PNG ou JPEG, ou None.
        couleur: Celle du titre et des traits, comme « #0b6e4f ». Un reçu est toujours en noir.
    """

    nom: str
    coordonnees: tuple[str, ...] = ()
    logo: Path | None = None
    couleur: str = COULEUR


@dataclass(frozen=True, slots=True)
class Logo:
    """Un logo prêt à imprimer.

    Attributes:
        contenu: L'image, en PNG.
        largeur: Sa largeur, en points de l'image.
        hauteur: Sa hauteur.
    """

    contenu: bytes
    largeur: int
    hauteur: int


def lire_le_logo(chemin: Path) -> Logo:
    """Lit un logo, et le réduit s'il est grand.

    Args:
        chemin: Le fichier, en PNG ou en JPEG.

    Returns:
        L'image. Elle est gardée en mémoire tant que le fichier ne change pas.

    Raises:
        OSError: Ce fichier manque, ou n'est pas une image.
    """
    return _reduire(chemin, chemin.stat().st_mtime_ns)


@lru_cache(maxsize=32)
def _reduire(chemin: Path, change: int) -> Logo:
    """Réduit une image.

    Args:
        chemin: Le fichier.
        change: Quand il a changé : un nouveau logo du même nom est ainsi relu.

    Returns:
        L'image réduite, droite même si l'appareil photo était tourné.
    """
    with Image.open(chemin, formats=("PNG", "JPEG")) as lue:
        image = ImageOps.exif_transpose(lue).convert("RGBA")
    image.thumbnail((_COTE, _COTE))
    sortie = io.BytesIO()
    image.save(sortie, "PNG")
    return Logo(sortie.getvalue(), *image.size)


def _trouver_le_logo() -> Path | None:
    """Trouve le logo de l'application.

    Returns:
        LOGO, dans app/projet.py : un fichier posé à côté. None si le projet n'en a pas.

    Raises:
        ValueError: Ce fichier n'existe pas, ou n'est ni un PNG ni un JPEG qui s'ouvre.
    """
    nom = str(getattr(projet, "LOGO", ""))
    if not nom:
        return None
    logo = Path(projet.__file__).with_name(nom)
    try:
        lire_le_logo(logo)
    except (OSError, Image.DecompressionBombError) as refus:
        raise ValueError(
            f"LOGO, dans app/projet.py, vaut « {nom} ». Posez un fichier PNG ou JPEG de ce nom"
            " dans backend/app/, à côté de projet.py."
        ) from refus
    return logo


def _lire_les_coordonnees() -> tuple[str, ...]:
    """Lit les coordonnées de l'application.

    Returns:
        COORDONNEES, dans app/projet.py. « ("Abidjan") », sans virgule, est un texte pour Python :
        c'est une ligne, et non une lettre par ligne.
    """
    lignes = getattr(projet, "COORDONNEES", ())
    return (lignes,) if isinstance(lignes, str) else tuple(str(ligne) for ligne in lignes)


_LOGO = _trouver_le_logo()
_TITRE = sa.text("select public.kora_titre_du_client()")
_COORDONNEES = _lire_les_coordonnees()


async def entete_du_projet(session: AsyncSession) -> Entete:
    """Donne l'en-tête écrit dans app/projet.py.

    Une application qui sert plusieurs clients met à la place du sien le nom du client : c'est la
    clinique qui facture, et non le logiciel. Son logo et ses coordonnées demandent une fonction du
    projet, donnée à « Impression(entete=…) ».

    Args:
        session: Session de la base, donc le client de la demande.

    Returns:
        L'en-tête.
    """
    if projet.RESOLUTION == "aucune":
        return Entete(projet.NOM, _COORDONNEES, _LOGO)
    nom = await session.scalar(_TITRE)
    return Entete(str(nom or projet.NOM))
