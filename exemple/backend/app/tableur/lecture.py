"""Lire un fichier Excel reçu d'une personne, sans se fier à lui.

Un fichier « .xlsx » est une archive : 5 Mo peuvent en contenir mille fois plus, une case remplie
tout en bas de la feuille en réserve des millions, et un long texte peut être cité cent mille fois.
Tout est donc mesuré d'abord, morceau par morceau. Le logiciel qui le lit ne reçoit ensuite que ce
qui a été mesuré : une image, ou un morceau maquillé, n'arrive pas jusqu'à lui.
"""

import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from typing import IO
from xml.parsers import expat

from python_calamine import CalamineError, CalamineWorkbook

TAILLE_MAXIMALE = 5 * 1024 * 1024
"""Octets d'un fichier reçu, au plus."""

_DEPLIE = 60 * 1024 * 1024
"""Octets de tout ce que l'archive contient, au plus."""

_CASES = 1_000_000
"""Cases de toutes les feuilles, de la première à la plus lointaine, vides comprises."""

_LETTRES = 40_000_000
"""Lettres de toutes les cases réunies."""

_BALISES = 4_000_000
"""Balises de tous les morceaux réunis. Une case en a deux, et un texte partagé deux aussi."""

_PROFONDEUR = 64
"""Balises ouvertes l'une dans l'autre. Excel n'en écrit pas dix."""

_ATTENTE = 1024 * 1024
"""Octets d'une seule balise. Le lecteur la garde en entier tant qu'elle n'est pas finie."""

_MORCEAU = 256 * 1024
_CHIFFRES = 10
_PLACE = re.compile("([A-Z]{1,3})([1-9][0-9]{0,6})")

type Feuille = Sequence[Sequence[object]]
"""Les cases d'une feuille, ligne par ligne. La première est celle des titres."""


_TROP_LOURD = (
    "Ce fichier est trop lourd une fois ouvert. Copiez le tableau seul, sans image ni autre "
    "feuille, dans un nouveau fichier."
)


class FichierRefuseError(Exception):
    """Ce fichier ne peut pas être lu. Le message dit pourquoi, et quoi faire."""


def ouvrir(contenu: bytes) -> dict[str, Feuille]:
    """Lit un fichier « .xlsx » reçu.

    Le calcul peut prendre une seconde : à appeler par « asyncio.to_thread » depuis une route.

    Args:
        contenu: Le fichier.

    Returns:
        Les cases de chaque feuille, par nom, dans l'ordre du fichier. Une case vide vaut un texte
        vide, et une formule son dernier résultat.

    Raises:
        FichierRefuseError: Ce n'est pas un « .xlsx », il est abîmé, ou il est démesuré.
    """
    if len(contenu) > TAILLE_MAXIMALE:
        raise FichierRefuseError("Ce fichier dépasse 5 Mo. Partagez-le en plusieurs.")
    try:
        with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
            mesure = _Mesure().mesurer(archive)
        classeur = CalamineWorkbook.from_filelike(mesure)
        return {
            # Sans « skip_empty_area », un tableau qui commence plus bas perdrait ses numéros de
            # ligne, et une faute serait montrée au mauvais endroit.
            nom: classeur.get_sheet_by_name(nom).to_python(skip_empty_area=False)
            for nom in classeur.sheet_names
        }
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        CalamineError,
        expat.ExpatError,
        # Une archive chiffrée, ou compressée d'une façon que Python ne connaît pas.
        RuntimeError,
        EOFError,
        ValueError,
        OSError,
    ) as erreur:
        # Un mot de passe change le fichier du tout au tout : ce n'est plus une archive.
        raise FichierRefuseError(
            "Ce fichier ne se lit pas. Il faut un classeur Excel « .xlsx », sans mot de passe : "
            "ouvrez-le dans votre tableur, puis enregistrez-le dans ce format."
        ) from erreur


class _Mesure:
    """Ce qu'un fichier prendrait en mémoire, compté sans rien en garder."""

    def __init__(self) -> None:
        """Commence à zéro."""
        self._deplie = self._cases = self._lettres = self._balises = 0
        # Longueur de chaque texte partagé, et nombre de fois où une case le cite.
        self._textes: list[int] = []
        self._cites: dict[int, int] = {}
        self._feuille()

    def _feuille(self) -> None:
        """Commence un membre de l'archive, qui est peut-être une feuille."""
        self._rang = self._colonne = self._bas = self._droite = self._profondeur = 0
        self._partage = self._dans_valeur = self._remplie = False
        self._formule = self._calculee = False
        self._valeur = ""
        self._texte = 0

    def mesurer(self, archive: zipfile.ZipFile) -> io.BytesIO:
        """Contrôle qu'une archive tient en mémoire, une fois lue.

        Args:
            archive: Le fichier.

        Returns:
            La même archive, avec les seuls morceaux mesurés. C'est elle qu'il faut lire.

        Raises:
            FichierRefuseError: Elle est démesurée.
            ValueError: Un morceau en cache un autre, ou manque.
        """
        membres = archive.infolist()
        if len({membre.filename.casefold() for membre in membres}) < len(membres):
            raise ValueError("deux morceaux ont le même nom")
        sortie = io.BytesIO()
        with zipfile.ZipFile(sortie, "w") as mesuree:
            for membre in membres:
                self._feuille()
                with archive.open(membre) as flux:
                    morceau = flux.read(_MORCEAU)
                    if morceau.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
                        with mesuree.open(membre.filename, "w") as copie:
                            self._lire_le_xml(morceau, flux, copie)
                    else:
                        # Une image : sa taille compte, son contenu non.
                        while morceau:
                            self._peser(morceau)
                            morceau = flux.read(_MORCEAU)
                self._cases += self._bas * self._droite
        if self._cites and max(self._cites) >= len(self._textes):
            raise ValueError("une case cite un texte absent")
        self._lettres += sum(self._textes[numero] * fois for numero, fois in self._cites.items())
        if self._lettres > _LETTRES:
            raise FichierRefuseError("Ce fichier contient trop de texte. Partagez-le en plusieurs.")
        sortie.seek(0)
        return sortie

    def _lire_le_xml(self, morceau: bytes, flux: IO[bytes], copie: IO[bytes]) -> None:
        """Mesure un membre de l'archive, et le recopie.

        Args:
            morceau: Son début, déjà lu.
            flux: Sa suite.
            copie: Où l'écrire.

        Raises:
            ValueError: Une balise n'en finit pas.
        """
        lecteur = self._lecteur()
        lus = 0
        while morceau:
            self._peser(morceau)
            lecteur.Parse(morceau)
            lus += len(morceau)
            if lus - lecteur.CurrentByteIndex > _ATTENTE:
                raise ValueError("balise démesurée")
            copie.write(morceau)
            morceau = flux.read(_MORCEAU)
        lecteur.Parse(b"", True)

    def _peser(self, morceau: bytes) -> None:
        """Ajoute un morceau au poids de l'archive.

        Args:
            morceau: Ce qui vient d'en être déplié.

        Raises:
            FichierRefuseError: C'est trop.
        """
        self._deplie += len(morceau)
        if self._deplie > _DEPLIE:
            raise FichierRefuseError(_TROP_LOURD)

    def _lecteur(self) -> expat.XMLParserType:
        """Prépare la lecture d'un membre, qui appelle les fonctions ci-dessous.

        Returns:
            Le lecteur. Il ne garde rien de ce qu'il lit.
        """
        lecteur = expat.ParserCreate()
        lecteur.buffer_text = True
        lecteur.StartElementHandler = self._ouvrir
        lecteur.EndElementHandler = self._fermer
        lecteur.CharacterDataHandler = self._lire
        lecteur.StartDoctypeDeclHandler = self._refuser_les_raccourcis
        return lecteur

    def _refuser_les_raccourcis(self, *_: object) -> None:
        """Refuse un fichier qui définit ses propres mots : Excel n'en écrit jamais.

        Args:
            *_: Ce que le fichier annonce.

        Raises:
            ValueError: Toujours. Dix mots qui se citent l'un l'autre rempliraient la mémoire.
        """
        raise ValueError("DOCTYPE dans un classeur")

    def _ouvrir(self, nom: str, attributs: Mapping[str, str]) -> None:
        """Entre dans un élément du XML.

        Args:
            nom: Son nom, avec son préfixe s'il en a un.
            attributs: Ses attributs.

        Raises:
            ValueError: La place d'une case est mal écrite, ou trop de balises sont ouvertes.
            FichierRefuseError: Une formule est en erreur, ou il y a trop de balises.
        """
        self._balises += 1
        self._profondeur += 1
        if self._balises > _BALISES:
            raise FichierRefuseError(_TROP_LOURD)
        if self._profondeur > _PROFONDEUR:
            raise ValueError("trop de balises l'une dans l'autre")
        match nom.rpartition(":")[2]:
            case "row":
                self._rang = int(attributs.get("r", self._rang + 1))
                self._colonne = 0
            case "c":
                self._colonne += 1
                if (ecrite := attributs.get("r")) is not None:
                    if (place := _PLACE.fullmatch(ecrite)) is None:
                        raise ValueError(f"place inconnue : {ecrite[:20]}")
                    self._colonne = 0
                    for lettre in place[1]:
                        self._colonne = self._colonne * 26 + ord(lettre) - 64
                    self._rang = int(place[2])
                if attributs.get("t") == "e":
                    # Lue comme une case vide, elle ferait perdre une valeur sans rien dire.
                    raise FichierRefuseError(
                        f"La case {ecrite or ''} contient une formule en erreur, comme « #N/A ». "
                        "Corrigez-la, ou effacez-la."
                    )
                self._partage = attributs.get("t") == "s"
                self._remplie = self._formule = False
                # Une formule qui rend un texte vide le dit : « str ».
                self._calculee = attributs.get("t") == "str"
            case "f":
                self._formule = True
            case "v" | "is":
                self._dans_valeur, self._valeur, self._remplie = True, "", True
            case "si":
                self._texte = 0
            case _:
                pass

    def _lire(self, texte: str) -> None:
        """Compte un texte.

        Args:
            texte: Le texte, ou un morceau.

        Raises:
            ValueError: Une case cite un texte par un numéro qui n'en est pas un.
        """
        self._texte += len(texte)
        if self._dans_valeur:
            self._calculee = True
            self._lettres += len(texte)
            if self._partage:
                self._valeur += texte
                if len(self._valeur) > _CHIFFRES:
                    raise ValueError("numéro de texte démesuré")

    def _fermer(self, nom: str) -> None:
        """Sort d'un élément du XML.

        Args:
            nom: Son nom, avec son préfixe s'il en a un.

        Raises:
            FichierRefuseError: La feuille devient trop grande, ou une formule n'a pas de résultat.
        """
        self._profondeur -= 1
        match nom.rpartition(":")[2]:
            case "c" if self._formule and not self._calculee:
                # Ce qu'écrit un logiciel qui ne calcule pas. Lue comme une case vide, elle ferait
                # perdre une valeur sans rien dire.
                nom = f"{nommer_la_colonne(self._colonne - 1)}{self._rang}"
                raise FichierRefuseError(
                    f"La case {nom} contient une formule sans résultat. Ouvrez le fichier dans "
                    "votre tableur, enregistrez-le, puis recommencez."
                )
            case "si":
                self._textes.append(self._texte)
            case "v" | "is":
                self._dans_valeur = False
                if self._partage:
                    numero = int(self._valeur)
                    self._cites[numero] = self._cites.get(numero, 0) + 1
            case "c" if self._remplie:
                self._bas = max(self._bas, self._rang)
                self._droite = max(self._droite, self._colonne)
                if self._cases + self._bas * self._droite > _CASES:
                    raise FichierRefuseError(
                        f"Ce fichier est trop grand : une case est remplie à la ligne {self._bas}, "
                        f"une autre à la colonne {self._droite}. Effacez ce qui est hors du "
                        "tableau, ou copiez le tableau dans un nouveau fichier."
                    )
            case _:
                pass


def nommer_la_colonne(place: int) -> str:
    """Donne le nom d'une colonne dans un tableur.

    Args:
        place: Sa place, à partir de 0.

    Returns:
        « A » pour la première, « AA » pour la vingt-septième.
    """
    lettres, reste = "", place + 1
    while reste:
        reste, lettre = divmod(reste - 1, 26)
        lettres = chr(65 + lettre) + lettres
    return lettres
