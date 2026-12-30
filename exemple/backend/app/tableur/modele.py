"""Le fichier Excel vide qu'une personne remplit avant de l'importer.

Il a les bonnes colonnes, une liste à dérouler pour chaque choix, et une feuille qui explique tout.
Un fichier déjà fait convient aussi, s'il porte les mêmes titres.
"""

import io
from collections.abc import Iterable, Mapping
from datetime import date, time
from decimal import Decimal
from typing import Any, cast

from pydantic import NaiveDatetime
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]
from xlsxwriter.worksheet import Worksheet  # pyright: ignore[reportMissingTypeStubs]

from app.forme import Forme
from app.tableur.classeur import NUMERO
from app.tableur.importation import LIGNES_MAXIMALES, Entree, Import, Table

_LARGEUR = 18
_LARGEURS_DE_L_AIDE = (22, 26, 14, 70)
_OUI_NON = ("Oui", "Non")
_FORMATS: Mapping[object, str] = {
    date: "dd/mm/yyyy",
    NaiveDatetime: "dd/mm/yyyy hh:mm",
    time: "hh:mm",
    int: "0",
    Decimal: "#,##0.00",
    str: "@",
}


def ecrire_le_modele[Saisie: Forme](attendu: Import[Saisie]) -> bytes:
    """Écrit le modèle d'un module, pour la personne de la demande.

    Args:
        attendu: Ce que le module attend.

    Returns:
        Le fichier. Un champ réservé qu'elle ne peut pas voir n'y a pas de colonne.
    """
    sortie = io.BytesIO()
    # « Any » : XlsxWriter ne donne pas tous ses types.
    with cast("Any", Workbook(sortie, {"in_memory": True})) as classeur:
        classeur.set_properties({"title": attendu.classeur.titre})
        modele = _Modele(classeur, attendu.feuilles_d_aide[1])
        a_des_lignes = len(attendu.tables) > 1
        for table in attendu.tables:
            modele.ajouter(table, attendu.visibles(table), numerotee=a_des_lignes)
        modele.expliquer(attendu)
        modele.ranger_les_choix()
    return sortie.getvalue()


class _Modele:
    """Un modèle en train de s'écrire."""

    def __init__(self, classeur: Any, choix: str) -> None:  # noqa: ANN401
        """Commence un modèle.

        Args:
            classeur: Le fichier, tel que XlsxWriter l'ouvre.
            choix: Nom de la feuille des listes de choix.
        """
        self._classeur = classeur
        self._feuille_des_choix = choix
        self._listes: list[tuple[str, ...]] = []
        self._entete = classeur.add_format({"bold": True, "bottom": 1})
        self._gras = classeur.add_format({"bold": True, "valign": "top"})
        self._texte = classeur.add_format({"text_wrap": True, "valign": "top"})
        self._formats = {
            genre: classeur.add_format({"num_format": ecriture})
            for genre, ecriture in _FORMATS.items()
        }

    def ajouter(self, table: Table, entrees: list[Entree], *, numerotee: bool) -> None:
        """Ajoute une feuille à remplir.

        Args:
            table: La feuille.
            entrees: Ses colonnes.
            numerotee: Vrai si elle commence par la colonne « N° ».
        """
        feuille: Worksheet = self._classeur.add_worksheet(table.nom)
        titres = [f"{entree.titre} *" if entree.obligatoire else entree.titre for entree in entrees]
        if numerotee:
            feuille.write_string(0, 0, f"{NUMERO} *", self._entete)
        for place, (titre, entree) in enumerate(zip(titres, entrees, strict=True), int(numerotee)):
            feuille.write_string(0, place, titre, self._entete)
            # Dans une colonne de texte, un numéro de téléphone garde son zéro, et le choix « 6-10 »
            # ne devient pas le 6 octobre.
            genre = next((g for g in _FORMATS if g in entree.admis), None)
            if entree.lien or entree.choix:
                genre = str
            format_ = self._formats[genre] if genre else None
            if entree.decimales:
                format_ = self._classeur.add_format(
                    {"num_format": f"#,##0.{'0' * entree.decimales}"}
                )
            feuille.set_column(place, place, max(_LARGEUR, len(titre) + 3), format_)
            if choix := _lister(entree):
                feuille.data_validation(
                    1,
                    place,
                    LIGNES_MAXIMALES,
                    place,
                    {
                        "validate": "list",
                        "source": self._citer(choix),
                        "error_title": entree.titre[:32],
                        "error_message": "Choisissez dans la liste.",
                    },
                )
        feuille.freeze_panes(1, 0)

    def expliquer[Saisie: Forme](self, attendu: Import[Saisie]) -> None:
        """Ajoute la feuille qui dit comment remplir les autres.

        Args:
            attendu: Ce que le module attend.
        """
        feuille: Worksheet = self._classeur.add_worksheet(attendu.feuilles_d_aide[0])
        for place, largeur in enumerate(_LARGEURS_DE_L_AIDE):
            feuille.set_column(place, place, largeur)
        premiere, *autres = attendu.tables
        conseils = [
            f"Remplissez « {premiere.nom} », une ligne par élément. "
            f"{LIGNES_MAXIMALES} lignes au plus.",
            "Une colonne dont le titre finit par une étoile est obligatoire.",
            "L'import ajoute des éléments. Il n'en modifie et n'en supprime aucun.",
        ]
        conseils += [
            f"Dans « {table.nom} », « {NUMERO} » reprend celui de la ligne de « {premiere.nom} » "
            "à qui chaque ligne appartient."
            for table in autres
        ]
        for rang, conseil in enumerate(conseils):
            feuille.write_string(rang, 0, conseil)
        rang = len(conseils) + 1
        for place, titre in enumerate(
            ("Feuille", "Colonne", "Obligatoire", "Ce qu'il faut écrire")
        ):
            feuille.write_string(rang, place, titre, self._entete)
        # Un numéro que la base donne n'a pas de colonne : rien ne nomme alors une ligne du fichier.
        nommante = attendu.classeur.colonnes[0].champ
        relie = any(entree.champ == nommante for entree in attendu.visibles(premiere))
        for table in attendu.tables:
            for entree in attendu.visibles(table):
                rang += 1
                obligatoire = "Oui" if entree.obligatoire else "Non"
                feuille.write_string(rang, 0, table.nom, self._texte)
                feuille.write_string(rang, 1, entree.titre, self._gras)
                feuille.write_string(rang, 2, obligatoire, self._texte)
                feuille.write_string(rang, 3, _conseiller(entree, relie=relie), self._texte)

    def ranger_les_choix(self) -> None:
        """Ajoute la feuille où les listes à dérouler prennent leurs choix.

        Écrits dans la liste elle-même, ils ne dépasseraient pas 255 lettres en tout.
        """
        if not self._listes:
            return
        feuille: Worksheet = self._classeur.add_worksheet(self._feuille_des_choix)
        for place, choix in enumerate(self._listes):
            for rang, nom in enumerate(choix):
                feuille.write_string(rang, place, nom)
        feuille.hide()

    def _citer(self, choix: tuple[str, ...]) -> str:
        """Donne la place d'une liste de choix.

        Args:
            choix: Les choix.

        Returns:
            La place, comme « ='Choix'!$A$1:$A$3 ».
        """
        if choix not in self._listes:
            self._listes.append(choix)
        colonne = self._listes.index(choix)
        lettre = chr(65 + colonne % 26)
        lettres = lettre if colonne < 26 else chr(64 + colonne // 26) + lettre
        return f"='{self._feuille_des_choix}'!${lettres}$1:${lettres}${len(choix)}"


def _lister(entree: Entree) -> tuple[str, ...]:
    """Donne ce qu'une liste à dérouler propose.

    Args:
        entree: La colonne.

    Returns:
        Les choix. Vide si la personne écrit elle-même : Excel ne sait pas en prendre deux dans une
        liste à dérouler.
    """
    if entree.plusieurs:
        return ()
    if entree.choix:
        return tuple(entree.choix.values())
    return _OUI_NON if bool in entree.admis else ()


def _conseiller(entree: Entree, *, relie: bool) -> str:
    """Dit quoi écrire dans une colonne.

    Args:
        entree: La colonne.
        relie: Vrai si une ligne du fichier peut en désigner une autre par son nom.

    Returns:
        La phrase.
    """
    if entree.lien and entree.lien.soi and relie:
        return "Le nom d'une autre ligne de ce fichier, ou d'un élément qui existe déjà."
    if entree.lien:
        return "Le nom d'un élément qui existe déjà, écrit comme à la page."
    if entree.plusieurs:
        return (
            f"Un ou plusieurs choix, séparés par des virgules : {', '.join(entree.choix.values())}."
        )
    if choix := _lister(entree):
        return f"Un choix : {', '.join(choix)}."
    if entree.unite and (int in entree.admis or Decimal in entree.admis):
        genre = "Un nombre, comme 12,5" if Decimal in entree.admis else "Un nombre entier, comme 12"
        # « 18 % » tapé dans Excel y devient 0,18.
        piege = " Écrivez 18 pour 18 %, sans le signe." if entree.unite.startswith("%") else ""
        return f"{genre}, en {entree.unite}. N'écrivez pas l'unité.{piege}"
    conseils: Iterable[tuple[object, str]] = (
        (int, "Un nombre entier, comme 12."),
        (Decimal, "Un nombre, sans unité, comme 1250,50."),
        (date, "Une date, comme 31/12/2026."),
        (NaiveDatetime, "Une date avec son heure, comme 31/12/2026 20:30."),
        (time, "Une heure, comme 14:30."),
    )
    return next((conseil for genre, conseil in conseils if genre in entree.admis), "Un texte.")
