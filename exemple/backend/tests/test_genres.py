"""Le genre d'un fichier se lit dans son contenu, et son nom ne trompe personne."""

import io
import zipfile
from pathlib import Path

import pytest

from app.fichiers import genres
from app.fichiers.genres import FichierRefuseError, Genre, reconnaitre
from tests.conftest import pytest_make_parametrize_id
from tests.fichiers import JPEG, PDF, PNG, archive, document


@pytest.mark.parametrize(
    ("nom", "contenu", "genre", "garde"),
    [
        ("Facture n° 12.pdf", PDF, genres.PDF, "Facture n° 12.pdf"),
        ("SCAN.PDF", PDF, genres.PDF, "SCAN.pdf"),
        ("photo.jpeg", JPEG, genres.JPEG, "photo.jpeg"),
        ("image.png", PNG, genres.PNG, "image.png"),
        ("image.webp", b"RIFF\0\0\0\0WEBPVP8 ", genres.WEBP, "image.webp"),
        ("lettre.docx", document("word/document.xml"), genres.WORD, "lettre.docx"),
        ("prix.xlsx", document("xl/workbook.xml"), genres.EXCEL, "prix.xlsx"),
        ("lettre.odt", archive({"mimetype": genres.ODT.mime}), genres.ODT, "lettre.odt"),
        ("prix.ods", archive({"mimetype": genres.ODS.mime}), genres.ODS, "prix.ods"),
        ("notes.txt", "Awa a payé\r\n".encode(), genres.TEXTE, "notes.txt"),
        # Excel, en français, écrit encore souvent ainsi.
        ("clients.csv", "Prénom;Reçu\n".encode("cp1252"), genres.CSV, "clients.csv"),
        # « Texte Unicode », d'Excel ou du Bloc-notes.
        ("clients.csv", "Prénom\tReçu\n".encode("utf-16"), genres.CSV, "clients.csv"),
        ("notes.txt", b"\xfe\xff" + "Payé".encode("utf-16-be"), genres.TEXTE, "notes.txt"),
        # Word en ligne numérote parfois sa partie principale.
        ("lettre.docx", document("word/document2.xml"), genres.WORD, "lettre.docx"),
        # Un nom sans fin, ou qui ne dit rien de connu, est complété.
        ("scan", PDF, genres.PDF, "scan.pdf"),
        ("facture.2026", PDF, genres.PDF, "facture.2026.pdf"),
        ("", JPEG, genres.JPEG, "fichier.jpg"),
        # Un téléphone convertit une photo sans changer son nom.
        ("IMG_2.HEIC", JPEG, genres.JPEG, "IMG_2.jpg"),
        # Un nom n'est jamais un chemin, et rien n'y est caché.
        ("../../etc/passwd.pdf", PDF, genres.PDF, "passwd.pdf"),
        ("C:\\Users\\Awa\\scan.pdf", PDF, genres.PDF, "scan.pdf"),
        ("facture\u202efdp.exe", PDF, genres.PDF, "facturefdp.exe.pdf"),
        ('a<b>:"c"\0\n.pdf', PDF, genres.PDF, "a_b___c_.pdf"),
        ("é" * 300 + ".pdf", PDF, genres.PDF, "é" * 146 + ".pdf"),
    ],
)
def test_reconnaitre(tmp_path: Path, nom: str, contenu: bytes, genre: Genre, garde: str) -> None:
    fichier = tmp_path / "recu"
    fichier.write_bytes(contenu)
    assert reconnaitre(fichier, nom) == (genre, garde)


@pytest.mark.parametrize(
    ("nom", "contenu", "phrase"),
    [
        ("vide.pdf", b"", "vide"),
        ("faux.pdf", b"<script>alert(1)</script>", "n'en est pas un"),
        ("faux.pdf", JPEG, "autre genre : image JPEG"),
        ("page.html", b"<script>alert(1)</script>", "pas accepté"),
        ("logo.svg", b"<svg onload='alert(1)'/>", "pas accepté"),
        ("programme.exe", b"MZ\x90\0", "pas accepté"),
        ("film.mp4", b"\0\0\0\x18ftypisom\0\0\0\0", "pas accepté"),
        ("notes.txt", b"a\0b", "n'en est pas un"),
        ("notes.txt", b"\xff\xfea\0\1\0", "n'en est pas un"),
        ("notes.txt", b"\xff\xfea", "n'en est pas un"),
        ("ancien.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ancien format"),
        ("IMG_1.HEIC", b"\0\0\0\x18ftypheic\0\0\0\0mif1heic", "format HEIC"),
        ("IMG_1.HEIC", b"abc", "n'en est pas un"),
        ("tout.zip", archive({"a.txt": "a"}), "pas accepté"),
        ("coupe.docx", document("word/document.xml")[:60], "n'en est pas un"),
        ("sans fin.docx", b"PK\x03\x04", "n'en est pas un"),
        ("macro.docx", document("word/document.xml", "word/vbaProject.bin"), "macro"),
        ("macro.ods", archive({"mimetype": genres.ODS.mime, "Basic/a.xml": ""}), "macro"),
        # Un classeur binaire peut porter des macros sans le montrer.
        ("prix.xlsb", document("xl/workbook.bin"), "pas accepté"),
    ],
)
def test_refuser(tmp_path: Path, nom: str, contenu: bytes, phrase: str) -> None:
    fichier = tmp_path / "recu"
    fichier.write_bytes(contenu)
    with pytest.raises(FichierRefuseError, match=phrase):
        reconnaitre(fichier, nom)


def test_un_champ_peut_en_accepter_moins(tmp_path: Path) -> None:
    fichier = tmp_path / "recu"
    fichier.write_bytes(PDF)
    with pytest.raises(FichierRefuseError, match="image JPEG, image PNG"):
        reconnaitre(fichier, "scan.pdf", genres.IMAGES)


def test_une_archive_a_la_table_enorme_n_est_pas_lue(tmp_path: Path) -> None:
    fichier = tmp_path / "recu"
    sortie = io.BytesIO()
    with zipfile.ZipFile(sortie, "w") as ecrite:
        for rang in range(40):
            ecrite.writestr(f"{rang}{'a' * 60_000}", "")
        ecrite.writestr("[Content_Types].xml", "")
        ecrite.writestr("word/document.xml", "")
    fichier.write_bytes(sortie.getvalue())
    with pytest.raises(FichierRefuseError, match="n'en est pas un"):
        reconnaitre(fichier, "gros.docx")


@pytest.mark.parametrize("methode", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, zipfile.ZIP_DEFLATED])
def test_rien_n_est_decompresse(tmp_path: Path, methode: int) -> None:
    # Un gigaoctet tiendrait dans 867 octets : le lire arrêterait le service.
    fichier = tmp_path / "recu"
    fichier.write_bytes(archive({"mimetype": genres.ODT.mime}, methode))
    with pytest.raises(FichierRefuseError, match="n'en est pas un"):
        reconnaitre(fichier, "lettre.odt")


def test_une_seconde_table_cachee_n_est_pas_lue(tmp_path: Path) -> None:
    fichier = tmp_path / "recu"
    contenu = document("word/document.xml")
    fin = contenu.rindex(b"PK\x05\x06")
    # Le repère d'une grande archive, qui mène à une autre table que celle annoncée.
    repere = b"PK\x06\x07" + b"\0" * 16
    fichier.write_bytes(contenu[:fin] + repere + contenu[fin:])
    with pytest.raises(FichierRefuseError, match="n'en est pas un"):
        reconnaitre(fichier, "gros.docx")


def test_le_nom_d_un_cas_ne_cite_pas_ses_octets() -> None:
    assert pytest_make_parametrize_id(archive({"a": ""}), "contenu") == "contenu"
    assert pytest_make_parametrize_id("scan.pdf", "nom") is None
