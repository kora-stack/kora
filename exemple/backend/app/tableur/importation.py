"""Ajouter des éléments à un module depuis un fichier Excel.

Un module dit dans son « excel.py » ce qu'un fichier peut lui apporter. Le reste est ici : retrouver
les colonnes, lire chaque case, chercher par leur nom les éléments désignés, et passer chaque
élément par les mêmes contrôles qu'une saisie à la page.

Rien n'est deviné, et tout ce qui ne va pas est dit en une fois, avec sa feuille et sa ligne.

Example:
    Le « excel.py » d'un module de prêts::

        IMPORT = Import(EXCEL, contrat.PretSaisie, metier.verifier, liens=depot.LIENS)
"""

from bisect import bisect_left
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, cast, get_origin
from uuid import UUID, uuid7

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.boucles import SOI_MEME
from app.base.liens import ABSENT, INTERDIT, Designer, Lien
from app.base.modeles import Modele
from app.base.periodes import (
    Essai,
    Moment,
    Periode,
    champs_de_la_periode,
    dire_le_chevauchement,
    finir,
    gene,
    lire_les_periodes,
    lire_les_periodes_prises,
)
from app.base.unicite import (
    PRIS,
    Occupation,
    champs_uniques,
    lire_les_ensembles,
    lire_les_ensembles_pris,
    lire_les_prises,
)
from app.contrats.commun import ControleDImport, RefusDImport
from app.erreurs import dire_le_refus
from app.forme import Forme, champs_caches, genres
from app.saisie import SaisieRefuseeError, normaliser
from app.tableur.cases import (
    OBLIGATOIRE,
    CaseRefuseeError,
    choisir_la_lecture,
    ecrire_la_case,
    est_vide,
    lire_un_texte,
    sans_accent,
    simplifier,
)
from app.tableur.classeur import NUMERO, Classeur, Colonne, forme_des_lignes, nommer_les_feuilles
from app.tableur.lecture import Feuille, nommer_la_colonne

LIGNES_MAXIMALES = 5_000
"""Lignes remplies d'une feuille, au plus."""

REFUS_MONTRES = 200
"""Refus donnés à la page, au plus. Elle dit combien il y en a en tout."""

AIDE = "Mode d'emploi"
CHOIX = "Choix"
"""Feuilles que le modèle ajoute pour la personne. Leur contenu n'est jamais lu."""

_ELEMENT = ""
"""Champ de la première feuille : ses lignes sont les éléments eux-mêmes."""


def _finir(phrase: str) -> str:
    """Termine une phrase écrite par l'équipe, pour qu'une autre la suive.

    Args:
        phrase: La phrase, avec ou sans son point.

    Returns:
        La même, avec un point s'il manquait.
    """
    return phrase if phrase.endswith((".", "!", "?", "…")) else f"{phrase}."


@dataclass(frozen=True, slots=True)
class Entree:
    """Une colonne qu'une personne peut remplir.

    Attributes:
        titre: Son titre.
        champ: Le champ de la saisie qu'elle remplit.
        admis: Types que ce champ admet.
        lire: Lit une de ses cases.
        obligatoire: Vrai si aucune case ne peut rester vide.
        choix: Nom à l'écran de chaque valeur, pour une liste de choix.
        lien: Où chercher l'élément qu'elle nomme, si c'en est un.
        unite: Pour un nombre, ce qui se lit à côté. Son titre la porte déjà.
        decimales: Pour un nombre à virgule, ses chiffres après la virgule. None pour une somme.
    """

    titre: str
    champ: str
    admis: frozenset[object]
    lire: Callable[[object], object]
    obligatoire: bool
    choix: Mapping[str, str]
    lien: Lien | None
    unite: str = ""
    decimales: int | None = None

    @property
    def plusieurs(self) -> bool:
        """Dit si une case porte plusieurs choix, séparés par des virgules."""
        return bool(self.choix) and any(get_origin(genre) is list for genre in self.admis)


@dataclass(frozen=True, slots=True)
class Table:
    """Une feuille qu'une personne peut remplir.

    Attributes:
        nom: Son nom.
        champ: Le champ qui porte ses lignes, ou un texte vide pour les éléments eux-mêmes.
        lue: Forme de ce qui se lit à la page, qui dit quels champs sont réservés.
        saisie: Forme de ce qui se remplit.
        entrees: Ses colonnes.
        absentes: Titres que l'export écrit et que l'import ne lit pas, comme « Validation ».
        a_la_main: Titres des champs qui ne se remplissent qu'à la page, comme les fichiers joints.
        donnees: Titres des champs que la base donne seule, comme un numéro.
        sans_colonne: Valeur des champs que le contrat veut toujours, quand le fichier ne les a pas.
    """

    nom: str
    champ: str
    lue: type[Forme]
    saisie: type[Forme]
    entrees: tuple[Entree, ...]
    absentes: frozenset[str]
    a_la_main: frozenset[str]
    donnees: frozenset[str]
    sans_colonne: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Import[Saisie: Forme]:
    """Ce qu'un fichier Excel peut apporter à un module. À créer une fois, au démarrage.

    Attributes:
        classeur: Ce que le module exporte. L'import lit les mêmes colonnes, sous les mêmes titres.
        saisie: Forme de ce qu'une personne remplit, tirée du contrat.
        verifier: « verifier » de « metier.py » : les mêmes règles qu'à la page.
        liens: « LIENS » de « depot.py ».
        liens_des_lignes: La même chose pour chaque groupe de lignes, par champ.
        designer: « designer » de « depot.py », pour dire quels noms existent déjà. None ne dit
            rien.
        colonnes: Colonnes que l'import lit en plus de celles de l'export.
        uniques: Modèle du module, s'il a des champs « unique », un « Ensemble »
            (app/base/unicite.py) ou une « Periode » (app/base/periodes.py) : le contrôle dit alors
            ce qui est déjà pris.
        tables: Les feuilles, calculées au démarrage.
    """

    classeur: Classeur
    saisie: type[Saisie]
    verifier: Callable[[Saisie], Saisie]
    liens: Mapping[str, Lien] = field(default_factory=dict[str, Lien])
    liens_des_lignes: Mapping[str, Mapping[str, Lien]] = field(
        default_factory=dict[str, Mapping[str, Lien]]
    )
    designer: Designer | None = None
    colonnes: tuple[Colonne, ...] = ()
    uniques: type[Modele] | None = None
    tables: tuple[Table, ...] = field(init=False)

    def __post_init__(self) -> None:
        """Prépare les feuilles, et contrôle que chaque champ obligatoire a sa colonne.

        Raises:
            ValueError: Un champ obligatoire n'a pas de colonne, ou deux colonnes ont le même titre.
                Le message dit quoi écrire dans « excel.py ».
        """
        classeur = self.classeur
        noms = nommer_les_feuilles(
            [classeur.titre, *(groupe.titre for groupe in classeur.lignes), AIDE, CHOIX]
        )
        tables = [
            _preparer(
                noms[0],
                _ELEMENT,
                (classeur.forme, self.saisie),
                (*classeur.colonnes, *self.colonnes),
                self.liens,
            )
        ]
        for nom, groupe in zip(noms[1:], classeur.lignes, strict=False):
            formes = tuple(
                forme_des_lignes(forme, groupe.champ) for forme in (classeur.forme, self.saisie)
            )
            # Des lignes que l'export montre, et qu'une saisie ne remplit pas.
            if formes[0] is not None and formes[1] is not None:
                liens = self.liens_des_lignes.get(groupe.champ, {})
                tables.append(
                    _preparer(
                        nom,
                        groupe.champ,
                        (formes[0], formes[1]),
                        groupe.colonnes,
                        liens,
                        classeur.colonnes[0].titre_complet,
                    )
                )
        object.__setattr__(self, "tables", tuple(tables))

    @property
    def feuilles_d_aide(self) -> tuple[str, str]:
        """Noms des deux feuilles que le modèle ajoute."""
        classeur = self.classeur
        noms = nommer_les_feuilles(
            [classeur.titre, *(groupe.titre for groupe in classeur.lignes), AIDE, CHOIX]
        )
        return noms[-2], noms[-1]

    def visibles(self, table: Table) -> list[Entree]:
        """Donne les colonnes d'une feuille que la personne de la demande peut remplir.

        Args:
            table: La feuille.

        Returns:
            Ses colonnes, sans celles d'un champ réservé qui lui est fermé.
        """
        caches = champs_caches(table.lue)
        return [entree for entree in table.entrees if entree.champ not in caches]


@dataclass(slots=True)
class _Ligne:
    """Une ligne remplie d'une feuille.

    Attributes:
        rang: Son numéro dans le tableur.
        numero: Ce que porte sa colonne « N° ».
        valeurs: Ce qui a été lu, par champ.
        refusees: Champs déjà refusés.
    """

    rang: int
    numero: str
    valeurs: dict[str, object]
    refusees: set[str] = field(default_factory=set[str])


@dataclass(slots=True)
class _Element[Saisie: Forme]:
    """Un élément du fichier, avec ses lignes.

    Attributes:
        ligne: Sa ligne de la première feuille.
        lignes: Celles des autres feuilles, par champ.
        refuse: Vrai s'il a quelque chose à corriger.
        valeurs: Ses champs, tels qu'ils sont donnés au contrat.
        saisie: Ce que le contrat en fait, puis ce que le module en garde. None si le contrat le
            refuse.
        id: Ce qui le désigne dans le fichier.
        enregistre: Celui que la base lui donne en l'ajoutant. None avant.
        vers: L'élément du fichier qu'il désigne lui-même, comme son responsable.
        etage: Combien le séparent, dans le fichier, de celui qui ne désigne personne, lui compris.
            Zéro : pas encore compté.
    """

    ligne: _Ligne
    lignes: dict[str, list[_Ligne]] = field(default_factory=dict[str, list[_Ligne]])
    refuse: bool = False
    valeurs: Mapping[str, object] = field(default_factory=dict[str, object])
    saisie: Saisie | None = None
    id: UUID = field(default_factory=uuid7)
    enregistre: UUID | None = None
    vers: _Element[Saisie] | None = None
    etage: int = 0


class Lot[Saisie: Forme]:
    """Les éléments d'un fichier, contrôlés un par un. Rien n'est enregistré ici.

    « lire », « chercher », « controler », puis « comparer ». « lire » et « controler » calculent,
    parfois plus d'une seconde : une route les fait à côté des autres demandes
    (app/tableur/entree.py). Les deux autres interrogent la base.
    """

    def __init__(self, description: Import[Saisie]) -> None:
        """Commence un lot vide.

        Args:
            description: Ce que le module attend.
        """
        self._import = description
        self._visibles = {table.champ: description.visibles(table) for table in description.tables}
        self._elements: list[_Element[Saisie]] = []
        self._refus: list[RefusDImport] = []
        self._remarques: list[str] = []
        self._numeros_du_fichier: list[str] = []
        self._noms: dict[Designer, set[str]] = {}
        self._trouves: dict[Designer, Mapping[str, Sequence[UUID]]] = {}
        # Un élément du fichier peut en désigner un autre : son champ, et ceux qui portent un nom.
        self._soi = next(
            (entree for entree in self._visibles[_ELEMENT] if entree.lien and entree.lien.soi), None
        )
        self._nommes: dict[str, list[_Element[Saisie]]] = {}
        # Le nom de ceux que le fichier désigne et qui existent déjà.
        self._enregistres: Mapping[UUID, str] = {}

    @property
    def saisies(self) -> list[Saisie]:
        """Les éléments prêts, dans l'ordre où les ajouter : voir « prets »."""
        return [element.saisie for element in self.prets if element.saisie is not None]

    @property
    def prets(self) -> list[_Element[Saisie]]:
        """Les éléments qui n'ont rien à corriger, dans l'ordre du fichier.

        Si l'un en désigne un autre, celui-ci vient d'abord : il faut l'enregistrer avant.
        """
        prets = [element for element in self._elements if not element.refuse]
        if self._soi is None:
            return prets
        return sorted(prets, key=lambda element: element.etage)

    def relier(self, element: _Element[Saisie]) -> Saisie:
        """Donne la saisie d'un élément, au moment de l'ajouter.

        Args:
            element: L'un de « prets ».

        Returns:
            La saisie. Si elle désigne un autre élément du fichier, c'est par l'identifiant que la
            base vient de donner à celui-ci : voir « retenir ».
        """
        saisie = cast("Saisie", element.saisie)
        if self._soi is None or element.vers is None:
            return saisie
        return saisie.model_copy(update={self._soi.champ: element.vers.enregistre})

    def retenir(self, element: _Element[Saisie], ajoute: object) -> None:
        """Note l'identifiant qu'un élément vient de recevoir, pour ceux qui le désignent.

        Args:
            element: L'un de « prets ».
            ajoute: Ce que la fonction qui l'a ajouté a rendu.

        Raises:
            TypeError: Elle ne rend pas l'élément enregistré, avec son « id ».
        """
        if self._soi is None:
            return
        id = getattr(ajoute, "id", None)
        if not isinstance(id, UUID):
            raise TypeError("la fonction qui ajoute doit rendre l'élément enregistré, avec son id")
        element.enregistre = id

    def lire(self, feuilles: Mapping[str, Feuille]) -> None:
        """Lit toutes les cases du fichier.

        Args:
            feuilles: Les feuilles, telles que « ouvrir » les rend.
        """
        choisies = self._reconnaitre(feuilles)
        premiere, *autres = self._import.tables
        lignes = self._lire_la_feuille(premiere, choisies.get(premiere.champ))
        self._elements = [_Element[Saisie](ligne) for ligne in lignes]
        if not lignes and not self._refus:
            self._refuser(premiere, None, None, "Aucune ligne n'est remplie sous les titres.")
        par_numero: dict[str, _Element[Saisie]] = {}
        doubles: list[_Element[Saisie]] = []
        for element in self._elements:
            if element.ligne.numero in par_numero:
                doubles.append(element)
            elif element.ligne.numero:
                par_numero[element.ligne.numero] = element
        for table in autres:
            for ligne in self._lire_la_feuille(table, choisies.get(table.champ)):
                porteur = par_numero.get(ligne.numero)
                if porteur is None:
                    self._refuser(table, ligne.rang, NUMERO, _sans_porteur(ligne, premiere))
                    continue
                porteur.lignes.setdefault(table.champ, []).append(ligne)
                porteur.refuse |= bool(ligne.refusees)
        if any(element.lignes for element in self._elements):
            for element in doubles:
                element.refuse = True
                raison = f"Le numéro {element.ligne.numero} est déjà pris par une autre ligne."
                self._refuser(premiere, element.ligne.rang, NUMERO, raison)

    async def chercher(self, session: AsyncSession, peut: Callable[[str], bool]) -> None:
        """Cherche les éléments que le fichier nomme, et ceux qui existent déjà.

        Args:
            session: Session de la base.
            peut: Dit si la personne a un droit.
        """
        for table in self._import.tables:
            for entree in self._visibles[table.champ]:
                if entree.lien is None or entree.lien.designer is None:
                    continue
                nommantes = [
                    ligne
                    for ligne in self._lignes(table)
                    if ligne.valeurs.get(entree.champ) is not None
                ]
                if nommantes and not peut(entree.lien.droit):
                    self._refuser(table, None, entree.titre, INTERDIT)
                    for ligne in nommantes:
                        ligne.valeurs[entree.champ] = None
                        ligne.refusees.add(entree.champ)
                    continue
                noms = {str(ligne.valeurs[entree.champ]) for ligne in nommantes}
                self._noms.setdefault(entree.lien.designer, set()).update(noms)
        for designer, noms in self._noms.items():
            self._trouves[designer] = await designer(session, noms)
        if self._soi and (lien := self._soi.lien) and lien.designer:
            trouves = self._trouves.get(lien.designer, {}).values()
            self._enregistres = await lien.nommer(session, {id for ids in trouves for id in ids})
        await self._remarquer_les_noms(session)

    def controler(self) -> None:
        """Contrôle chaque élément comme s'il venait de la page."""
        if self._soi is not None:
            nommante = self._import.classeur.colonnes[0].champ
            for element in self._elements:
                if (nom := element.ligne.valeurs.get(nommante)) is not None:
                    self._nommes.setdefault(sans_accent(str(nom)), []).append(element)
        for element in self._elements:
            valeurs = self._remplir(self._import.tables[0], element.ligne, element)
            for table in self._import.tables[1:]:
                valeurs[table.champ] = [
                    self._remplir(table, ligne, element)
                    for ligne in element.lignes.get(table.champ, [])
                ]
            self._verifier(element, valeurs)
            self._suivre_le_module(element)
        self._refuser_les_boucles()

    async def comparer(self, session: AsyncSession) -> None:
        """Refuse une valeur unique qu'un élément enregistré a déjà, ou une ligne plus haut.

        Des champs qui ne reviennent pas tous ensemble sont comparés de même, et des périodes.

        Après « controler » : c'est la valeur que le module gardera qui compte. La base échouerait
        aussi sur un nombre que le contrat refuse.

        Args:
            session: Session de la base.
        """
        modele = self._import.uniques
        if modele is None:
            return
        visibles = {entree.champ for entree in self._visibles[self._import.tables[0].champ]}
        for champ in champs_uniques(modele):
            if champ in visibles:
                portees = self._portees([champ])
                essais = await lire_les_prises(session, modele, champ, [v for _, (v,) in portees])
                self._refuser_les_doubles(
                    champ, PRIS, [(element, essais[v]) for element, (v,) in portees]
                )
        for ensemble in lire_les_ensembles(modele):
            # Une colonne fermée à la personne : la base juge seule, sans rien dire de sa valeur.
            if visibles.issuperset(ensemble.champs):
                portees = self._portees(ensemble.champs)
                pris = await lire_les_ensembles_pris(
                    session, modele, ensemble, [valeurs for _, valeurs in portees]
                )
                self._refuser_les_doubles(
                    ensemble.champs[-1],
                    ensemble.phrase,
                    [(element, pris[valeurs]) for element, valeurs in portees],
                )
        for debut, periode in lire_les_periodes(modele):
            if visibles.issuperset(champs_de_la_periode(debut, periode)):
                await self._comparer_les_periodes(session, modele, debut, periode)

    async def _comparer_les_periodes(
        self, session: AsyncSession, modele: type[Modele], debut: str, periode: Periode
    ) -> None:
        """Refuse une période qu'un élément enregistré occupe déjà, ou une ligne plus haut.

        Args:
            session: Session de la base.
            modele: Modèle du module.
            debut: Champ où la période commence.
            periode: La règle.
        """
        bout = periode.fin or periode.duree or ""
        toutes = [
            (element, Essai(tuple(occupe), cast("Moment", de), finir(cast("Moment", de), a)))
            for element, (*occupe, de, a) in self._portees([*periode.occupe, debut, bout])
            if not (periode.sauf and _garder(element, periode.sauf[0]) == periode.sauf[1])
        ]
        # Comme pour la base, une période vide ou à l'envers n'occupe rien.
        portees = [(element, essai) for element, essai in toutes if essai.fin > essai.debut]
        dites = await lire_les_periodes_prises(
            session, modele, debut, periode, [essai for _, essai in portees]
        )
        # Au même endroit, la première ligne garde sa place. Rangées par début, celles qui l'ont
        # ne se chevauchent pas : seules les deux voisines peuvent gêner.
        lues: dict[str, list[tuple[Essai, int]]] = {}
        for (element, essai), dite in zip(portees, dites, strict=True):
            la = lues.setdefault(dite.cle, [])
            place = bisect_left(la, essai.debut, key=_commencer)
            voisines = la[max(place - 1, 0) : place + 1]
            avant = next((rang for autre, rang in voisines if gene(autre, essai)), None)
            if dite.prise:
                raison = dire_le_chevauchement(periode.phrase, dite.prise)
                self._situer(element, [debut], raison)
            elif avant is not None:
                self._situer(element, [debut], f"{periode.phrase} Voyez la ligne {avant}.")
            else:
                la.insert(place, (essai, element.ligne.rang))

    def _portees(self, champs: Sequence[str]) -> list[tuple[_Element[Saisie], tuple[object, ...]]]:
        """Donne ce que chaque élément a dans des champs.

        Args:
            champs: Leurs noms.

        Returns:
            Chaque élément et ses valeurs, sauf s'il en manque une : rien n'est alors comparé.
        """
        toutes = (
            (element, tuple(_garder(element, champ) for champ in champs))
            for element in self._elements
        )
        return [
            (element, valeurs)
            for element, valeurs in toutes
            if not any(valeur in (None, "") for valeur in valeurs)
        ]

    def _refuser_les_doubles(
        self, champ: str, phrase: str, essais: Sequence[tuple[_Element[Saisie], Occupation]]
    ) -> None:
        """Refuse ce qu'un élément enregistré a déjà, ou une ligne plus haut.

        Args:
            champ: Celui sous lequel le refus se montre.
            phrase: Ce qu'il dit.
            essais: Chaque élément, et ce que ses valeurs valent aux yeux de la règle.
        """
        premieres: dict[str, int] = {}
        for element, essai in essais:
            premiere = premieres.setdefault(essai.cle, element.ligne.rang)
            if essai.prise:
                self._situer(element, [champ], phrase)
            elif premiere != element.ligne.rang:
                raison = (
                    f"La ligne {premiere} a déjà cette valeur."
                    if phrase == PRIS
                    else f"{_finir(phrase)} Voyez la ligne {premiere}."
                )
                self._situer(element, [champ], raison)

    def dire(self) -> ControleDImport:
        """Donne le résultat du contrôle.

        Returns:
            Ce que la page montre. Sans aucun refus, « saisies » peut être ajouté.
        """
        ordre = {table.nom: rang for rang, table in enumerate(self._import.tables)}
        ranges = sorted(self._refus, key=lambda refus: (ordre[refus.feuille], refus.ligne or 0))
        return ControleDImport(
            prets=len(self.saisies),
            a_corriger=sum(element.refuse for element in self._elements),
            refus=ranges[:REFUS_MONTRES],
            refus_en_tout=len(ranges),
            remarques=self._remarques,
        )

    def situer(self, element: _Element[Saisie], refus: Mapping[str, str]) -> None:
        """Note le refus d'un élément au moment de l'ajouter.

        Args:
            element: L'un de « prets ».
            refus: Ce qui ne va pas, par champ, comme dans « SaisieRefuseeError ».
        """
        for champ, raison in refus.items():
            self._situer(element, champ.split("."), raison)

    def _lignes(self, table: Table) -> Iterable[_Ligne]:
        """Parcourt les lignes d'une feuille.

        Args:
            table: La feuille.

        Returns:
            Ses lignes, dans l'ordre des éléments.
        """
        if table.champ == _ELEMENT:
            return (element.ligne for element in self._elements)
        return (
            ligne for element in self._elements for ligne in element.lignes.get(table.champ, [])
        )

    def _refuser(self, table: Table, rang: int | None, colonne: str | None, raison: str) -> None:
        """Note un refus.

        Args:
            table: La feuille.
            rang: Le numéro de la ligne, ou None pour toute la feuille.
            colonne: Titre de la colonne, ou None.
            raison: Ce qui ne va pas.
        """
        self._refus.append(
            RefusDImport(feuille=table.nom, ligne=rang, colonne=colonne, raison=raison)
        )

    def _reconnaitre(self, feuilles: Mapping[str, Feuille]) -> dict[str, tuple[str, Feuille]]:
        """Retrouve chaque feuille attendue, et refuse celles qui ne le sont pas.

        Args:
            feuilles: Les feuilles du fichier.

        Returns:
            Celles qui servent, par champ, avec leur nom dans le fichier.
        """
        premiere = self._import.tables[0]
        # « Sans rien » : Excel en ouvre parfois trois à la création d'un fichier.
        remplies = {
            nom: feuille
            for nom, feuille in feuilles.items()
            if any(not est_vide(case) for ligne in feuille for case in ligne)
        }
        attendues = {simplifier(table.nom): table.champ for table in self._import.tables}
        aides = {simplifier(nom) for nom in self._import.feuilles_d_aide}
        choisies: dict[str, tuple[str, Feuille]] = {}
        inconnues: list[str] = []
        for nom, feuille in remplies.items():
            champ = attendues.get(simplifier(nom))
            if champ in choisies:
                raison = (
                    f"Deux feuilles portent ce nom : « {choisies[champ][0]} » et « {nom} ». "
                    "Réunissez-les, ou retirez-en une."
                )
                table = next(table for table in self._import.tables if table.champ == champ)
                self._refuser(table, None, None, raison)
            elif champ is not None:
                choisies[champ] = (nom, feuille)
            elif simplifier(nom) not in aides:
                inconnues.append(nom)
        if _ELEMENT not in choisies and len(remplies) == 1 and inconnues:
            # Une seule feuille, sous un autre nom : c'est forcément elle.
            nom = inconnues.pop()
            choisies[_ELEMENT] = (nom, remplies[nom])
        if _ELEMENT not in choisies:
            raison = f"Il manque la feuille « {premiere.nom} », ou elle est vide."
            self._refuser(premiere, None, None, raison)
        for nom in inconnues:
            attendus = ", ".join(f"« {table.nom} »" for table in self._import.tables)
            raison = (
                f"La feuille « {nom} » n'est pas attendue. Retirez-la, ou nommez-la {attendus}."
            )
            self._refuser(premiere, None, None, raison)
        return choisies

    def _lire_la_feuille(self, table: Table, choisie: tuple[str, Feuille] | None) -> list[_Ligne]:
        """Lit les lignes remplies d'une feuille.

        Args:
            table: La feuille attendue.
            choisie: Celle du fichier, avec son nom, ou None s'il n'en a pas.

        Returns:
            Ses lignes. Une ligne vide, ou qui n'a que son numéro, n'en est pas une.
        """
        if choisie is None:
            return []
        feuille = choisie[1]
        titres = next(
            rang for rang, ligne in enumerate(feuille) if any(not est_vide(case) for case in ligne)
        )
        places = self._reconnaitre_les_titres(table, feuille[titres], feuille[titres + 1 :])
        if places is None:
            return []
        numeros, entrees = places
        lignes: list[_Ligne] = []
        for rang, cases in enumerate(feuille[titres + 1 :], titres + 2):
            if all(est_vide(cases[place]) for place in entrees):
                continue
            if len(lignes) == LIGNES_MAXIMALES:
                self._refuser(
                    table,
                    None,
                    None,
                    f"Cette feuille a plus de {LIGNES_MAXIMALES} lignes. Partagez-la en plusieurs "
                    "fichiers.",
                )
                return []
            numero = "" if numeros is None else ecrire_la_case(cases[numeros])
            ligne = _Ligne(rang, numero, {})
            for place, entree in entrees.items():
                self._lire_la_case(table, ligne, entree, cases[place])
            lignes.append(ligne)
        return lignes

    def _reconnaitre_les_titres(
        self, table: Table, titres: Sequence[object], suite: Feuille
    ) -> tuple[int | None, dict[int, Entree]] | None:
        """Retrouve les colonnes d'une feuille d'après leurs titres.

        Args:
            table: La feuille attendue.
            titres: Ses titres.
            suite: Les lignes sous ses titres.

        Returns:
            La place de la colonne « N° », s'il y en a une, et celle de chaque colonne à lire. None
            s'il en manque, ou s'il y en a trop : lire la suite répéterait la même faute à chaque
            ligne.
        """
        avant = len(self._refus)
        attendues = {simplifier(entree.titre): entree for entree in self._visibles[table.champ]}
        numeros = self._trouver_les_numeros(table, titres, attendues)
        places: dict[str, int] = {}
        for place, case in enumerate(titres):
            titre = ecrire_la_case(case)
            cle = simplifier(titre)
            remplie = any(not est_vide(cases[place]) for cases in suite)
            if place == numeros:
                continue
            if cle in attendues:
                # L'export répète le nom de l'élément devant ses lignes : la seconde colonne du même
                # titre est alors celle de la ligne.
                if cle in places and cle not in table.absentes:
                    self._refuser(table, None, titre, "Deux colonnes ont ce titre.")
                places[cle] = place
            elif remplie and cle in table.a_la_main:
                self._remarques.append(f"« {titre} » ne s'importe pas : remplissez-la à la page.")
            elif remplie and cle in table.donnees:
                self._remarques.append(
                    f"« {titre} » ne s'importe pas : chaque élément ajouté reçoit le numéro "
                    "suivant."
                )
                if cle == simplifier(self._import.classeur.colonnes[0].titre_complet):
                    # Il nomme l'élément : c'est lui qui dira si le fichier a déjà été importé.
                    self._numeros_du_fichier = [
                        ecrire_la_case(cases[place])
                        for cases in suite
                        if not est_vide(cases[place])
                    ]
            elif remplie and cle not in table.absentes | table.a_la_main | table.donnees:
                raison = (
                    "Cette colonne n'est pas attendue. Retirez-la, ou reprenez le titre du modèle."
                    if titre
                    else f"La colonne {nommer_la_colonne(place)} n'a pas de titre."
                )
                self._refuser(table, None, titre or None, raison)
        for cle, entree in attendues.items():
            if cle not in places and entree.obligatoire:
                self._refuser(table, None, entree.titre, "Cette colonne manque.")
        if table.champ != _ELEMENT and numeros is None:
            premiere = self._import.tables[0].nom
            raison = f"Cette colonne manque. Elle dit à quelle ligne de « {premiere} » chacune va."
            self._refuser(table, None, NUMERO, raison)
        if len(self._refus) > avant:
            return None
        vides = [entree.titre for cle, entree in attendues.items() if cle not in places]
        if vides:
            noms = ", ".join(f"« {titre} »" for titre in vides)
            self._remarques.append(f"Colonnes absentes, qui resteront vides : {noms}.")
        return numeros, {place: attendues[cle] for cle, place in places.items()}

    def _trouver_les_numeros(
        self, table: Table, titres: Sequence[object], attendues: Container[str]
    ) -> int | None:
        """Retrouve la colonne « N° », qui relie les lignes à leur élément.

        Args:
            table: La feuille attendue.
            titres: Ses titres.
            attendues: Titres des colonnes à lire, simplifiés.

        Returns:
            Sa place, ou None si la feuille n'en a pas.
        """
        cle = simplifier(NUMERO)
        places = [
            place for place, case in enumerate(titres) if simplifier(ecrire_la_case(case)) == cle
        ]
        # Un champ du module peut porter ce nom, comme le « N° » d'une facture. La première colonne
        # est alors la nôtre, comme dans l'export et le modèle. Seule, elle est celle du champ :
        # sans autre feuille à relier, une personne n'écrit pas la nôtre.
        seule = len(places) == 1 and cle in attendues and table.champ == _ELEMENT
        return places[0] if places and not seule else None

    def _lire_la_case(self, table: Table, ligne: _Ligne, entree: Entree, case: object) -> None:
        """Lit une case, ou note pourquoi elle ne convient pas.

        Args:
            table: Sa feuille.
            ligne: Sa ligne, qui reçoit la valeur.
            entree: Sa colonne.
            case: Ce qui y est écrit.
        """
        ligne.valeurs[entree.champ] = None
        raison = OBLIGATOIRE if entree.obligatoire else None
        if not est_vide(case):
            try:
                ligne.valeurs[entree.champ] = entree.lire(case)
                return
            except CaseRefuseeError as refus:
                raison = str(refus)
        if raison:
            ligne.refusees.add(entree.champ)
            self._refuser(table, ligne.rang, entree.titre, raison)

    async def _remarquer_les_noms(self, session: AsyncSession) -> None:
        """Dit combien d'éléments du fichier portent un nom déjà pris.

        Importer deux fois le même fichier est l'erreur la plus courante. Ce n'est pas un refus :
        deux personnes peuvent avoir le même nom.

        Args:
            session: Session de la base.
        """
        visibles = self._visibles[_ELEMENT]
        nommante = self._import.classeur.colonnes[0].champ if visibles else ""
        noms = [
            str(nom)
            for element in self._elements
            if (nom := element.ligne.valeurs.get(nommante)) is not None
        ]
        if doubles := len(noms) - len(set(noms)):
            pluriel = "s répètent" if doubles > 1 else " répète"
            self._remarques.append(f"{doubles} ligne{pluriel} un nom déjà écrit plus haut.")
        noms = noms or self._numeros_du_fichier
        if self._import.designer is None or not noms:
            return
        deja = await self._import.designer(session, set(noms))
        if pris := sum(nom in deja for nom in noms):
            debut = "1 nom existe" if pris == 1 else f"{pris} noms existent"
            exemples = ", ".join(islice(dict.fromkeys(nom for nom in noms if nom in deja), 3))
            self._remarques.append(
                f"{debut} déjà dans « {self._import.classeur.titre} », comme {exemples}. "
                "Ils seront ajoutés une seconde fois."
            )

    def _remplir(self, table: Table, ligne: _Ligne, element: _Element[Saisie]) -> dict[str, object]:
        """Prépare les champs d'une ligne, avec l'identifiant de ce qu'elle nomme.

        Args:
            table: Sa feuille.
            ligne: La ligne.
            element: L'élément à qui elle est.

        Returns:
            Les valeurs, par champ.
        """
        valeurs = {**table.sans_colonne, **ligne.valeurs}
        for entree in self._visibles[table.champ]:
            nom = valeurs.get(entree.champ)
            if entree.lien is None or entree.lien.designer is None or nom is None:
                continue
            trouves = self._trouves.get(entree.lien.designer, {}).get(str(nom), ())
            if entree.lien.soi:
                trouves, element.vers = self._trouver_ici_aussi(str(nom), trouves)
            if element.vers is element:
                # Son propre nom, et personne d'autre ne le porte.
                element.vers, valeurs[entree.champ] = None, None
                ligne.refusees.add(entree.champ)
                self._refuser(table, ligne.rang, entree.titre, SOI_MEME)
                continue
            if len(trouves) == 1:
                valeurs[entree.champ] = trouves[0]
                continue
            valeurs[entree.champ] = None
            ligne.refusees.add(entree.champ)
            self._refuser(
                table,
                ligne.rang,
                entree.titre,
                entree.lien.homonymes.format(nombre=len(trouves), nom=nom)
                if trouves
                else f"« {nom} » : {entree.lien.absent}"
                if entree.lien.absent != ABSENT
                else f"« {nom} » n'existe pas, ou vous ne pouvez pas le voir. "
                "Ajoutez-le d'abord, ou corrigez son nom.",
            )
        element.refuse |= bool(ligne.refusees)
        return valeurs

    def _trouver_ici_aussi(
        self, nom: str, enregistres: Sequence[UUID]
    ) -> tuple[Sequence[UUID], _Element[Saisie] | None]:
        """Cherche un nom dans le fichier, en plus de la base, selon la règle de « designer ».

        Args:
            nom: Le nom écrit.
            enregistres: Ceux que la base a trouvés.

        Returns:
            Ceux qui le portent, d'où qu'ils viennent. Accents et majuscules ne comptent pas, sauf
            si un seul a le nom exact. Puis celui du fichier, si c'est lui, et lui seul.
        """
        nommante = self._import.classeur.colonnes[0].champ
        portes = {id: self._enregistres.get(id) for id in enregistres}
        voisins = {voisin.id: voisin for voisin in self._nommes.get(sans_accent(nom), [])}
        portes |= {id: str(voisin.ligne.valeurs[nommante]) for id, voisin in voisins.items()}
        exacts = [id for id, porte in portes.items() if porte == nom]
        trouves = exacts if len(exacts) == 1 else list(portes)
        return trouves, voisins.get(trouves[0]) if len(trouves) == 1 else None

    def _suivre_le_module(self, element: _Element[Saisie]) -> None:
        """Oublie le lien d'un élément si « verifier » du module l'a retiré ou changé.

        Args:
            element: L'élément, vérifié.
        """
        if self._soi is None or element.vers is None or element.saisie is None:
            return
        if getattr(element.saisie, self._soi.champ) != element.vers.id:
            element.vers = None

    def _refuser_les_boucles(self) -> None:
        """Compte qui dépend de qui dans le fichier, et refuse une fois chaque tour qui se ferme."""
        for element in self._elements:
            chaine: list[_Element[Saisie]] = []
            haut: _Element[Saisie] | None = element
            # Chacun n'est compté qu'une fois, même au bout d'une longue chaîne.
            while haut is not None and haut.etage == 0:
                haut.etage = -1
                chaine.append(haut)
                haut = haut.vers
            if haut is not None and haut.etage == -1:
                self._refuser_un_tour(chaine[chaine.index(haut) :])
            etage = haut.etage if haut is not None and haut.etage > 0 else 0
            for etage_du_dessous, autre in enumerate(reversed(chaine), etage + 1):
                autre.etage = etage_du_dessous

    def _refuser_un_tour(self, tour: Sequence[_Element[Saisie]]) -> None:
        """Refuse des éléments qui dépendent l'un de l'autre, à la dernière de leurs lignes.

        Args:
            tour: Ces éléments. Le dernier désigne le premier.
        """
        dernier = max(tour, key=lambda element: element.ligne.rang)
        designe = dernier.vers
        if designe is None or self._soi is None:
            return
        nommante = self._import.classeur.colonnes[0].champ
        lui, elle = (element.ligne.valeurs[nommante] for element in (designe, dernier))
        raison = f"« {lui} » dépend déjà de « {elle} » : voyez la ligne {designe.ligne.rang}."
        self._situer(dernier, [self._soi.champ], raison)

    def _verifier(self, element: _Element[Saisie], valeurs: Mapping[str, object]) -> None:
        """Passe un élément par le contrat, puis par les règles du module.

        Args:
            element: L'élément.
            valeurs: Ses champs.
        """
        element.valeurs = valeurs
        try:
            element.saisie = self._import.saisie.model_validate(valeurs)
            element.saisie = self._import.verifier(element.saisie)
        except ValidationError as erreur:
            for refus in erreur.errors(include_url=False, include_input=False):
                limites = refus.get("ctx", {})
                chemin = [str(partie) for partie in refus["loc"]]
                raison = (
                    f"{limites['max_length']} lignes au plus pour un même numéro."
                    if refus["type"] == "too_long" and chemin[0] in element.lignes
                    else dire_le_refus(refus["type"], refus["msg"], limites)
                )
                self._situer(element, chemin, raison)
        except SaisieRefuseeError as erreur:
            for champ, raison in erreur.refus.items():
                self._situer(element, champ.split("."), raison)

    def _situer(self, element: _Element[Saisie], chemin: Sequence[str], raison: str) -> None:
        """Retrouve la case qu'un refus désigne.

        Args:
            element: L'élément refusé.
            chemin: Le champ, comme « prix », ou « billets », « 0 », « place ».
            raison: Ce qui ne va pas.
        """
        table, ligne, champ = self._import.tables[0], element.ligne, chemin[0]
        for autre in self._import.tables[1:]:
            lignes = element.lignes.get(autre.champ, [])
            if autre.champ == chemin[0] and lignes:
                precis = len(chemin) > 2 and chemin[1].isdecimal() and int(chemin[1]) < len(lignes)
                table, champ = autre, chemin[2] if precis else ""
                ligne = lignes[int(chemin[1])] if precis else lignes[0]
        element.refuse = True
        if champ in ligne.refusees:
            # Sa case est déjà refusée, pour une raison plus proche de ce qui y est écrit.
            return
        ligne.refusees.add(champ)
        titre = next((entree.titre for entree in table.entrees if entree.champ == champ), None)
        # Un champ sans colonne est nommé dans la phrase : la personne le verra au moins là.
        self._refuser(
            table, ligne.rang, titre, raison if titre or not champ else f"« {champ} » : {raison}"
        )


def _commencer(place: tuple[Essai, int]) -> Moment:
    """Range une période déjà lue dans un fichier.

    Args:
        place: La période, et sa ligne.

    Returns:
        Son début.
    """
    return place[0].debut


def _garder(element: _Element[Any], champ: str) -> object:
    """Donne la valeur d'un champ, telle qu'elle serait enregistrée.

    Args:
        element: L'élément, contrôlé.
        champ: Nom du champ.

    Returns:
        La valeur du module. Si le contrat refuse un autre champ, celle du fichier : la personne
        apprend ainsi tout en une fois. None si ce champ est lui-même refusé.
    """
    if champ in element.ligne.refusees:
        return None
    if element.saisie is None:
        valeur = element.valeurs.get(champ)
    else:
        valeur = getattr(element.saisie, champ)
    return normaliser(valeur) if isinstance(valeur, str) else valeur


def _preparer(
    nom: str,
    champ: str,
    formes: tuple[type[Forme], type[Forme]],
    colonnes: Iterable[Colonne],
    liens: Mapping[str, Lien],
    nommante: str = "",
) -> Table:
    """Prépare une feuille à remplir.

    Args:
        nom: Son nom.
        champ: Le champ qui porte ses lignes, ou un texte vide.
        formes: La forme qui se lit, et celle qui se remplit.
        colonnes: Ses colonnes.
        liens: Champs qui désignent un élément d'un autre module.
        nommante: Titre de la colonne que l'export répète devant des lignes, pour dire à qui elles
            sont. L'import ne la lit pas : le numéro suffit.

    Returns:
        La feuille.

    Raises:
        ValueError: Un champ obligatoire n'a pas de colonne qui puisse le remplir, ou deux colonnes
            ont le même titre.
    """
    lue, saisie = formes
    champs = saisie.model_fields
    entrees: list[Entree] = []
    absentes = {simplifier(nommante)} - {""}
    a_la_main: set[str] = set()
    donnees: set[str] = set()
    for colonne in colonnes:
        cle = simplifier(colonne.titre_complet)
        trouve = champs.get(colonne.champ)
        admis = frozenset(genres(trouve.annotation)) if trouve else frozenset[object]()
        lien = liens.get(colonne.champ)
        if trouve is None:
            (donnees if colonne.donnee else absentes).add(cle)
            continue
        lire = (
            lire_un_texte
            if lien
            else choisir_la_lecture(set(admis), colonne.choix, colonne.decimales)
        )
        if lire is None or (lien is not None and lien.designer is None):
            a_la_main.add(cle)
            continue
        if any(simplifier(entree.titre) == cle for entree in entrees):
            titre = colonne.titre_complet
            raise ValueError(f"deux colonnes de « {nom} » ont le titre « {titre} »")
        entrees.append(
            Entree(
                colonne.titre_complet,
                colonne.champ,
                admis,
                lire,
                type(None) not in admis,
                colonne.choix,
                lien,
                colonne.unite,
                colonne.decimales,
            )
        )
    sans_colonne: dict[str, object] = {}
    remplis = {entree.champ for entree in entrees}
    for autre, decrit in champs.items():
        if not decrit.is_required():
            continue
        admis = genres(decrit.annotation)
        if type(None) in admis:
            # Même s'il a une colonne : le fichier peut ne pas l'avoir.
            sans_colonne[autre] = None
        elif autre in remplis:
            continue
        elif any(getattr(genre, "__origin__", None) is list for genre in admis) and not any(
            getattr(limite, "min_length", None) for limite in decrit.metadata
        ):
            sans_colonne[autre] = list[object]()
        else:
            raise ValueError(
                f"« {autre} » est obligatoire, et aucune colonne de « {nom} » ne peut le remplir : "
                "donnez-la à l'import, avec « colonnes », ou retirez l'import"
            )
    return Table(
        nom,
        champ,
        lue,
        saisie,
        tuple(entrees),
        frozenset(absentes),
        frozenset(a_la_main),
        frozenset(donnees),
        sans_colonne,
    )


def _sans_porteur(ligne: _Ligne, premiere: Table) -> str:
    """Explique qu'une ligne n'est à aucun élément.

    Args:
        ligne: La ligne.
        premiere: La feuille des éléments.

    Returns:
        La phrase.
    """
    if not ligne.numero:
        return f"Écrivez ici le numéro de sa ligne dans « {premiere.nom} »."
    return f"Le numéro {ligne.numero} n'est pas dans la colonne « {NUMERO} » de « {premiere.nom} »."
