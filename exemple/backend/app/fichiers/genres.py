"""Genre d'un fichier, lu dans son contenu.

Le nom et le type annoncés viennent du navigateur : une page piégée peut s'appeler
« facture.pdf ». Ce fichier ne connaît ni la base ni le web.
"""

import codecs
import re
import struct
import unicodedata
import zipfile
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

LONGUEUR_DU_NOM = 150
"""Caractères gardés d'un nom. Un nom plus long ne s'enregistre pas sous Windows une fois rangé
dans quelques dossiers."""

_MORCEAU = 1_048_576
_INTERDITS = bytes({*range(32), 127} - {*b"\t\n\r\f"})
"""Octets qu'aucun texte ne contient."""

_UTF_16 = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_WORD, _EXCEL = re.compile(r"word/document\d*\.xml"), re.compile(r"xl/workbook\d*\.xml")
"""Partie principale d'un document. Word en ligne la numérote parfois."""

_FIN_D_ARCHIVE = struct.Struct("<4s4H2LH")
_LONG_MIME = 100
_REPERTOIRE = 2_097_152
"""Octets lus au plus dans la table d'une archive. Un document en a quelques milliers ; une table
énorme remplirait la mémoire."""


class FichierRefuseError(Exception):
    """Un fichier ne convient pas. Le message est pour la personne."""


@dataclass(frozen=True, slots=True)
class Genre:
    """Un genre de fichier accepté.

    Attributes:
        nom: Son nom pour une personne, comme « image JPEG ».
        mime: Son nom pour un navigateur.
        extensions: Fins de nom qui lui vont. La première complète un nom qui n'en a pas.
        montrable: Vrai si tout navigateur sait le montrer, sans danger.
    """

    nom: str
    mime: str
    extensions: tuple[str, ...]
    montrable: bool = False


PDF = Genre("PDF", "application/pdf", (".pdf",), montrable=True)
JPEG = Genre("image JPEG", "image/jpeg", (".jpg", ".jpeg", ".jfif"), montrable=True)
PNG = Genre("image PNG", "image/png", (".png",), montrable=True)
WEBP = Genre("image WebP", "image/webp", (".webp",), montrable=True)
_OOXML = "application/vnd.openxmlformats-officedocument."
WORD = Genre("Word", _OOXML + "wordprocessingml.document", (".docx",))
EXCEL = Genre("Excel", _OOXML + "spreadsheetml.sheet", (".xlsx",))
_ODF = "application/vnd.oasis.opendocument."
ODT = Genre("OpenDocument texte", _ODF + "text", (".odt",))
ODS = Genre("OpenDocument tableur", _ODF + "spreadsheet", (".ods",))
TEXTE = Genre("texte", "text/plain", (".txt",))
CSV = Genre("CSV", "text/csv", (".csv",))

IMAGES = (JPEG, PNG, WEBP)
BUREAUTIQUE = (WORD, EXCEL, ODT, ODS)
TOUS = (PDF, *IMAGES, *BUREAUTIQUE, TEXTE, CSV)
"""Sans HTML ni SVG, qui peuvent porter un programme."""

PAR_MIME = {genre.mime: genre for genre in TOUS}

_FINS_HEIC = (".heic", ".heif")
_MARQUES_HEIC = (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1")


def reconnaitre(fichier: Path, nom: str, acceptes: Collection[Genre] = TOUS) -> tuple[Genre, str]:
    """Dit ce qu'est un fichier, et comment le nommer.

    Lit le fichier entier si c'est un texte : à appeler hors de la boucle de l'application.

    Args:
        fichier: Le fichier reçu.
        nom: Le nom annoncé.
        acceptes: Genres permis.

    Returns:
        Son genre, et un nom sans piège, dont la fin dit ce genre.

    Raises:
        FichierRefuseError: Son genre est inconnu ou pas permis, son nom en annonce un autre, ou il
            porte un programme.
    """
    propre = _nettoyer(nom)
    fin = PurePosixPath(propre).suffix.lower()
    # L'iPhone convertit une photo en JPEG sans toujours changer son nom.
    annonce = next((g for g in TOUS if fin in g.extensions), JPEG if fin in _FINS_HEIC else None)
    genre = _lire_le_genre(fichier, fin)
    if genre is None and annonce is not None:
        raise FichierRefuseError(
            f"Ce fichier s'appelle « {fin} », mais n'en est pas un, ou il est abîmé."
        )
    if genre is None or genre not in acceptes:
        raise FichierRefuseError(
            "Ce genre de fichier n'est pas accepté ici. Envoyez l'un de ceux-ci : "
            + ", ".join(accepte.nom for accepte in acceptes)
            + "."
        )
    if annonce is None:
        return genre, _finir(propre, genre)
    if annonce is genre and fin in genre.extensions:
        return genre, _finir(propre[: -len(fin)], genre, fin)
    if annonce in IMAGES and genre in IMAGES:
        return genre, _finir(propre[: -len(fin)], genre)
    raise FichierRefuseError(
        f"Ce fichier s'appelle « {fin} », mais son contenu est d'un autre genre : {genre.nom}."
    )


def _nettoyer(nom: str) -> str:
    """Retire d'un nom ce qui tromperait une personne ou un disque.

    Args:
        nom: Le nom annoncé, parfois avec son dossier.

    Returns:
        Le nom seul. Vide s'il n'en reste rien.
    """
    seul = unicodedata.normalize("NFC", nom).replace("\\", "/").rpartition("/")[2]
    # « Cf » contient le caractère qui fait lire « fdp.exe » à l'envers.
    visible = "".join(c for c in seul if unicodedata.category(c)[0] != "C")
    # Interdits dans un nom sous Windows, où ce fichier sera peut-être téléchargé.
    return "".join("_" if c in '<>:"|?*' else c for c in visible).strip(" .")


def _finir(debut: str, genre: Genre, fin: str | None = None) -> str:
    """Compose un nom qui dit le genre du fichier, assez court.

    Args:
        debut: Le nom sans sa fin.
        genre: Genre du fichier.
        fin: Fin du nom, ou None pour celle du genre.

    Returns:
        Le nom.
    """
    fin = fin or genre.extensions[0]
    return (debut[: LONGUEUR_DU_NOM - len(fin)].strip(" .") or "fichier") + fin


def _lire_le_genre(fichier: Path, fin: str) -> Genre | None:
    """Lit le genre d'un fichier dans son contenu.

    Args:
        fichier: Le fichier.
        fin: Fin de son nom. Elle ne sert que pour un texte : rien d'autre ne distingue un CSV.

    Returns:
        Son genre, ou None s'il n'est pas de TOUS.

    Raises:
        FichierRefuseError: Il est vide, d'un ancien format, ou porte un programme.
    """
    with fichier.open("rb") as entree:
        debut = entree.read(64)
    if not debut:
        raise FichierRefuseError("Ce fichier est vide.")
    if debut.startswith(b"\xd0\xcf\x11\xe0"):
        raise FichierRefuseError(
            "Ce document est dans un ancien format, ou protégé par un mot de passe. "
            "Enregistrez-le en « .docx », « .xlsx » ou PDF, sans mot de passe."
        )
    for signature, genre in (
        (b"%PDF-", PDF),
        (b"\xff\xd8\xff", JPEG),
        (b"\x89PNG\r\n\x1a\n", PNG),
    ):
        if debut.startswith(signature):
            return genre
    if debut[:4] == b"RIFF" and debut[8:12] == b"WEBP":
        return WEBP
    if debut[4:8] == b"ftyp" and debut[8:12] in _MARQUES_HEIC:
        # Le lire demanderait un décodeur sous licence GPL, ou qui n'est plus maintenu.
        raise FichierRefuseError(
            "Cette photo est au format HEIC de l'iPhone, que peu d'ordinateurs savent ouvrir. "
            "Envoyez-la depuis l'iPhone, qui la convertit, ou enregistrez-la en JPEG."
        )
    if debut.startswith(b"PK\x03\x04"):
        return _lire_l_archive(fichier)
    # « page.html » et « logo.svg » sont des textes aussi : leur nom les trahit.
    texte = {"": TEXTE, ".txt": TEXTE, ".csv": CSV}.get(fin)
    return texte if texte and _est_un_texte(fichier) else None


def _est_un_texte(fichier: Path) -> bool:
    """Dit si un fichier n'a que des caractères qui s'écrivent.

    Args:
        fichier: Le fichier.

    Returns:
        Vrai pour un texte, quelle que soit son écriture des accents : Excel n'emploie pas
        toujours la même.
    """
    with fichier.open("rb") as entree:
        if entree.read(2) in _UTF_16:
            return _est_de_l_utf_16(fichier)
        entree.seek(0)
        while morceau := entree.read(_MORCEAU):
            if len(morceau.translate(None, _INTERDITS)) != len(morceau):
                return False
    return True


def _est_de_l_utf_16(fichier: Path) -> bool:
    """Dit si un fichier est un texte dont chaque caractère prend deux octets.

    Args:
        fichier: Le fichier.

    Returns:
        Faux s'il ne se lit pas ainsi, ou contient ce qu'aucun texte ne contient.
    """
    interdits = {chr(octet) for octet in _INTERDITS}
    try:
        with fichier.open(encoding="utf-16", newline="") as entree:
            while morceau := entree.read(_MORCEAU):
                if not interdits.isdisjoint(morceau):
                    return False
    except UnicodeError:
        return False
    return True


def _lire_l_archive(fichier: Path) -> Genre | None:
    """Reconnaît un document de Word, d'Excel ou de LibreOffice, qui est une archive ZIP.

    Rien n'est décompressé : 867 octets peuvent en donner un milliard. LibreOffice écrit exprès son
    genre sans le compresser.

    Args:
        fichier: L'archive.

    Returns:
        Son genre, ou None pour une archive ordinaire.

    Raises:
        FichierRefuseError: Le document porte un programme.
    """
    if not _table_raisonnable(fichier):
        return None
    try:
        with zipfile.ZipFile(fichier) as archive:
            entrees = {entree.filename: entree for entree in archive.infolist()}
            noms, declare = set(entrees), ""
            mime = entrees.get("mimetype")
            if mime and mime.compress_type == zipfile.ZIP_STORED and mime.file_size <= _LONG_MIME:
                declare = archive.read(mime).decode("ascii", "replace")
    except zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, ValueError, EOFError:
        # « RuntimeError » : l'entrée est protégée par un mot de passe.
        return None
    genre = next((genre for genre in (ODT, ODS) if genre.mime == declare), None)
    if genre is None and "[Content_Types].xml" in noms:
        genre = next(
            (
                genre
                for principal, genre in ((_WORD, WORD), (_EXCEL, EXCEL))
                if any(map(principal.fullmatch, noms))
            ),
            None,
        )
    if genre and any(
        nom.lower().endswith("vbaproject.bin") or nom.startswith(("Basic/", "Scripts/"))
        for nom in noms
    ):
        raise FichierRefuseError(
            "Ce document contient un programme (une macro). Enregistrez-le sans macro, ou en PDF."
        )
    return genre


def _table_raisonnable(fichier: Path) -> bool:
    """Dit si la table d'une archive se lit sans remplir la mémoire.

    Args:
        fichier: L'archive.

    Returns:
        Faux si elle est absente ou trop grande.
    """
    with fichier.open("rb") as entree:
        taille = entree.seek(0, 2)
        # La table est annoncée à la fin, avant un commentaire de 65 535 octets au plus.
        entree.seek(max(0, taille - 65_535 - _FIN_D_ARCHIVE.size))
        fin = entree.read()
    place = fin.rfind(b"PK\x05\x06")
    if place < 0 or len(fin) - place < _FIN_D_ARCHIVE.size:
        return False
    # Le repère d'une archive de plus de 4 Go : il mène à une autre table, que celle-ci cacherait.
    if fin[max(0, place - 20) : place].startswith(b"PK\x06\x07"):
        return False
    return _FIN_D_ARCHIVE.unpack_from(fin, place)[5] <= _REPERTOIRE
