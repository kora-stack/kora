"""Petits fichiers d'essai, assez vrais pour être reconnus."""

import io
import struct
import zipfile
from collections.abc import Mapping

PDF = b"%PDF-1.7\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0\0\x10JFIF\0\x01\x01\0\0\x01\0\x01\0\0\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"


def archive(entrees: Mapping[str, str], methode: int = zipfile.ZIP_STORED) -> bytes:
    """Écrit une archive ZIP.

    Args:
        entrees: Le contenu de chaque entrée, par nom.
        methode: Façon de compresser. Aucune au départ.

    Returns:
        L'archive.
    """
    sortie = io.BytesIO()
    with zipfile.ZipFile(sortie, "w", methode) as ecrite:
        for nom, contenu in entrees.items():
            ecrite.writestr(nom, contenu)
    return sortie.getvalue()


def document(*noms: str) -> bytes:
    """Écrit un document de Word ou d'Excel réduit à ses noms.

    Args:
        *noms: Ses entrées, comme « word/document.xml ».

    Returns:
        Le document.
    """
    return archive({"[Content_Types].xml": "", **dict.fromkeys(noms, "")})


def photo_situee(sens: int = 6, *, petit: bool = False) -> bytes:
    """Écrit une photo de téléphone : sa position, son appareil, et une seconde image cachée.

    Args:
        sens: Son sens, de 1 à 8.
        petit: Écrit les nombres comme certains téléphones, dernier octet en premier.

    Returns:
        La photo. Tout ce qui doit en partir contient « GPS ».
    """
    ordre = "<" if petit else ">"
    exif = b"Exif\0\0" + (b"II" if petit else b"MM") + struct.pack(ordre + "HI", 42, 8)
    exif += struct.pack(ordre + "HHHI4sHHIHH", 2, 0x010F, 2, 4, b"GPS\0", 0x0112, 3, 1, sens, 0)
    exif += struct.pack(ordre + "I", 0) + b"GPS 5.35, -4.00"
    return b"".join(
        (
            JPEG[:-2],
            _partie(0xE1, exif),
            _partie(0xE1, b"http://ns.adobe.com/xap/1.0/\0<GPS/>"),
            _partie(0xE2, b"ICC_PROFILE\0couleurs"),
            _partie(0xE2, b"MPF\0GPS"),
            _partie(0xFE, b"GPS"),
            _partie(0xDB, b"tables"),
            _partie(0xDA, b"points"),
            b"abc\xff\0d\xff\xd0ef\xff\xd9",
            b"film GPS",
        )
    )


def _partie(marque: int, contenu: bytes) -> bytes:
    """Écrit une partie d'un JPEG.

    Args:
        marque: Sa marque.
        contenu: Son contenu.

    Returns:
        La partie.
    """
    return bytes((0xFF, marque)) + struct.pack(">H", len(contenu) + 2) + contenu
