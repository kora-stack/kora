"""Icônes de l'application installée : contrôle d'une image reçue, et mise en forme.

Une image envoyée par un client peut être un piège : un programme déguisé, ou un petit fichier qui
annonce des milliards de points. L'original n'est donc jamais gardé ni servi. Seuls ses points sont
repris, dans une image écrite à neuf.
"""

import asyncio
import io
import warnings
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from PIL import ExifTags, Image, ImageDraw, ImageFont, ImageOps

from app.contrats.installable import FormeDIcone
from app.courriel.message import COULEUR, encre
from app.impression.rendu import POLICES

TAILLE_MAX = 2 * 1024 * 1024
"""Octets d'une image envoyée : une icône nette en pèse vingt fois moins."""

TROP_LOURDE = "Cette image est trop lourde. Envoyez-en une de 2 Mo au plus."

COTE = 512
"""Points du côté de l'icône gardée : la plus grande taille qu'un appareil demande."""

COTE_MIN, COTE_MAX = 192, 4096
"""Points du plus petit et du plus grand côté d'une image reçue."""

_GENRES = ("PNG", "JPEG", "WEBP")
_COTES = {
    FormeDIcone.petite: 192,
    FormeDIcone.grande: COTE,
    FormeDIcone.pleine: COTE,
    FormeDIcone.apple: 180,
}
_PLEINE = 0.8
"""Part du côté qu'Android garde toujours, quelle que soit sa découpe : la norme la fixe."""

PASSES_MAX = 100
"""Passes d'un JPEG, qui en a dix d'ordinaire. Chacune relit toute l'image, et ne pèse que 34 octets
dans un fichier piégé : 2 Mo en contiendraient de quoi occuper le serveur une demi-heure."""

_FIL = ThreadPoolExecutor(1, "icone")
"""Fil à part, qui décode une image à la fois : la plus grande prend de 200 à 330 Mo, une seconde
ou deux. Ceux de l'application servent à tout, et quelques envois les occuperaient."""

_SENS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
"""Ce qui redresse une photo, selon le nombre que l'appareil y a écrit. « exif_transpose », de
Pillow, réécrit en plus tout ce qui accompagne la photo, et échoue si c'est abîmé."""


class IconeRefuseeError(Exception):
    """Cette image ne peut pas servir d'icône. Le message dit pourquoi, à la personne."""


async def refaire_a_part(recue: bytes) -> bytes:
    """Fait « refaire » hors de la boucle de l'application, après les images déjà en attente.

    Args:
        recue: L'image, telle qu'elle a été envoyée.

    Returns:
        L'icône à garder.

    Raises:
        IconeRefuseeError: Elle ne peut pas servir d'icône.
    """
    return await asyncio.get_running_loop().run_in_executor(_FIL, refaire, recue)


def refaire(recue: bytes) -> bytes:
    """Contrôle une image reçue, et en tire l'icône à garder.

    Elle décode l'image : une route appelle plutôt « refaire_a_part ».

    Args:
        recue: L'image, telle qu'elle a été envoyée.

    Returns:
        Un PNG carré de 512 points de côté. Il ne reste du fichier reçu que ses points : ni texte,
        ni lieu, ni ce qui suivait la fin de l'image. Une image plus large que haute est posée au
        milieu d'un carré transparent.

    Raises:
        IconeRefuseeError: Elle est trop lourde, d'un autre genre, trop petite, trop grande, trop
            longue à lire ou abîmée.
    """
    if len(recue) > TAILLE_MAX:
        raise IconeRefuseeError(TROP_LOURDE)
    try:
        with warnings.catch_warnings():
            # Pillow ne fait qu'avertir d'une image énorme. Nous refusons plus bas, avant lui.
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(recue), formats=_GENRES) as lue:
                # Lus dans l'en-tête : rien n'est encore décodé.
                _mesurer(*lue.size)
                # Dans les points d'un JPEG, cette marque ne peut pas être là par hasard. Pillow
                # donne un autre nom au JPEG d'une photo double : tout est compté, sauf ces deux-là.
                if lue.format not in {"PNG", "WEBP"} and recue.count(b"\xff\xda") > PASSES_MAX:
                    raise IconeRefuseeError(
                        "Cette image est trop compliquée à lire. Enregistrez-la en PNG."
                    )
                sens = _SENS.get(lue.getexif().get(ExifTags.Base.Orientation, 1))
                carre = _en_carre(_decoder(lue), COTE)
            # Une fois petite : tourner la grande la mettrait deux fois en mémoire.
            return _ecrire(carre if sens is None else carre.transpose(sens), serre=True)
    except IconeRefuseeError:
        raise
    except Image.UnidentifiedImageError as refus:
        raise IconeRefuseeError(
            "Cette image n'est ni un PNG, ni un JPEG, ni un WebP. Un SVG n'est pas accepté."
        ) from refus
    except Image.DecompressionBombError as refus:
        raise IconeRefuseeError(
            f"Cette image est trop grande : il en faut {COTE_MAX} points au plus de chaque côté."
        ) from refus
    # Un fichier abîmé fait lever à Pillow des erreurs de tous les genres, jusqu'à AttributeError.
    except Exception as refus:
        raise IconeRefuseeError(
            "Cette image est abîmée : elle ne se lit pas jusqu'au bout."
        ) from refus


def _decoder(lue: Image.Image) -> Image.Image:
    """Décode une image.

    Args:
        lue: L'image ouverte, dont seul l'en-tête est lu.

    Returns:
        Ses points, avec leur transparence.
    """
    if lue.mode.startswith("I"):
        # Un gris à 65 536 nuances : Pillow le rendrait tout blanc.
        large = lue.convert("I")
        lue = large.point(lambda nuance: nuance * (1 / 256)).convert("L")  # pyright: ignore[reportUnknownMemberType]
    return lue.convert("RGBA")


def _mesurer(largeur: int, hauteur: int) -> None:
    """Contrôle les dimensions d'une image, avant de la décoder.

    Args:
        largeur: Sa largeur, en points.
        hauteur: Sa hauteur.

    Raises:
        IconeRefuseeError: Elle est trop petite, donc floue, ou trop grande.
    """
    if min(largeur, hauteur) < COTE_MIN:
        raise IconeRefuseeError(
            f"Cette image est trop petite ({largeur} × {hauteur} points) : elle serait floue."
            f" Il en faut {COTE_MIN} de chaque côté, et {COTE} pour une icône nette."
        )
    if max(largeur, hauteur) > COTE_MAX:
        raise IconeRefuseeError(
            f"Cette image est trop grande ({largeur} × {hauteur} points)."
            f" Il en faut {COTE_MAX} au plus de chaque côté."
        )


def _en_carre(
    image: Image.Image, cote: int, fond: str | None = None, part: float = 1
) -> Image.Image:
    """Pose une image au milieu d'un carré.

    Args:
        image: L'image, avec sa transparence.
        cote: Côté du carré, en points.
        fond: Couleur du carré, ou None s'il est transparent.
        part: Part du côté que l'image occupe.

    Returns:
        Le carré.
    """
    place = round(cote * part)
    posee = ImageOps.contain(image, (place, place), Image.Resampling.LANCZOS)
    carre = Image.new("RGBA", (cote, cote), fond or (0, 0, 0, 0))
    carre.alpha_composite(posee, ((cote - posee.width) // 2, (cote - posee.height) // 2))
    return carre


def _ecrire(image: Image.Image, *, serre: bool = False) -> bytes:
    """Écrit une image en PNG.

    Args:
        image: L'image.
        serre: Vrai pour gagner quelques Ko, dix fois plus lentement : pour ce qui se garde.

    Returns:
        Le fichier.
    """
    sortie = io.BytesIO()
    image.save(sortie, "PNG", optimize=serre)
    return sortie.getvalue()


@lru_cache(maxsize=32)
def decliner(icone: bytes, forme: FormeDIcone) -> bytes:
    """Donne une icône sous la forme qu'un appareil demande.

    Args:
        icone: L'icône, en PNG ou en JPEG : celle que « refaire » a rendue, ou celle du projet.
        forme: Son usage.

    Returns:
        Un PNG carré. Les dernières demandées restent en mémoire, une quarantaine de Mo au plus.

    Raises:
        OSError: L'icône du projet ne se lit pas.
    """
    with Image.open(io.BytesIO(icone), formats=_GENRES) as lue:
        if forme is FormeDIcone.grande and lue.format == "PNG" and lue.size == (COTE, COTE):
            # C'est déjà elle.
            return icone
        image = lue.convert("RGBA")
    match forme:
        case FormeDIcone.apple:
            # Un iPhone met du noir derrière ce qui est transparent.
            return _ecrire(_en_carre(image, _COTES[forme], "#ffffff").convert("RGB"))
        case FormeDIcone.pleine:
            return _ecrire(_en_carre(image, _COTES[forme], _bord(image), _PLEINE).convert("RGB"))
        case _:
            return _ecrire(_en_carre(image, _COTES[forme]))


def _bord(image: Image.Image) -> str:
    """Choisit la couleur autour d'une icône qu'Android découpe.

    Args:
        image: L'icône.

    Returns:
        Celle de son coin : un logo posé sur du vert garde du vert jusqu'au bord. Blanc si le coin
        est transparent.
    """
    rouge, vert, bleu, opacite = image.crop((0, 0, 1, 1)).tobytes()
    return f"#{rouge:02x}{vert:02x}{bleu:02x}" if opacite == 255 else "#ffffff"


@lru_cache(maxsize=32)
def initiale(nom: str) -> bytes:
    """Dessine une icône pour un projet qui n'en a aucune : sa première lettre, sur sa couleur.

    Args:
        nom: Nom de l'application.

    Returns:
        Un PNG de 512 points de côté.
    """
    image = Image.new("RGBA", (COTE, COTE), COULEUR)
    police = ImageFont.truetype(POLICES / "NotoSans-Bold.ttf", COTE * 0.6)
    lettre = next((lettre for lettre in nom if lettre.isalnum()), "•").upper()
    ImageDraw.Draw(image).text(
        (COTE / 2, COTE / 2), lettre, fill=encre(COULEUR), font=police, anchor="mm"
    )
    return _ecrire(image)
