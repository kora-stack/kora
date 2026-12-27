"""Une photo ne dit plus où elle a été prise, et reste la même image."""

import struct
import zlib
from pathlib import Path

import pytest

from app.fichiers import genres, photo
from app.fichiers.genres import FichierRefuseError, Genre
from tests.fichiers import JPEG, PDF, photo_situee

SIGNE_PNG = b"\x89PNG\r\n\x1a\n"
SENS = b"MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
"""Ce qui dit seulement qu'une photo est couchée."""


def nettoyer(tmp_path: Path, contenu: bytes, genre: Genre) -> bytes:
    """Nettoie une photo.

    Args:
        tmp_path: Dossier temporaire du test.
        contenu: La photo.
        genre: Son genre.

    Returns:
        Ce qui en reste.
    """
    fichier = tmp_path / "photo"
    fichier.write_bytes(contenu)
    change = photo.nettoyer(fichier, genre)
    assert change == (fichier.read_bytes() != contenu)
    return fichier.read_bytes()


@pytest.mark.parametrize("petit", [False, True])
def test_jpeg(tmp_path: Path, *, petit: bool) -> None:
    propre = nettoyer(tmp_path, photo_situee(6, petit=petit), genres.JPEG)
    assert b"GPS" not in propre
    for garde in (b"ICC_PROFILE", b"tables", b"points", b"abc\xff\0d\xff\xd0ef\xff\xd9"):
        assert garde in propre
    # « JFIF » reste en premier, et la photo garde son sens.
    assert propre.startswith(JPEG[:-2] + b"\xff\xe1")
    assert b"\x01\x12\0\x03\0\0\0\x01\0\x06" in propre
    # La nettoyer encore ne change plus rien.
    assert nettoyer(tmp_path, propre, genres.JPEG) == propre


@pytest.mark.parametrize("sens", [1, 0, 9])
def test_un_sens_ordinaire_ou_faux_ne_s_ecrit_pas(tmp_path: Path, sens: int) -> None:
    assert b"Exif" not in nettoyer(tmp_path, photo_situee(sens), genres.JPEG)


def bloc_png(nom: bytes, contenu: bytes = b"") -> bytes:
    """Écrit un bloc de PNG.

    Args:
        nom: Son nom.
        contenu: Son contenu.

    Returns:
        Le bloc.
    """
    controle = struct.pack(">I", zlib.crc32(nom + contenu))
    return struct.pack(">I", len(contenu)) + nom + contenu + controle


def test_png(tmp_path: Path) -> None:
    debut, image = SIGNE_PNG + bloc_png(b"IHDR", b"0" * 13), bloc_png(b"IDAT", b"points")
    caches = bloc_png(b"eXIf", b"GPS") + bloc_png(b"iTXt", b"GPS") + bloc_png(b"tIME", b"GPS")
    fin = bloc_png(b"IEND")
    assert nettoyer(tmp_path, debut + caches + image + fin + b"GPS", genres.PNG) == (
        debut + image + fin
    )


def bloc_webp(nom: bytes, contenu: bytes) -> bytes:
    """Écrit un bloc de WebP.

    Args:
        nom: Son nom.
        contenu: Son contenu.

    Returns:
        Le bloc.
    """
    return nom + struct.pack("<I", len(contenu)) + contenu + b"\0" * (len(contenu) % 2)


def test_png_et_webp_gardent_leur_sens(tmp_path: Path) -> None:
    # Sans sa marque, le renseignement d'un téléphone est celui des deux autres formats.
    situee = photo_situee()
    debut = situee.index(b"Exif\0\0") + 6
    exif = situee[debut : situee.index(b"-4.00") + 5]

    fin = bloc_png(b"IEND")
    propre = nettoyer(tmp_path, SIGNE_PNG + bloc_png(b"eXIf", exif) + fin, genres.PNG)
    assert b"GPS" not in propre
    assert propre == SIGNE_PNG + bloc_png(b"eXIf", SENS) + fin

    corps = b"WEBP" + bloc_webp(b"VP8X", b"\x0c" + b"\0" * 9)
    avant = corps + bloc_webp(b"EXIF", b"Exif\0\0" + exif)
    propre = nettoyer(tmp_path, b"RIFF" + struct.pack("<I", len(avant)) + avant, genres.WEBP)
    assert propre[12:] == bloc_webp(b"VP8X", b"\x08" + b"\0" * 9) + bloc_webp(b"EXIF", SENS)
    assert nettoyer(tmp_path, propre, genres.WEBP) == propre


def test_webp(tmp_path: Path) -> None:
    def ecrire(drapeaux: int, *blocs: bytes) -> bytes:
        """Écrit un WebP.

        Args:
            drapeaux: Ce que l'image annonce contenir.
            *blocs: Ses blocs, après le premier.

        Returns:
            L'image.
        """
        corps = b"WEBP" + bloc_webp(b"VP8X", bytes([drapeaux]) + b"\0" * 9) + b"".join(blocs)
        return b"RIFF" + struct.pack("<I", len(corps)) + corps

    image = bloc_webp(b"VP8 ", b"points!")
    avant = ecrire(0b0010_1100, image, bloc_webp(b"EXIF", b"GPS"), bloc_webp(b"XMP ", b"GPS"))
    assert nettoyer(tmp_path, avant + b"GPS", genres.WEBP) == ecrire(0b0010_0000, image)


@pytest.mark.parametrize(
    ("contenu", "genre"),
    [
        (photo_situee()[:-20], genres.JPEG),
        (JPEG[:-2], genres.JPEG),
        (JPEG[:-2] + b"\xff\xe1\xff\xff", genres.JPEG),
        (JPEG[:-2] + b"abc", genres.JPEG),
        (SIGNE_PNG + bloc_png(b"IHDR"), genres.PNG),
        (SIGNE_PNG + b"\xff\xff\xff\xffIDAT", genres.PNG),
        (b"RIFF\xff\0\0\0WEBPVP8 ", genres.WEBP),
        (b"RIFF\x0c\0\0\0WEBPVP8 \xff\0\0\0", genres.WEBP),
    ],
)
def test_une_image_abimee_est_refusee(tmp_path: Path, contenu: bytes, genre: Genre) -> None:
    with pytest.raises(FichierRefuseError, match="abîmée"):
        nettoyer(tmp_path, contenu, genre)


def test_un_autre_genre_ne_change_pas(tmp_path: Path) -> None:
    assert nettoyer(tmp_path, PDF, genres.PDF) == PDF
