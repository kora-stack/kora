"""Petits fichiers d'essai, assez vrais pour être reconnus."""

import io
import struct
import zipfile
import zlib
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.fichiers import genres

PDF = b"%PDF-1.7\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
JPEG = b"\xff\xd8\xff\xe0\0\x10JFIF\0\x01\x01\0\0\x01\0\x01\0\0\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"".join(
    struct.pack(">I", len(contenu)) + nom + contenu + struct.pack(">I", zlib.crc32(nom + contenu))
    for nom, contenu in (
        (b"IHDR", struct.pack(">IIBBBBB", 200, 200, 8, 0, 0, 0, 0)),
        (b"IDAT", zlib.compress(bytes(200 * 201))),
        (b"IEND", b""),
    )
)
"""Un carré noir de 200 points, qui s'ouvre pour de vrai : une icône d'application le demande."""
WEBP = b"RIFF\0\0\0\0WEBPVP8 "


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


def noms_acceptes(visite: TestClient, adresse: str) -> list[str]:
    """Donne deux noms de fichiers qu'un champ accepte, d'après ses propres limites.

    Un module qui ne veut plus que des photos, ou un seul fichier, garde ainsi ses tests.

    Args:
        visite: Navigateur de qui a le droit d'envoyer.
        adresse: Où le champ reçoit ses fichiers.

    Returns:
        « page 1.pdf » et « page 2.pdf », avec la fin du premier genre accepté. Un seul nom si le
        champ ne reçoit qu'un fichier.
    """
    regles = visite.get(adresse).json()
    fin = regles["genres"][0]["extensions"][0]
    return [f"page {rang}{fin}" for rang in range(1, min(regles["nombre"], 2) + 1)]


def envoyer(visite: TestClient, adresse: str, nom: str | None = None) -> dict[str, Any]:
    """Envoie un fichier d'essai, comme le fait la page dès qu'on le choisit.

    Args:
        visite: Navigateur de qui a le droit de l'envoyer.
        adresse: Où le champ reçoit ses fichiers : « FICHIERS », dans la fabrique du module.
        nom: Nom du fichier. Son extension choisit le contenu. Sans lui, le premier que rend
            « noms_acceptes ».

    Returns:
        Le fichier, tel que l'API le rend. Son « id » va dans la saisie.
    """
    nom = nom or noms_acceptes(visite, adresse)[0]
    reponse = visite.post(adresse, **corps_du_fichier(nom))
    assert reponse.status_code == 201, reponse.text
    return reponse.json()


def corps_du_fichier(nom: str) -> dict[str, Any]:
    """Donne le corps d'un envoi, sans l'envoyer. Pour un envoi qui doit être refusé.

    Args:
        nom: Nom du fichier. Une extension inconnue vaut un PDF.

    Returns:
        « content » et « headers », à donner à « post ».
    """
    extension = "." + nom.rpartition(".")[2].lower()
    connus = (genre.mime for genre in genres.PAR_MIME.values() if extension in genre.extensions)
    mime = next(connus, genres.PDF.mime)
    # Un en-tête n'admet pas les accents : la page écrit le nom de la même façon.
    entetes = {"Content-Type": mime, "X-Nom-Du-Fichier": quote(nom)}
    return {"content": fichier_d_essai(mime)[1], "headers": entetes}


def fichier_d_essai(mime: str) -> tuple[str, bytes]:
    """Donne un fichier d'un genre, que l'application accepte.

    Args:
        mime: Le genre, comme « application/pdf ».

    Returns:
        Son nom et son contenu.

    Raises:
        LookupError: Ce genre n'a pas encore d'exemple ici.
    """
    texte = "Numéro;Montant\nF-1;12,50\n".encode()
    contenus = {
        genres.PDF: PDF,
        genres.JPEG: JPEG,
        genres.PNG: PNG,
        genres.WEBP: WEBP,
        genres.WORD: document("word/document.xml"),
        genres.EXCEL: document("xl/workbook.xml"),
        genres.ODT: archive({"mimetype": genres.ODT.mime}),
        genres.ODS: archive({"mimetype": genres.ODS.mime}),
        genres.TEXTE: texte,
        genres.CSV: texte,
    }
    genre = genres.PAR_MIME[mime]
    return f"essai{genre.extensions[0]}", contenus[genre]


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
