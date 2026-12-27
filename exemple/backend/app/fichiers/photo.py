"""Retrait de ce qu'une photo dit sans le montrer : son lieu, sa date, son appareil.

Sinon, la photo d'une facture prise chez soi donne l'adresse de la personne à qui la télécharge.
L'image n'est ni décodée ni recompressée : sa qualité ne change pas, et une image piégée n'atteint
aucun décodeur. Seuls restent son sens et ses couleurs.
"""

import struct
import zlib
from pathlib import Path

from app.fichiers.genres import JPEG, PNG, WEBP, FichierRefuseError, Genre

_ORIENTATION = 0x0112
_ABIMEE = "Cette image est abîmée : elle ne se lit pas jusqu'au bout."

_JFIF, _EXIF, _COULEURS, _ADOBE = b"JFIF\0", b"Exif\0\0", b"ICC_PROFILE\0", b"Adobe"
_BLOCS_PNG = {
    *(b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP"),
    *(b"sBIT", b"bKGD", b"pHYs", b"acTL", b"fcTL", b"fdAT"),
}
"""Ce qui fait l'image. Le reste d'un PNG est du texte, une date ou des renseignements."""
_BLOCS_WEBP = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}
_EXIF_WEBP, _XMP_WEBP = 0b1000, 0b0100
"""Dans « VP8X », ce qui annonce des renseignements."""


def nettoyer(fichier: Path, genre: Genre) -> bool:
    """Retire d'une photo tout ce qui n'est pas l'image. Sans effet sur un autre genre.

    Lit la photo entière en mémoire : à appeler hors de la boucle de l'application.

    Args:
        fichier: La photo, qui est remplacée.
        genre: Son genre, rendu par « genres.reconnaitre ».

    Returns:
        Vrai si le fichier a changé : sa taille et son empreinte aussi.

    Raises:
        FichierRefuseError: L'image est abîmée. La garder serait garder peut-être sa position.
    """
    retirer = {JPEG: _jpeg, PNG: _png, WEBP: _webp}.get(genre)
    if retirer is None:
        return False
    brut = fichier.read_bytes()
    try:
        propre = retirer(brut)
    except IndexError, struct.error, ValueError:
        raise FichierRefuseError(_ABIMEE) from None
    if propre == brut:
        return False
    with fichier.open("r+b") as sortie:
        sortie.write(propre)
        sortie.truncate()
    return True


def _jpeg(brut: bytes) -> bytes:
    """Nettoie un JPEG.

    Ce qui suit la fin de l'image part aussi : certains téléphones y cachent une vidéo, ou une
    seconde photo avec sa propre position.

    Args:
        brut: L'image.

    Returns:
        L'image nettoyée.

    Raises:
        ValueError: Elle est abîmée.
    """
    propre, sens, place = bytearray(b"\xff\xd8"), 1, 2
    while True:
        if brut[place] != 0xFF:
            raise ValueError
        marque = brut[place + 1]
        if marque == 0xFF:
            # Du remplissage, permis entre deux parties.
            place += 1
            continue
        if marque == 0xD9:
            propre += b"\xff\xd9"
            break
        (longueur,) = struct.unpack_from(">H", brut, place + 2)
        fin = place + 2 + longueur
        partie = brut[place:fin]
        if longueur < 2 or fin > len(brut):
            raise ValueError
        contenu = partie[4:]
        if marque == 0xE1 and contenu.startswith(_EXIF):
            sens = _lire_le_sens(contenu[len(_EXIF) :])
        elif _se_garde(marque, contenu):
            propre += partie
        place = fin
        if marque == 0xDA:
            fin = _fin_des_points(brut, place)
            propre += brut[place:fin]
            place = fin
    if sens != 1:
        # Après « JFIF », que la norme veut en premier.
        debut = 2
        if propre.startswith(b"\xff\xe0", 2):
            debut = 4 + struct.unpack_from(">H", propre, 4)[0]
        tiff = _EXIF + _ecrire_le_sens(sens)
        propre[debut:debut] = b"\xff\xe1" + struct.pack(">H", 2 + len(tiff)) + tiff
    return bytes(propre)


def _se_garde(marque: int, contenu: bytes) -> bool:
    """Dit si une partie d'un JPEG sert à le montrer.

    Args:
        marque: Sa marque.
        contenu: Son contenu.

    Returns:
        Faux pour un commentaire, ou pour ce qu'un appareil ou un logiciel a ajouté.
    """
    if marque == 0xFE:
        return False
    if 0xE0 <= marque <= 0xEF:
        # Sans les couleurs et la marque d'Adobe, l'image changerait de teinte.
        gardees = {0xE0: _JFIF, 0xE2: _COULEURS, 0xEE: _ADOBE}
        return marque in gardees and contenu.startswith(gardees[marque])
    return True


def _fin_des_points(brut: bytes, place: int) -> int:
    """Trouve la fin des points d'une image JPEG.

    Args:
        brut: L'image.
        place: Leur début.

    Returns:
        La place de la partie suivante.

    Raises:
        ValueError: Il n'y en a pas : l'image est coupée.
    """
    while True:
        place = brut.index(b"\xff", place)
        suivant = brut[place + 1]
        # « FF 00 » est un point, et « D0 » à « D7 » de simples repères.
        if suivant and not 0xD0 <= suivant <= 0xD7 and suivant != 0xFF:
            return place
        place += 1 if suivant == 0xFF else 2


def _lire_le_sens(tiff: bytes) -> int:
    """Lit le sens d'une photo : un téléphone tenu debout la garde souvent couchée.

    Args:
        tiff: Ses renseignements.

    Returns:
        Un nombre de 1 à 8, ou 1 s'il manque ou ne se lit pas.
    """
    ordre = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if ordre is None:
        return 1
    try:
        (table,) = struct.unpack_from(ordre + "I", tiff, 4)
        (nombre,) = struct.unpack_from(ordre + "H", tiff, table)
        for rang in range(nombre):
            place = table + 2 + 12 * rang
            cle, _, _, valeur = struct.unpack_from(ordre + "HHIH", tiff, place)
            if cle == _ORIENTATION:
                return valeur if 1 <= valeur <= 8 else 1
    except struct.error:
        return 1
    return 1


def _ecrire_le_sens(sens: int) -> bytes:
    """Écrit des renseignements qui ne disent que le sens d'une photo.

    Args:
        sens: Le sens, de 2 à 8.

    Returns:
        Les renseignements, à mettre dans la partie qui leur revient.
    """
    return struct.pack(">2sHIHHHIHHI", b"MM", 42, 8, 1, _ORIENTATION, 3, 1, sens, 0, 0)


def _png(brut: bytes) -> bytes:
    """Nettoie un PNG.

    Args:
        brut: L'image.

    Returns:
        L'image nettoyée. Ce qui suit sa fin part aussi.

    Raises:
        ValueError: Elle est abîmée.
    """
    propre, place, nom = bytearray(brut[:8]), 8, b""
    while nom != b"IEND":
        longueur, nom = struct.unpack_from(">I4s", brut, place)
        # La longueur, le nom, le contenu, puis quatre octets de contrôle.
        fin = place + 12 + longueur
        if fin > len(brut):
            raise ValueError
        if nom in _BLOCS_PNG:
            propre += brut[place:fin]
        elif nom == b"eXIf" and (sens := _lire_le_sens(brut[place + 8 : fin - 4])) != 1:
            bloc = nom + _ecrire_le_sens(sens)
            propre += struct.pack(">I", len(bloc) - 4) + bloc + struct.pack(">I", zlib.crc32(bloc))
        place = fin
    return bytes(propre)


def _webp(brut: bytes) -> bytes:
    """Nettoie un WebP.

    Args:
        brut: L'image.

    Returns:
        L'image nettoyée. Ce qui suit sa fin part aussi.

    Raises:
        ValueError: Elle est abîmée.
    """
    total = struct.unpack_from("<I", brut, 4)[0] + 8
    if total > len(brut):
        raise ValueError
    blocs, place, sens = bytearray(), 12, 1
    while place < total:
        nom, longueur = struct.unpack_from("<4sI", brut, place)
        # Un contenu de longueur impaire est suivi d'un octet vide.
        fin = place + 8 + longueur + longueur % 2
        if fin > total:
            raise ValueError
        if nom in _BLOCS_WEBP:
            blocs += brut[place:fin]
        elif nom == b"EXIF":
            sens = _lire_le_sens(brut[place + 8 : fin].removeprefix(_EXIF))
        place = fin
    if blocs.startswith(b"VP8X"):
        blocs[8] &= ~(_EXIF_WEBP | _XMP_WEBP)
        if sens != 1:
            blocs[8] |= _EXIF_WEBP
            tiff = _ecrire_le_sens(sens)
            blocs += b"EXIF" + struct.pack("<I", len(tiff)) + tiff
    return b"RIFF" + struct.pack("<I", 4 + len(blocs)) + b"WEBP" + bytes(blocs)
