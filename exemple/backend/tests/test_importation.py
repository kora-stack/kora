"""Contrôle d'un fichier Excel reçu : ce qui en est compris, et où sont les fautes."""

import asyncio
import io
import re
import zipfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import pytest
from pydantic import ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.boucles import SOI_MEME
from app.base.liens import INTERDIT, Lien
from app.contrats.commun import ControleDImport
from app.forme import Forme, ouvrir_les_champs, tous_les_champs
from app.saisie import Controle
from app.tableur import importation
from app.tableur.classeur import Classeur, Colonne, Lignes
from app.tableur.importation import AIDE, Import, Lot
from app.tableur.lecture import ouvrir
from app.tableur.modele import ecrire_le_modele
from tests.tableur import relire

FILMS = {
    "Bal Poussière": [UUID(int=1)],
    "bal poussiere": [UUID(int=1)],
    "Yaaba": [UUID(int=2), UUID(int=3)],
}
"""Films du cinéma, par nom écrit. « Yaaba » y est deux fois."""

ENTETE = ["Titre", "Jour", "Prix", "Genre", "Film", "Complète"]
SEANCE = ["Soirée", date(2026, 1, 5), 2500, "Ordinaire", "Bal Poussière", "Non"]


class Genre(StrEnum):
    """Genres d'une séance."""

    avant_premiere = "avant_premiere"
    ordinaire = "ordinaire"


class Billet(Forme):
    """Une ligne d'une séance, telle qu'elle se lit."""

    place: str
    tarif: Decimal | None


class BilletSaisie(Forme):
    """Une ligne d'une séance, telle qu'elle se remplit."""

    id: UUID | None
    place: str = Field(min_length=1)
    tarif: Decimal | None


class Seance(Forme):
    """Une séance, telle qu'elle se lit."""

    titre: str
    jour: date
    prix: Decimal
    genre: Genre
    film: UUID
    complete: bool
    affiches: list[str]
    validation: str
    cachet: Decimal | None = Field(default=None, json_schema_extra={"x-droit": "seances.cachet"})
    billets: list[Billet]


class SeanceSaisie(Forme):
    """Une séance, telle qu'elle se remplit."""

    model_config = ConfigDict(extra="forbid")

    titre: str = Field(min_length=1, max_length=20)
    jour: date
    prix: Decimal
    genre: Genre
    film: UUID
    complete: bool
    note: str | None = None
    affiches: list[UUID]
    cachet: Decimal | None = None
    billets: list[BilletSaisie] = Field(max_length=3)


SEANCES = Classeur(
    "Séances",
    Seance,
    (
        Colonne("Titre", "titre"),
        Colonne("Jour", "jour"),
        Colonne("Prix", "prix"),
        Colonne("Genre", "genre", {"avant_premiere": "Avant-première", "ordinaire": "Ordinaire"}),
        Colonne("Film", "film"),
        Colonne("Complète", "complete"),
        Colonne("Affiches", "affiches"),
        Colonne("Validation", "validation"),
        Colonne("Cachet", "cachet"),
    ),
    (Lignes("Billets", "billets", (Colonne("Place", "place"), Colonne("Tarif", "tarif"))),),
)


async def chercher_les_films(_: AsyncSession, noms: Collection[str]) -> Mapping[str, list[UUID]]:
    """Trouve des films par leur nom.

    Args:
        _: Session de la base.
        noms: Les noms écrits.

    Returns:
        Leurs identifiants, par nom.
    """
    await asyncio.sleep(0)
    return {nom: FILMS[nom] for nom in noms if nom in FILMS}


async def chercher_les_seances(_: AsyncSession, noms: Collection[str]) -> Mapping[str, list[UUID]]:
    """Trouve des séances par leur nom : « Matinée » existe déjà.

    Args:
        _: Session de la base.
        noms: Les noms écrits.

    Returns:
        Leurs identifiants, par nom.
    """
    await asyncio.sleep(0)
    return {nom: [UUID(int=9)] for nom in noms if nom == "Matinée"}


async def rien(*_: object) -> Any:  # noqa: ANN401
    """Tient la place d'une fonction qu'un import n'appelle pas.

    Args:
        *_: Ce qu'elle recevrait.
    """
    await asyncio.sleep(0)


def verifier(saisie: SeanceSaisie) -> SeanceSaisie:
    """Contrôle une séance, comme le « metier.py » d'un module.

    Args:
        saisie: Ses champs.

    Returns:
        Les mêmes.
    """
    controle = Controle()
    controle.argent("prix", saisie.prix)
    if saisie.prix < 0:
        controle.refuser("prix", "Un prix n'est pas négatif.")
    for rang, billet in enumerate(saisie.billets):
        if billet.place == "Z0":
            controle.refuser(f"billets.{rang}.place", "Cette place n'existe pas.")
    controle.finir()
    return saisie


LIENS = {"film": Lien(rien, rien, "films.lire", chercher_les_films)}
IMPORT = Import(SEANCES, SeanceSaisie, verifier, liens=LIENS, designer=chercher_les_seances)


def fichier(**feuilles: Sequence[Sequence[object]]) -> dict[str, list[list[object]]]:
    """Donne un fichier tel que « ouvrir » le lit : toutes les lignes ont la même longueur.

    Args:
        **feuilles: Les lignes de chaque feuille.

    Returns:
        Les cases, une vide valant un texte vide.
    """
    rendu: dict[str, list[list[object]]] = {}
    for nom, lignes in feuilles.items():
        largeur = max((len(ligne) for ligne in lignes), default=0)
        rendu[nom] = [[*ligne, *[""] * (largeur - len(ligne))] for ligne in lignes]
    return rendu


def controler(
    feuilles: Mapping[str, Sequence[Sequence[object]]], *droits: str
) -> tuple[ControleDImport, list[SeanceSaisie]]:
    """Contrôle un fichier.

    Args:
        feuilles: Ses feuilles.
        *droits: Droits de la personne. Sans aucun, elle voit quand même les films.

    Returns:
        Le résultat, et les séances prêtes.
    """
    lot = Lot(IMPORT)
    lot.lire(feuilles)
    ouverts = droits or ("films.lire",)
    asyncio.run(lot.chercher(cast("AsyncSession", None), lambda droit: droit in ouverts))
    lot.controler()
    asyncio.run(lot.comparer(cast("AsyncSession", None)))
    return lot.dire(), lot.saisies


def fautes(controle: ControleDImport) -> list[tuple[str, int | None, str | None, str]]:
    """Résume les refus.

    Args:
        controle: Le résultat d'un contrôle.

    Returns:
        La feuille, la ligne, la colonne et la raison de chacun.
    """
    return [(refus.feuille, refus.ligne, refus.colonne, refus.raison) for refus in controle.refus]


def test_un_fichier_juste_donne_les_memes_saisies_qu_une_page() -> None:
    controle, saisies = controler(
        fichier(
            Séances=[["N°", *ENTETE], [1.0, *SEANCE], [2.0, "Nuit", *SEANCE[1:]]],
            Billets=[
                ["N°", "Titre", "Place", "Tarif"],
                [2.0, "Nuit", "A1", 500.0],
                [2.0, "", 12.0],
            ],
        )
    )
    assert fautes(controle) == []
    assert (controle.prets, controle.a_corriger, controle.refus_en_tout) == (2, 0, 0)
    assert saisies[0] == SeanceSaisie(
        titre="Soirée",
        jour=date(2026, 1, 5),
        prix=Decimal(2500),
        genre=Genre.ordinaire,
        film=UUID(int=1),
        complete=False,
        affiches=[],
        billets=[],
    )
    assert [(billet.place, billet.tarif) for billet in saisies[1].billets] == [
        ("A1", Decimal(500)),
        ("12", None),
    ]


def test_ce_que_l_export_ecrit_se_relit() -> None:
    # « Affiches » et « Validation » n'ont rien à y faire : la seconde est ignorée sans un mot.
    entete = ["N°", *ENTETE, "Affiches", "Validation"]
    controle, saisies = controler(
        fichier(Séances=[entete, [1, *SEANCE, "affiche.png", "Brouillon"]])
    )
    assert fautes(controle) == []
    assert len(saisies) == 1
    assert "« Affiches » ne s'importe pas : remplissez-la à la page." in controle.remarques
    assert not any("Validation" in remarque for remarque in controle.remarques)


def test_toutes_les_fautes_sont_dites_en_une_fois_avec_leur_place() -> None:
    controle, saisies = controler(
        fichier(
            Séances=[
                ENTETE,
                SEANCE,
                ["", "bientôt", "3000 FCFA", "Rare", "Inconnu", ""],
                [],
                ["Nuit", date(2026, 1, 5), -5, "ordinaire", "Yaaba", "oui"],
                ["Un titre beaucoup trop long", *SEANCE[1:]],
                ["Tard", SEANCE[1], -5, *SEANCE[3:]],
            ]
        )
    )
    assert [(ligne, colonne) for _, ligne, colonne, _ in fautes(controle)] == [
        (3, "Titre"),
        (3, "Jour"),
        (3, "Prix"),
        (3, "Genre"),
        (3, "Complète"),
        (3, "Film"),
        (5, "Film"),
        (6, "Titre"),
        (7, "Prix"),
    ]
    raisons = [raison for *_, raison in fautes(controle)]
    assert "« Inconnu » n'existe pas" in raisons[5]
    assert "2 éléments s'appellent « Yaaba »" in raisons[6]
    assert raisons[7] == "20 caractères au plus."
    assert raisons[8] == "Un prix n'est pas négatif."
    # La première est prête, mais rien ne s'ajoute tant qu'il reste une faute.
    assert (controle.prets, controle.a_corriger, len(saisies)) == (1, 4, 1)


def test_une_ligne_de_billets_dit_ou_est_sa_faute() -> None:
    controle, _ = controler(
        fichier(
            Séances=[["N°", *ENTETE], [1, *SEANCE], [2, *SEANCE], [2, *SEANCE]],
            Billets=[
                ["N°", "Place", "Tarif"],
                [1, "A1", ""],
                [1, "Z0", ""],
                [1, "", 500],
                [7, "A2", ""],
                ["", "A3", ""],
                *[[2, f"B{rang}", ""] for rang in range(4)],
            ],
        )
    )
    assert fautes(controle) == [
        ("Séances", 4, "N°", "Le numéro 2 est déjà pris par une autre ligne."),
        ("Billets", 4, "Place", "Cette case est obligatoire."),
        (
            "Billets",
            5,
            "N°",
            "Le numéro 7 n'est pas dans la colonne « N° » de « Séances ».",
        ),
        ("Billets", 6, "N°", "Écrivez ici le numéro de sa ligne dans « Séances »."),
        ("Billets", 7, None, "3 lignes au plus pour un même numéro."),
    ]
    sans_vide, _ = controler(
        fichier(
            Séances=[["N°", *ENTETE], [1, *SEANCE]],
            Billets=[["N°", "Place"], [1, "A1"], [1, "Z0"]],
        )
    )
    assert fautes(sans_vide) == [("Billets", 3, "Place", "Cette place n'existe pas.")]


@pytest.mark.parametrize(
    ("titres", "colonne", "raison"),
    [
        (ENTETE[1:], "Titre", "Cette colonne manque."),
        ([*ENTETE, "Couleur"], "Couleur", "n'est pas attendue"),
        ([*ENTETE, "titre"], "titre", "Deux colonnes ont ce titre."),
        ([*ENTETE, ""], None, "La colonne G n'a pas de titre."),
    ],
)
def test_une_colonne_fausse_n_est_dite_qu_une_fois(
    titres: list[str], colonne: str | None, raison: str
) -> None:
    ligne = ["x"] * len(titres)
    controle, _ = controler(fichier(Séances=[titres, ligne, ligne, ligne]))
    assert len(controle.refus) == 1
    assert controle.refus[0].colonne == colonne
    assert raison in controle.refus[0].raison
    assert (controle.prets, controle.a_corriger) == (0, 0)


def test_les_titres_du_modele_et_ceux_ecrits_a_la_main() -> None:
    titres = ["TITRE *", "jour ", "Prix*", "genre", "film", "complete"]
    controle, saisies = controler(fichier(Feuil1=[titres, SEANCE]))
    assert fautes(controle) == []
    assert len(saisies) == 1


def test_une_feuille_inconnue_n_est_pas_ignoree() -> None:
    controle, _ = controler(fichier(Séances=[ENTETE, SEANCE], Billet=[["N°", "Place"], [1, "A1"]]))
    assert "La feuille « Billet » n'est pas attendue" in controle.refus[0].raison
    vide, saisies = controler(fichier(Séances=[ENTETE, SEANCE], Feuil2=[], Feuil3=[["", " "]]))
    assert fautes(vide) == []
    assert len(saisies) == 1


@pytest.mark.parametrize(
    "feuilles",
    [
        {},
        {"Séances": []},
        {"Séances": [ENTETE]},
        {"Séances": [["N°", *ENTETE], [1.0], [2.0]]},
        {"A": [["x"]], "B": [["y"]]},
    ],
)
def test_un_fichier_sans_rien_a_ajouter_est_refuse(feuilles: dict[str, list[list[object]]]) -> None:
    controle, saisies = controler(fichier(**feuilles))
    assert controle.refus
    assert not saisies


def test_un_nom_deja_pris_est_dit_sans_etre_refuse() -> None:
    lignes = [["Matinée", *SEANCE[1:]], ["Matinée", *SEANCE[1:]], SEANCE]
    controle, saisies = controler(fichier(Séances=[ENTETE, *lignes]))
    assert len(saisies) == 3
    assert "1 ligne répète un nom déjà écrit plus haut." in controle.remarques
    assert any("2 noms existent déjà dans « Séances »" in dite for dite in controle.remarques)


class Fiche(Forme):
    """Une fiche du garage, telle qu'elle se lit : la base donne son numéro."""

    numero: str
    panne: str


class FicheSaisie(Forme):
    """Une fiche, telle qu'elle se remplit."""

    panne: str


async def chercher_les_fiches(_: AsyncSession, noms: Collection[str]) -> Mapping[str, list[UUID]]:
    """Trouve la seule fiche enregistrée.

    Args:
        _: Session de la base, qui ne sert pas.
        noms: Numéros cherchés.

    Returns:
        Son identifiant, si elle est demandée.
    """
    return {nom: [UUID(int=4)] for nom in noms if nom == "2026-0001"}


def test_un_numero_donne_ne_s_importe_pas_et_le_dit() -> None:
    """La même liste déposée deux fois ferait tout en double : le numéro seul permet de le voir."""
    attendu = Import(
        Classeur(
            "Fiches",
            Fiche,
            (Colonne("Fiche", "numero", donnee=True), Colonne("Panne", "panne")),
        ),
        FicheSaisie,
        lambda saisie: saisie,
        designer=chercher_les_fiches,
    )
    entete = ["N°", "Fiche", "Panne"]
    lignes = [[1, "2026-0001", "Freins"], [2, "G-7", "Pneu"], [3, "G-7", "Phare"]]

    def deposer(*feuille: Sequence[object]) -> ControleDImport:
        """Dépose un fichier.

        Args:
            *feuille: Ses titres, puis ses lignes.

        Returns:
            Le résultat du contrôle.
        """
        lot = Lot(attendu)
        lot.lire(fichier(Fiches=feuille))
        asyncio.run(lot.chercher(cast("AsyncSession", None), lambda _: True))
        lot.controler()
        return lot.dire()

    controle = deposer(entete, *lignes)
    assert (controle.prets, controle.refus) == (3, [])
    assert controle.remarques == [
        "« Fiche » ne s'importe pas : chaque élément ajouté reçoit le numéro suivant.",
        "1 nom existe déjà dans « Fiches », comme 2026-0001. Ils seront ajoutés une seconde fois.",
    ]
    # Vide, ou absente, la colonne ne demande rien.
    for sans in ([entete, [1, None, "Freins"]], [["Panne"], ["Freins"]]):
        controle = deposer(*sans)
        assert (controle.prets, controle.remarques) == (1, [])


def test_un_lien_demande_le_droit_de_voir_l_autre_module() -> None:
    controle, _ = controler(fichier(Séances=[ENTETE, SEANCE, SEANCE]), "seances.importer")
    assert fautes(controle) == [("Séances", None, "Film", INTERDIT)]
    assert (controle.prets, controle.a_corriger) == (0, 2)


def test_un_lien_dit_lui_meme_pourquoi_un_nom_ne_convient_pas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Une personne de l'application, par exemple, dont le compte est désactivé.
    liens = {"film": replace(LIENS["film"], absent="Ce film n'est plus à l'affiche.")}
    monkeypatch.setattr(f"{__name__}.IMPORT", replace(IMPORT, liens=liens))
    controle, _ = controler(fichier(Séances=[ENTETE, [*SEANCE[:4], "Inconnu", "Non"]]))
    assert fautes(controle) == [
        ("Séances", 2, "Film", "« Inconnu » : Ce film n'est plus à l'affiche.")
    ]


def test_un_champ_reserve_ne_s_importe_pas_sans_son_droit() -> None:
    feuilles = fichier(Séances=[[*ENTETE, "Cachet"], [*SEANCE, 90_000]])
    with tous_les_champs():
        ouvert, saisies = controler(feuilles)
        ouvrir_les_champs(frozenset())
        ferme, _ = controler(feuilles)
        assert "Cachet" not in relire(ecrire_le_modele(IMPORT))["Séances"][0]
    assert "n'est pas attendue" in ferme.refus[0].raison
    assert fautes(ouvert) == []
    assert saisies[0].cachet == Decimal(90_000)


def test_une_feuille_trop_longue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importation, "LIGNES_MAXIMALES", 2)
    controle, _ = controler(fichier(Séances=[ENTETE, SEANCE, SEANCE, SEANCE]))
    assert "plus de 2 lignes" in controle.refus[0].raison
    assert len(controle.refus) == 1


def test_les_refus_montres_sont_limites_mais_comptes() -> None:
    lignes = [["", *SEANCE[1:]] for _ in range(importation.REFUS_MONTRES + 5)]
    controle, _ = controler(fichier(Séances=[ENTETE, *lignes]))
    assert len(controle.refus) == importation.REFUS_MONTRES
    assert controle.refus_en_tout == importation.REFUS_MONTRES + 5


class Pesee(Forme):
    """Une pesée, telle qu'elle se lit et se remplit."""

    code: str
    humidite: Decimal | None
    duree: int


def test_le_modele_dit_l_unite_et_ne_la_demande_pas() -> None:
    classeur = Classeur(
        "Pesées",
        Pesee,
        (
            Colonne("Code", "code"),
            Colonne("Humidité", "humidite", unite="%", decimales=1),
            Colonne("Durée", "duree", unite="min"),
        ),
    )
    feuilles = relire(ecrire_le_modele(Import(classeur, Pesee, lambda saisie: saisie)))
    assert feuilles["Pesées"][0] == ["Code *", "Humidité (%)", "Durée (min) *"]
    aide = str(feuilles[AIDE])
    assert "Un nombre, comme 12,5, en %. N'écrivez pas l'unité. Écrivez 18 pour 18 %" in aide
    assert "Un nombre entier, comme 12, en min. N'écrivez pas l'unité." in aide


class Cycle(Forme):
    """Plusieurs séances à la suite, telles qu'elles se lisent et se remplissent."""

    nom: str
    genres: list[Genre]
    publics: list[Genre] | None


def test_plusieurs_choix_se_lisent_dans_une_case() -> None:
    noms = {"avant_premiere": "Avant-première", "ordinaire": "Ordinaire"}
    colonnes = (
        Colonne("Nom", "nom"),
        Colonne("Genres", "genres", noms),
        Colonne("Publics", "publics", noms),
    )
    gardes: list[Cycle] = []

    def garder(saisie: Cycle) -> Cycle:
        """Retient une saisie.

        Args:
            saisie: La saisie, de la forme du contrat.

        Returns:
            La même.
        """
        gardes.append(saisie)
        return saisie

    attendu = Import(Classeur("Cycles", Cycle, colonnes), Cycle, garder)
    modele = ouvrir(ecrire_le_modele(attendu))
    # Excel ne sait pas cocher deux choix : la feuille n'a donc pas de liste à dérouler.
    assert "Choix" not in modele
    aide = str(modele[AIDE])
    assert "Un ou plusieurs choix, séparés par des virgules : Avant-première, Ordinaire." in aide
    lot = Lot(attendu)
    lignes = [
        ["Nom", "Genres", "Publics"],
        ["Été", "ordinaire, Avant-première", None],
        ["Hiver", "Ordinaire, Muet", None],
        ["Printemps", None, None],
    ]
    lot.lire(fichier(Cycles=lignes))
    lot.controler()
    dit = lot.dire()
    assert (dit.prets, dit.a_corriger) == (1, 2)
    assert gardes[0].genres == [Genre.ordinaire, Genre.avant_premiere]
    assert gardes[0].publics is None
    refus = {(refus.ligne, refus.colonne): refus.raison for refus in dit.refus}
    assert refus[3, "Genres"].startswith("« Muet » n'est pas dans la liste.")
    assert refus[4, "Genres"] == "Cette case est obligatoire."


def test_le_modele_se_remplit_et_s_importe() -> None:
    with tous_les_champs():
        contenu = ecrire_le_modele(IMPORT)
    lu = ouvrir(contenu)
    assert list(lu) == ["Séances", "Billets", "Mode d'emploi", "Choix"]
    titres = ["Titre *", "Jour *", "Prix *", "Genre *", "Film *", "Complète *", "Cachet"]
    assert list(lu["Séances"][0]) == ["N° *", *titres]
    assert list(lu["Billets"][0]) == ["N° *", "Place *", "Tarif"]
    # « 6-10 » choisi dans la liste resterait un texte, et non le 6 octobre.
    with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
        feuille = archive.read("xl/worksheets/sheet1.xml").decode()
    colonnes = dict(re.findall(r'<col min="(\d+)"[^>]*? style="(\d+)"', feuille))
    assert colonnes["5"] == colonnes["2"] != colonnes["4"]
    aide = " ".join(str(case) for ligne in lu["Mode d'emploi"] for case in ligne)
    assert "Un choix : Avant-première, Ordinaire." in aide
    assert "Le nom d'un élément qui existe déjà" in aide
    rempli = {nom: [list(ligne) for ligne in feuille] for nom, feuille in lu.items()}
    rempli["Séances"].append([1.0, *SEANCE, ""])
    rempli["Billets"].append([1.0, "A1", ""])
    with tous_les_champs():
        controle, saisies = controler(rempli)
    assert fautes(controle) == []
    assert len(saisies[0].billets) == 1


def test_une_colonne_obligatoire_retiree_se_voit_au_demarrage() -> None:
    sans_film = Classeur("Séances", Seance, SEANCES.colonnes[:4], SEANCES.lignes)
    with pytest.raises(ValueError, match="« film » est obligatoire"):
        Import(sans_film, SeanceSaisie, verifier, liens=LIENS)
    rendues = Import(sans_film, SeanceSaisie, verifier, liens=LIENS, colonnes=SEANCES.colonnes[4:6])
    assert [entree.champ for entree in rendues.tables[0].entrees][-2:] == ["film", "complete"]


def test_un_lien_qui_ne_se_cherche_pas_par_nom_se_voit_au_demarrage() -> None:
    with pytest.raises(ValueError, match="« film » est obligatoire"):
        Import(SEANCES, SeanceSaisie, verifier, liens={"film": Lien(rien, rien, "films.lire")})


def test_un_lien_dit_avec_ses_mots_que_deux_ont_le_meme_nom() -> None:
    lien = Lien(rien, rien, "films.lire", chercher_les_films, homonymes="{nombre} fois « {nom} ».")
    lot = Lot(Import(SEANCES, SeanceSaisie, verifier, liens={"film": lien}))
    lot.lire(fichier(Séances=[ENTETE, ["Nuit", date(2026, 1, 5), 5, "ordinaire", "Yaaba", "oui"]]))
    asyncio.run(lot.chercher(cast("AsyncSession", None), lambda droit: droit == "films.lire"))
    lot.controler()
    assert [raison for *_, raison in fautes(lot.dire())] == ["2 fois « Yaaba »."]


def test_deux_feuilles_du_meme_nom_ne_se_cachent_pas_l_une_l_autre() -> None:
    feuille = [ENTETE, SEANCE]
    controle, _ = controler({"Séances": feuille, "Seances": feuille})
    assert fautes(controle) == [
        (
            "Séances",
            None,
            None,
            "Deux feuilles portent ce nom : « Séances » et « Seances ». Réunissez-les, ou "
            "retirez-en une.",
        )
    ]


class Facture(Forme):
    """Une facture, dont le champ s'appelle comme la colonne « N° »."""

    numero: str
    billets: list[Billet]


class FactureSaisie(Forme):
    """Une facture, telle qu'elle se remplit."""

    numero: str
    billets: list[BilletSaisie]


FACTURES = Import(
    Classeur(
        "Factures",
        Facture,
        (Colonne("N°", "numero"),),
        (Lignes("Billets", "billets", (Colonne("Place", "place"), Colonne("Tarif", "tarif"))),),
    ),
    FactureSaisie,
    lambda saisie: saisie,
)


@pytest.mark.parametrize(
    ("premiere", "billets"),
    [
        ([["N°", "N°"], [1, "F-12"]], [["N°", "N°", "Place"], [1, "F-12", "A1"]]),
        ([["N° *", "N° *"], [1, "F-12"]], [["N° *", "Place *"], [1, "A1"]]),
        ([["N°"], ["F-12"]], []),
    ],
)
def test_un_champ_peut_s_appeler_numero(
    premiere: list[list[object]], billets: list[list[object]]
) -> None:
    lot = Lot(FACTURES)
    lot.lire({"Factures": premiere} | ({"Billets": billets} if billets else {}))
    lot.controler()
    assert fautes(lot.dire()) == []
    assert [saisie.numero for saisie in lot.saisies] == ["F-12"]
    assert [billet.place for billet in lot.saisies[0].billets] == ["A1"][: len(billets)]


class Agent(Forme):
    """Un agent, tel qu'il se lit."""

    nom: str
    chef: UUID | None


class AgentSaisi(Forme):
    """Un agent, tel qu'il se remplit."""

    nom: str
    chef: UUID | None = None


PATRON = UUID(int=70)
"""L'agent « Patron », déjà enregistré."""
ENREGISTRES = {PATRON: "Patron", UUID(int=71): "Ama", UUID(int=72): "SALI", UUID(int=73): "Chef"}
"""Les agents déjà enregistrés."""


async def nommer_les_agents(_: AsyncSession, ids: Collection[UUID]) -> Mapping[UUID, str]:
    """Donne le nom d'agents enregistrés.

    Args:
        _: Session de la base, qui ne sert pas.
        ids: Leurs identifiants.

    Returns:
        Leurs noms.
    """
    return {id: ENREGISTRES[id] for id in ids}


async def chercher_les_agents(_: AsyncSession, noms: Collection[str]) -> Mapping[str, list[UUID]]:
    """Trouve les agents enregistrés, sans regarder les majuscules.

    Args:
        _: Session de la base, qui ne sert pas.
        noms: Noms cherchés.

    Returns:
        Leurs identifiants, par nom.
    """
    connus = {nom.lower(): [id] for id, nom in ENREGISTRES.items()}
    return {nom: connus[nom.lower()] for nom in noms if nom.lower() in connus}


AGENTS = Import(
    Classeur("Agents", Agent, (Colonne("Nom", "nom"), Colonne("Chef", "chef"))),
    AgentSaisi,
    lambda saisie: saisie,
    liens={"chef": Lien(rien, nommer_les_agents, "agents.lire", chercher_les_agents, soi=True)},
    designer=chercher_les_agents,
)


def controler_des_agents(
    *lignes: tuple[str, str], attendu: Import[AgentSaisi] = AGENTS
) -> Lot[AgentSaisi]:
    """Contrôle un fichier d'agents.

    Args:
        *lignes: Le nom de chacun, et celui de son chef.
        attendu: Ce que le module attend.

    Returns:
        Le lot, prêt à être ajouté s'il n'a pas de refus.
    """
    lot = Lot(attendu)
    lot.lire(fichier(Agents=[["Nom", "Chef"], *lignes]))
    asyncio.run(lot.chercher(cast("AsyncSession", None), lambda _: True))
    lot.controler()
    asyncio.run(lot.comparer(cast("AsyncSession", None)))
    return lot


def enregistrer(lot: Lot[AgentSaisi]) -> dict[str, str | None]:
    """Ajoute les agents d'un lot un par un, comme le fait « ReceptionExcel ».

    Args:
        lot: Un lot sans refus.

    Returns:
        Pour chacun, dans l'ordre des ajouts, le nom de son chef.
    """
    noms: dict[UUID | None, str | None] = {None: None, **ENREGISTRES}
    fait: dict[str, str | None] = {}
    for rang, element in enumerate(lot.prets, 100):
        saisie = lot.relier(element)
        # Un chef qui n'est pas encore enregistré lèverait ici une KeyError.
        fait[saisie.nom] = noms[saisie.chef]
        noms[UUID(int=rang)] = saisie.nom
        lot.retenir(element, Mock(id=UUID(int=rang)))
    return fait


def test_un_chef_peut_etre_plus_bas_dans_le_fichier() -> None:
    lot = controler_des_agents(
        ("Binta", "koffi"), ("Yao", "Binta"), ("Koffi", "Patron"), ("Awa", ""), ("Issa", "Yao")
    )
    assert fautes(lot.dire()) == []
    assert enregistrer(lot) == {
        "Koffi": "Patron",
        "Awa": None,
        "Binta": "Koffi",
        "Yao": "Binta",
        "Issa": "Yao",
    }
    assert [*enregistrer(lot)] == ["Koffi", "Awa", "Binta", "Yao", "Issa"]


@pytest.mark.parametrize(
    ("lignes", "refus"),
    [
        ([("Koffi", "Koffi")], [(2, SOI_MEME)]),
        (
            [("Koffi", "Issa"), ("Issa", "Yao"), ("Yao", "Koffi"), ("Awa", "Yao")],
            [(4, "« Koffi » dépend déjà de « Yao » : voyez la ligne 2.")],
        ),
        ([("Yao", ""), ("Yao", ""), ("Issa", "Yao")], [(4, "2 éléments s'appellent « Yao »")]),
        # L'un est dans le fichier, l'autre déjà enregistré.
        ([("Ama", ""), ("Issa", "Ama")], [(3, "2 éléments s'appellent « Ama »")]),
        ([("Issa", "Personne")], [(2, "« Personne » n'existe pas")]),
    ],
)
def test_une_hierarchie_fausse_dit_sa_ligne(
    lignes: list[tuple[str, str]], refus: list[tuple[int, str]]
) -> None:
    dits = fautes(controler_des_agents(*lignes).dire())
    assert [(ligne, colonne) for _, ligne, colonne, _ in dits] == [(n, "Chef") for n, _ in refus]
    for (*_, raison), (_, attendue) in zip(dits, refus, strict=True):
        assert attendue in raison


def test_deux_noms_presque_pareils_se_distinguent() -> None:
    lot = controler_des_agents(("Élise", ""), ("elise", ""), ("Issa", "Élise"), ("Awa", "elise"))
    assert fautes(lot.dire()) == []
    assert enregistrer(lot) == {"Élise": None, "elise": None, "Issa": "Élise", "Awa": "elise"}


@pytest.mark.parametrize(
    ("ecrit", "designe", "chef"),
    [
        # « Sali » n'est écrit ainsi que dans le fichier, « SALI » que dans la base.
        ("Sali", "Sali", "Sali"),
        ("Sali", "SALI", "SALI"),
        # Une étoile et des espaces font un autre nom, comme dans la base.
        ("Chef *", "Chef", "Chef"),
        ("Chef  adjoint", "Chef", "Chef"),
    ],
)
def test_le_nom_exact_l_emporte_ou_qu_il_soit(ecrit: str, designe: str, chef: str) -> None:
    lot = controler_des_agents((ecrit, ""), ("Issa", designe))
    assert fautes(lot.dire()) == []
    assert enregistrer(lot)["Issa"] == chef


def test_un_nom_presque_pareil_ne_suffit_pas() -> None:
    dits = fautes(controler_des_agents(("Koffi *", ""), ("Issa", "Koffi")).dire())
    assert [(ligne, colonne) for _, ligne, colonne, _ in dits] == [(3, "Chef")]


def test_un_chef_que_le_module_retire_ne_revient_pas() -> None:
    """Comme à la page : ce que « verifier » du module décide vaut aussi pour un fichier."""

    def verifier(saisie: AgentSaisi) -> AgentSaisi:
        """Retire son chef à la directrice.

        Args:
            saisie: L'agent.

        Returns:
            L'agent, tel que le module le garde.
        """
        return saisie.model_copy(update={"chef": None}) if saisie.nom == "Directrice" else saisie

    lot = controler_des_agents(
        ("Directrice", "Awa"), ("Awa", "Directrice"), attendu=replace(AGENTS, verifier=verifier)
    )
    # Le tour ne se ferme pas non plus : elle ne désigne plus personne.
    assert fautes(lot.dire()) == []
    assert enregistrer(lot) == {"Directrice": None, "Awa": "Directrice"}


def test_une_longue_chaine_se_controle_vite() -> None:
    """Chacun sous le suivant : le pire ordre, et la plus longue chaîne d'un fichier permis."""
    nombre = 3000
    lignes = [(f"N{rang}", f"N{rang + 1}") for rang in range(nombre)]
    lot = controler_des_agents(*lignes, (f"N{nombre}", ""))
    assert fautes(lot.dire()) == []
    assert [*enregistrer(lot)][:2] == [f"N{nombre}", f"N{nombre - 1}"]


def test_un_ajout_qui_ne_rend_pas_l_element_se_voit() -> None:
    lot = controler_des_agents(("Koffi", ""))
    with pytest.raises(TypeError, match="avec son id"):
        lot.retenir(lot.prets[0], None)


@pytest.mark.parametrize(
    ("numeros", "conseil"),
    [
        ((), "Le nom d'une autre ligne de ce fichier"),
        # Donné par la base : le fichier n'en a pas la colonne, et rien n'y nomme une ligne.
        ((Colonne("Dossier", "dossier", donnee=True),), "Le nom d'un élément qui existe déjà"),
    ],
)
def test_le_modele_ne_promet_que_ce_que_l_import_sait_relier(
    numeros: tuple[Colonne, ...], conseil: str
) -> None:
    class Affaire(Agent):
        """Un agent qui a aussi un numéro, donné par la base."""

        dossier: str

    colonnes = (*numeros, Colonne("Nom", "nom"), Colonne("Chef", "chef"))
    attendu = replace(AGENTS, classeur=Classeur("Agents", Affaire, colonnes))
    aide = str(relire(ecrire_le_modele(attendu))[AIDE])
    assert conseil in aide
    assert ("une autre ligne de ce fichier" in aide) is (not numeros)
