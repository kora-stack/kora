"""Trouve ce que chaque page du front demande à l'API, pour « outils.carte ».

Le code du front ne s'exécute pas ici : il se lit. La lecture part de chaque page.tsx, suit ce
que la page emploie d'un fichier à l'autre, et relève les adresses qui commencent par « /api/ ».
Une adresse que le code calcule entièrement ne se voit pas. Dans le doute, rien n'est deviné : une
méthode, une fin d'adresse ou un droit qui ne se lit pas est rendu comme tel.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

ENTREE = "default"
"""Nom sous lequel un fichier donne sa page."""

SUR_TOUTE_PAGE = ("components/connecte.tsx", "components/barre-du-compte.tsx")
"""Ce qui entoure une page. Leurs appels, comme la lecture de la session, ne disent rien d'elle."""

REMPLIS_AILLEURS = (
    "components/conflit.tsx",
    "components/corbeille.tsx",
    "components/lien.tsx",
    "components/liste.tsx",
)
"""Ce qui reçoit son adresse de la page : l'appel se lit chez elle."""

ECARTES = ("components/kora/", "components/ui/", "contrats/")
"""Page de bienvenue de « kora dev », boutons et champs, et types issus des contrats."""

_NOM = r"[A-Za-z_$][\w$]*"
_TEXTE = r"""(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"""
_A_PART = re.compile(
    rf"(?P<texte>{_TEXTE})|/\*.*?\*/|//[^\n]*",
    re.DOTALL,
)
_DEBUT = re.compile(
    rf"^(?:export\s+)?(?P<defaut>default\s+)?(?:abstract\s+)?(?:async\s+)?"
    rf"(?:(?:function\*?|const|let|var|class|type|interface|enum)\s+"
    rf"(?:(?P<nom>{_NOM})|[{{\[](?P<noms>[^}}\]=]*(?:=[^}}\]]*)?)[}}\]]))?",
    re.MULTILINE,
)
_IMPORT = re.compile(
    # Ni « ( » ni « = » avant « from » : la recherche s'arrête vite dans tout autre export.
    r"^(?P<sens>import|export)\s+(?P<type>type\s+)?(?P<quoi>[^;\"'(=]*?)\bfrom\s*"
    r"[\"'](?P<source>[^\"']+)[\"']",
    re.MULTILINE,
)
_IMPORT_TARDIF = re.compile(
    r"\bimport\(\s*[\"'](?P<source>[^\"']+)[\"']\s*\)"
    rf"(?:\s*\.then\(\s*\(?(?P<tout>{_NOM})\)?\s*=>[\s({{]*(?:default:\s*)?(?P=tout)\."
    rf"(?P<nom>{_NOM}))?"
)
_EMPLOI = re.compile(rf"(?<![\w$])({_NOM})(?:\s*\??\.\s*({_NOM}))?")
_EXPORT_LOCAL = re.compile(r"^export\s+\{([^}]*)\}\s*;?\s*$", re.MULTILINE)
_CONSTANTE = re.compile(
    rf"\b(?P<genre>const|let|var)\s+(?P<nom>{_NOM})(?:\s*:\s*[^=;]+)?\s*=(?![=>])\s*"
)
_GENRE = r"(?:<[^()]*>)?"
_ENVOYER = re.compile(rf"\benvoyer{_GENRE}\(\s*[\"'](?P<methode>[A-Z]+)[\"']\s*,\s*$")
_LIRE = re.compile(rf"\blire{_GENRE}\(\s*$")
_FETCH = re.compile(r"\bfetch\(\s*$")
_METHODE = re.compile(r"\bmethod:\s*[\"']([A-Za-z]+)[\"']")
_ATTRIBUT = re.compile(r"<(?:Liste|ChampLien)\b(?:(?!/>).)*\badresse=\{?\s*$", re.DOTALL)
_CORBEILLE = re.compile(r"<Corbeille\b(?:(?!/>).)*\bapi=\{?\s*$", re.DOTALL)
_MODIFICATION = re.compile(rf"\buseModification{_GENRE}\(\{{[^}}]*\badresse:\s*$")
_RESERVE = re.compile(
    rf"<Reserve\b[^>]*?\bdroit=(?:\{{\s*)?(?:[\"'](?P<nom>[^\"']+)[\"']"
    rf"|(?P<objet>{_NOM})(?:\.(?P<champ>{_NOM}))?\s*\}})"
)
_QUESTION = re.compile(r"[\"'`]\?")
"""Début de la question d'une adresse, dans le code qui la calcule."""

_AVANT = 600
"""Caractères relus avant une adresse pour savoir ce qui l'emploie."""


@dataclass(frozen=True, slots=True)
class Appel:
    """Une demande d'une page à l'API.

    Attributes:
        methode: « GET », « POST »… ou None si le code ne la dit pas à cet endroit.
        adresse: Adresse sans sa question, chaque partie variable écrite « {} ». Collée à un mot en
            fin d'adresse, cette partie peut aussi commencer la question.
        fichier: Fichier qui la fait, dans « src ».
        ligne: Sa ligne.
        calculee: Vrai si le code ajoute à l'adresse une suite qui ne se lit pas.
    """

    methode: str | None
    adresse: str
    fichier: str
    ligne: int
    calculee: bool = False


@dataclass(frozen=True, slots=True)
class Page:
    """Une page du front.

    Attributes:
        adresse: Adresse dans le navigateur, comme « /factures/ ».
        fichier: Son page.tsx, dans « src ».
        droit: Droit sans lequel elle ne se montre pas. Vide si elle n'en demande aucun, None si
            le code en demande un qui ne se lit pas ici.
        modules: Dossiers de « src/modules » qu'elle montre : ceux que son page.tsx importe, ou
            sinon ceux qu'il atteint. Ce que son cadre emploie n'y est pas.
        appels: Ce qu'elle demande à l'API, sans répétition.
    """

    adresse: str
    fichier: str
    droit: str | None
    modules: list[str]
    appels: list[Appel]


@dataclass(frozen=True, slots=True)
class _Bloc:
    """Une déclaration en début de ligne, comme une fonction ou une constante.

    Attributes:
        noms: Noms qui y mènent.
        debut: Sa place dans le fichier.
        fin: Fin de la déclaration, exclue.
    """

    noms: tuple[str, ...]
    debut: int
    fin: int


@dataclass(frozen=True, slots=True)
class _Lue:
    """Une adresse lue dans le code.

    Attributes:
        texte: L'adresse, sans sa question, ou un texte vide si ce n'en est pas une.
        fin: Sa fin dans le fichier.
        calculee: Vrai si le code y ajoute une suite qui ne se lit pas.
    """

    texte: str
    fin: int
    calculee: bool = False


@dataclass(frozen=True, slots=True)
class _Constante:
    """Un nom qui garde une adresse.

    Attributes:
        nom: Le nom, comme « ADRESSE » ou « adresses.FACTURES ».
        debut: Place à partir de laquelle il la garde.
        fin: Fin du bloc où il vaut, exclue.
        lue: L'adresse. Son texte est vide si le nom garde autre chose : il cache alors celui d'un
            bloc plus large.
        ecrite: Place où l'adresse est écrite, ou -1 si elle l'est dans un autre fichier.
    """

    nom: str
    debut: int
    fin: int
    lue: _Lue
    ecrite: int = -1


@dataclass(slots=True)
class _Fichier:
    """Un fichier du front, découpé.

    Attributes:
        chemin: Son chemin.
        texte: Son contenu, commentaires blanchis : les places n'ont pas bougé.
        blocs: Ses déclarations.
        imports: Pour chaque nom venu d'ailleurs, le fichier et le nom qu'il y porte ; « * »
            pour tout.
        donnes: Pour chaque nom qu'il donne en plus de ses déclarations, d'où il vient. Le
            fichier est None s'il s'agit du sien.
        tout_donne: Fichiers dont il redonne tout.
    """

    chemin: Path
    texte: str
    blocs: list[_Bloc] = field(default_factory=list[_Bloc])
    imports: dict[str, tuple[Path, str]] = field(default_factory=dict[str, tuple[Path, str]])
    donnes: dict[str, tuple[Path | None, str]] = field(
        default_factory=dict[str, tuple[Path | None, str]]
    )
    tout_donne: list[Path] = field(default_factory=list[Path])


def lire_les_pages(src: Path) -> list[Page]:
    """Lit les pages d'un front.

    Args:
        src: Son dossier « src ».

    Returns:
        Les pages, par ordre d'adresse. Aucune si le dossier n'existe pas.
    """
    lecture = _Lecture(src)
    pages = [lecture.page(fichier) for fichier in (src / "app").rglob("page.tsx")]
    return sorted(pages, key=lambda page: page.adresse)


class _Lecture:
    """Lecture d'un front. Chaque fichier n'est découpé qu'une fois."""

    def __init__(self, src: Path) -> None:
        """Prépare la lecture.

        Args:
            src: Dossier « src » du front.
        """
        self._src = src
        self._lus: dict[Path, _Fichier] = {}
        self._connues: dict[Path, list[_Constante]] = {}

    def page(self, fichier: Path) -> Page:
        """Lit une page et tout ce qu'elle emploie.

        Args:
            fichier: Son page.tsx.

        Returns:
            La page.
        """
        app = self._src / "app"
        dossiers = [app / parent for parent in fichier.relative_to(app).parents]
        cadres = [
            cadre
            for dossier in dossiers
            for nom in ("layout.tsx", "template.tsx")
            if (cadre := dossier / nom).exists()
        ]
        atteints = self._suivre([fichier, *cadres])
        appels: dict[tuple[str | None, str, bool], Appel] = {}
        for chemin, blocs in atteints.items():
            for appel in self._appels(self._lire(chemin), blocs):
                appels.setdefault((appel.methode, appel.adresse, appel.calculee), appel)
        montre = self._lire(fichier)
        importes = [source for source, _ in montre.imports.values()]
        importes += [source for source, _ in self._tardifs(montre, montre.texte)]
        # Un dossier entre parenthèses range des pages sans changer leur adresse.
        parties = [p for p in fichier.parent.relative_to(app).parts if not p.startswith("(")]
        return Page(
            adresse="/".join(["", *parties, ""]),
            fichier=self._nom(fichier),
            droit=self._droit([fichier, *cadres], atteints),
            modules=self._modules(importes) or self._modules(self._suivre([fichier])),
            appels=sorted(
                appels.values(), key=lambda a: (a.adresse, a.methode or "", a.fichier, a.ligne)
            ),
        )

    def _modules(self, chemins: Iterable[Path]) -> list[str]:
        """Dit à quels modules des fichiers appartiennent.

        Args:
            chemins: Les fichiers.

        Returns:
            Leurs dossiers dans « src/modules », sans répétition.
        """
        noms = [chemin.relative_to(self._src).parts for chemin in chemins]
        return sorted({parties[1] for parties in noms if parties[0] == "modules" and parties[2:]})

    def _nom(self, chemin: Path) -> str:
        """Nomme un fichier.

        Args:
            chemin: Son chemin.

        Returns:
            Son chemin dans « src », avec des « / » sur tout système.
        """
        return chemin.relative_to(self._src).as_posix()

    def _suivre(self, entrees: list[Path]) -> dict[Path, list[_Bloc]]:
        """Suit ce qu'une page emploie, d'une déclaration à l'autre.

        Args:
            entrees: Fichiers dont la déclaration principale est montrée.

        Returns:
            Pour chaque fichier atteint, ses déclarations atteintes.
        """
        vus: set[tuple[Path, str]] = set()
        atteints: dict[Path, list[_Bloc]] = {}
        reste = [(entree, ENTREE) for entree in reversed(entrees)]
        while reste:
            if (demande := reste.pop()) in vus:
                continue
            vus.add(demande)
            chemin, nom = demande
            if not self._se_suit(chemin):
                continue
            fichier = self._lire(chemin)
            # « factures.lister » : seule cette fonction du fichier « factures » est employée.
            nom, _, membre = nom.partition(".")
            if nom in fichier.donnes:
                source, origine = fichier.donnes[nom]
                reste.append((source or chemin, _dans(origine, membre)))
            # Le nom peut venir de n'importe lequel de ces fichiers ; les autres l'ignorent.
            reste.extend((source, _dans(nom, membre)) for source in fichier.tout_donne)
            for bloc in fichier.blocs:
                deja = atteints.setdefault(chemin, [])
                if bloc in deja or (nom != "*" and nom not in bloc.noms):
                    continue
                deja.append(bloc)
                texte = fichier.texte[bloc.debut : bloc.fin]
                # Une fonction en emploie une autre du même fichier, ou d'un autre.
                for mot, suite in dict.fromkeys(_EMPLOI.findall(texte)):
                    source, origine = fichier.imports.get(mot, (chemin, mot))
                    reste.append((source, _dans(origine, suite if mot in fichier.imports else "")))
                reste.extend(self._tardifs(fichier, texte))
        return {chemin: blocs for chemin, blocs in atteints.items() if blocs}

    def _tardifs(self, fichier: _Fichier, texte: str) -> list[tuple[Path, str]]:
        """Lit les « import("…") », qui chargent un fichier au moment du besoin.

        Args:
            fichier: Fichier qui les écrit.
            texte: Partie à lire.

        Returns:
            Chaque fichier chargé, et le nom employé ; « * » s'il ne se lit pas.
        """
        return [
            (source, tardif["nom"] or "*")
            for tardif in _IMPORT_TARDIF.finditer(texte)
            if (source := self._trouver(fichier.chemin, tardif["source"]))
        ]

    def _origine(self, chemin: Path, nom: str) -> tuple[_Fichier, _Bloc] | None:
        """Cherche où un nom est déclaré, à travers les fichiers qui le redonnent.

        Args:
            chemin: Fichier qui l'emploie.
            nom: Le nom.

        Returns:
            Le fichier et la déclaration, ou None si elle ne se trouve pas.
        """
        vus: set[tuple[Path, str]] = set()
        reste = [(chemin, nom)]
        while reste:
            if (demande := reste.pop()) in vus:
                continue
            vus.add(demande)
            ici, cherche = demande
            fichier = self._lire(ici)
            for bloc in fichier.blocs:
                if cherche in bloc.noms:
                    return fichier, bloc
            if cherche in fichier.imports:
                reste.append(fichier.imports[cherche])
            if cherche in fichier.donnes:
                source, origine = fichier.donnes[cherche]
                reste.append((source or ici, origine))
            reste.extend((source, cherche) for source in fichier.tout_donne)
        return None

    def _constantes(self, fichier: _Fichier) -> list[_Constante]:
        """Relève les noms qui gardent une adresse dans un fichier.

        Args:
            fichier: Le fichier.

        Returns:
            Les constantes, d'abord celles des autres fichiers, puis les siennes dans l'ordre.
        """
        if fichier.chemin in self._connues:
            return self._connues[fichier.chemin]
        # Rangé avant d'être rempli : deux fichiers peuvent s'importer l'un l'autre.
        connues = self._connues[fichier.chemin] = []
        texte = fichier.texte
        for nom, (source, origine) in fichier.imports.items():
            if origine == "*":
                membres = set(re.findall(rf"\b{re.escape(nom)}\.({_NOM})", texte))
                gardees = {f"{nom}.{m}": self._constante_de(source, m) for m in membres}
            else:
                gardees = {nom: self._constante_de(source, origine)}
            connues.extend(
                _Constante(ici, 0, len(texte), gardee.lue)
                for ici, gardee in gardees.items()
                if gardee and gardee.lue.texte
            )
        for trouvee in _CONSTANTE.finditer(texte):
            place = trouvee.end()
            lue = _Lue("", place)
            # Un « let » peut changer : l'adresse se lit alors là où elle est écrite.
            if trouvee["genre"] == "const" and texte[place : place + 1] in ("'", '"', "`"):
                lue = _adresse(texte, place, connues)
            if not f"{lue.texte}/".startswith("/api/"):
                lue = _Lue("", place)
            ligne = texte[texte.rfind("\n", 0, trouvee.start()) + 1 : trouvee.start()]
            en_tete = ligne in ("", "export ")
            debut, fin = (0, len(texte)) if en_tete else (place, _fin_du_bloc(texte, place))
            connues.append(_Constante(trouvee["nom"], debut, fin, lue, place))
        return connues

    def _constante_de(self, chemin: Path, nom: str) -> _Constante | None:
        """Cherche l'adresse que garde un nom venu d'un autre fichier.

        Args:
            chemin: Le fichier.
            nom: Le nom qu'il y porte.

        Returns:
            La constante, ou None si le nom désigne autre chose.
        """
        trouvee = self._origine(chemin, nom)
        if trouvee is None:
            return None
        fichier, bloc = trouvee
        siennes = [c for c in self._constantes(fichier) if c.debut == 0 and c.nom in bloc.noms]
        return siennes[-1] if siennes else None

    def _se_suit(self, chemin: Path) -> bool:
        """Dit si un fichier apprend quelque chose sur la page.

        Args:
            chemin: Son chemin.

        Returns:
            Faux pour ce qui entoure toute page et pour ce qui reçoit son adresse d'elle.
        """
        nom = self._nom(chemin)
        return nom not in SUR_TOUTE_PAGE + REMPLIS_AILLEURS and not nom.startswith(ECARTES)

    def _lire(self, chemin: Path) -> _Fichier:
        """Lit et découpe un fichier.

        Args:
            chemin: Son chemin.

        Returns:
            Le fichier découpé.
        """
        if chemin in self._lus:
            return self._lus[chemin]
        # Le Bloc-notes met une marque en tête. Un octet mal codé ne doit pas cacher le reste.
        lu = chemin.read_text(encoding="utf-8-sig", errors="replace")
        texte = _A_PART.sub(_blanchir, lu)
        fichier = self._lus[chemin] = _Fichier(chemin, texte)
        for lien in _IMPORT.finditer(texte):
            source = self._trouver(chemin, lien["source"])
            if source is not None and not lien["type"]:
                _brancher(fichier, source, lien["sens"], lien["quoi"])
        for locaux in _EXPORT_LOCAL.finditer(texte):
            for ici, dehors in _noms(locaux[1]):
                fichier.donnes[dehors] = (None, ici)
        debuts = [d for d in _DEBUT.finditer(texte) if d["nom"] or d["noms"] or d["defaut"]]
        for i, debut in enumerate(debuts):
            fin = debuts[i + 1].start() if i + 1 < len(debuts) else len(texte)
            noms = [debut["nom"], ENTREE if debut["defaut"] else None]
            # « const { liste: useListe, un = 1 } = … » donne « useListe » et « un ».
            for element in (debut["noms"] or "").split(","):
                noms.append(element.partition("=")[0].rpartition(":")[2].strip(" .\n"))
            fichier.blocs.append(_Bloc(tuple(n for n in noms if n), debut.start(), fin))
        return fichier

    def _trouver(self, depuis: Path, source: str) -> Path | None:
        """Trouve le fichier que désigne un import.

        Args:
            depuis: Fichier qui importe.
            source: Ce qu'il écrit, comme « @/lib/api » ou « ./formulaire ».

        Returns:
            Le fichier, ou None s'il vient d'une bibliothèque ou n'est pas du code.
        """
        if source.startswith("@/"):
            vise = self._src / source[2:]
        elif source.startswith("."):
            vise = depuis.parent / source
        else:
            return None
        # Sans « .. » : deux chemins vers un fichier doivent s'écrire pareil.
        vise = Path(_sans_detour(vise.as_posix()))
        for possible in (
            vise,
            vise.with_name(f"{vise.name}.tsx"),
            vise.with_name(f"{vise.name}.ts"),
            vise / "index.tsx",
            vise / "index.ts",
        ):
            if (
                possible.suffix in (".ts", ".tsx")
                and possible.is_file()
                and possible.is_relative_to(self._src)
            ):
                return possible
        return None

    def _droit(self, montrees: list[Path], atteints: dict[Path, list[_Bloc]]) -> str | None:
        """Cherche le droit que demande une page.

        Args:
            montrees: Son page.tsx, puis ses cadres, du plus proche au plus lointain.
            atteints: Tout ce qu'elle emploie.

        Returns:
            Le droit donné au premier « Reserve ». Vide s'il n'y en a pas, None s'il ne se lit pas.
        """
        for chemin in montrees:
            fichier = self._lire(chemin)
            if reserve := _RESERVE.search(fichier.texte):
                return reserve["nom"] or self._droit_garde(
                    chemin, reserve["objet"], reserve["champ"]
                )
            if "<Reserve" in fichier.texte:
                return None
        # Plus loin, il peut ne réserver qu'une partie de la page : la lecture ne tranche pas.
        partout = (
            self._lire(c).texte[b.debut : b.fin] for c, blocs in atteints.items() for b in blocs
        )
        return None if any("<Reserve" in texte for texte in partout) else ""

    def _droit_garde(self, chemin: Path, nom: str, champ: str | None) -> str | None:
        """Lit un droit écrit ailleurs, comme « MENU.droit » ou « LIRE ».

        Args:
            chemin: Fichier qui l'emploie.
            nom: Nom de l'objet ou de la constante.
            champ: Champ de l'objet, ou None.

        Returns:
            Le droit, ou None s'il ne se lit pas.
        """
        trouvee = self._origine(chemin, nom)
        if trouvee is None:
            return None
        fichier, bloc = trouvee
        avant = rf"\b{re.escape(champ)}:" if champ else "="
        droit = re.search(rf"{avant}\s*[\"']([^\"']+)[\"']", fichier.texte[bloc.debut : bloc.fin])
        return droit[1] if droit else None

    def _appels(self, fichier: _Fichier, blocs: list[_Bloc]) -> Iterator[Appel]:
        """Relève les demandes faites par des déclarations.

        Args:
            fichier: Leur fichier.
            blocs: Les déclarations.

        Yields:
            Chaque demande.
        """
        texte, connues = fichier.texte, self._constantes(fichier)
        # Une adresse gardée se relève là où son nom est employé.
        gardees = {constante.ecrite for constante in connues if constante.lue.texte}
        for debut, lue in _adresses(texte, connues):
            if debut in gardees or not any(b.debut <= debut < b.fin for b in blocs):
                continue
            ligne = texte.count("\n", 0, debut) + 1
            for methode, suite in _emplois(texte, debut, lue.fin):
                yield Appel(
                    methode, lue.texte + suite, self._nom(fichier.chemin), ligne, lue.calculee
                )


def _dans(nom: str, membre: str) -> str:
    """Précise un nom par ce qui en est employé.

    Args:
        nom: Le nom, ou « * » pour tout un fichier.
        membre: Ce que le code en prend, ou un texte vide.

    Returns:
        Le nom à chercher, comme « lister » dans tout un fichier, ou « factures.lister ».
    """
    if not membre:
        return nom
    return membre if nom == "*" else f"{nom}.{membre}"


def _blanchir(trouve: re.Match[str]) -> str:
    """Efface un commentaire, en gardant chaque retour à la ligne à sa place.

    Args:
        trouve: Un texte entre guillemets, laissé tel quel, ou un commentaire.

    Returns:
        Ce qui le remplace, de même longueur.
    """
    return trouve["texte"] or re.sub(r"[^\n]", " ", trouve[0])


def _sans_detour(chemin: str) -> str:
    """Retire les « . » et les « .. » d'un chemin.

    Args:
        chemin: Le chemin, avec des « / ».

    Returns:
        Le même, écrit au plus court. Un lien du disque n'est pas suivi.
    """
    parties: list[str] = []
    for partie in chemin.split("/"):
        if partie == ".." and parties:
            parties.pop()
        elif partie != ".":
            parties.append(partie)
    return "/".join(parties)


def _noms(liste: str) -> Iterator[tuple[str, str]]:
    """Lit les noms d'un « { A, type B, C as D } ».

    Args:
        liste: Ce qu'il y a entre les accolades.

    Yields:
        Le nom d'origine et le nouveau. Un type n'est pas rendu.
    """
    for element in liste.split(","):
        mots = element.split()
        if mots and mots[0] != "type":
            yield mots[0], mots[-1]


def _brancher(fichier: _Fichier, source: Path, sens: str, quoi: str) -> None:
    """Range ce qu'un fichier prend à un autre.

    Args:
        fichier: Celui qui prend.
        source: L'autre.
        sens: « import », ou « export » s'il le redonne aussitôt.
        quoi: Ce qui est écrit entre ce mot et « from ».
    """
    avant, _, reste = quoi.partition("{")
    liste = reste.partition("}")[0]
    if sens == "export":
        # « export * from » redonne chaque nom ; « export * as factures from » les groupe sous un.
        if groupe := re.search(rf"\*\s*as\s+({_NOM})", avant):
            fichier.donnes[groupe[1]] = (source, "*")
        elif "*" in avant:
            fichier.tout_donne.append(source)
        fichier.donnes |= {dehors: (source, ici) for ici, dehors in _noms(liste)}
        return
    fichier.imports |= {ici: (source, la_bas) for la_bas, ici in _noms(liste)}
    for morceau in avant.split(","):
        mots = morceau.split()
        if mots:
            fichier.imports[mots[-1]] = (source, "*" if mots[0] == "*" else ENTREE)


def _adresses(texte: str, connues: list[_Constante]) -> Iterator[tuple[int, _Lue]]:
    """Trouve les adresses de l'API écrites dans un texte.

    Args:
        texte: Code sans commentaire.
        connues: Constantes qui en gardent une.

    Yields:
        Pour chaque adresse, son début et ce qui s'en lit.
    """
    noms = "|".join(sorted({re.escape(c.nom) for c in connues if c.lue.texte})) or r"(?!)"
    # Un nom suivi de « = » ou de « : » en reçoit une autre, sauf dans « a ? b : c » ; après un
    # point, c'en est un autre.
    motif = re.compile(
        rf"[\"'`]/api/|`\$\{{(?:{noms})\}}|(?<=\? )(?:{noms})(?=\s*:)"
        rf"|(?<![\w$.\"'`])(?:{noms})(?![\w$]|\s*[=:(.])"
    )
    place = 0
    while trouve := motif.search(texte, place):
        debut = trouve.start()
        lue = _adresse(texte, debut, connues)
        place = max(lue.fin, trouve.end())
        if lue.texte.startswith("/api/"):
            yield debut, lue


def _adresse(texte: str, debut: int, connues: list[_Constante]) -> _Lue:
    """Lit une adresse et la ramène à une forme qui se compare.

    Args:
        texte: Code sans commentaire.
        debut: Place de son guillemet, ou du nom de la constante qui la garde.
        connues: Constantes déjà lues.

    Returns:
        L'adresse, sans sa question.
    """
    if texte[debut] not in "\"'`":
        nom = re.compile(rf"{_NOM}(?:\.{_NOM})?").match(texte, debut)
        fin = nom.end() if nom else debut + 1
        gardee = _gardee(connues, texte[debut:fin], debut)
        return _Lue(gardee.texte, fin, gardee.calculee or _continue(texte, fin))
    guillemet, place, lu, calculee = texte[debut], debut + 1, "", False
    while place < len(texte) and texte[place] != guillemet:
        if guillemet == "`" and texte.startswith("${", place):
            fin = _fin_du_trou(texte, place + 2)
            trou = texte[place + 2 : fin - 1].strip()
            if not lu and (gardee := _gardee(connues, trou, debut)).texte:
                lu, calculee = gardee.texte, gardee.calculee
            else:
                # Comme dans « /api/a${suite && `?${suite}`} ».
                lu += "?" if _QUESTION.search(trou) and not lu.endswith("/") else "{}"
            place = fin
        else:
            lu += texte[place]
            place += 1
    adresse, question, _ = lu.partition("?")
    calculee = calculee or (not question and _continue(texte, place + 1))
    return _Lue(adresse.rstrip("/"), place + 1, calculee)


def _continue(texte: str, fin: int) -> bool:
    """Dit si le code ajoute quelque chose après une adresse.

    Args:
        texte: Le code.
        fin: Fin de l'adresse.

    Returns:
        Vrai si un « + » la suit.
    """
    return texte[fin : fin + 80].lstrip().startswith("+")


def _gardee(connues: list[_Constante], nom: str, place: int) -> _Lue:
    """Cherche l'adresse que garde un nom là où il est employé.

    Args:
        connues: Les constantes du fichier.
        nom: Le nom employé.
        place: Place de son emploi.

    Returns:
        Celle du bloc le plus proche. Son texte est vide s'il n'y en a pas.
    """
    valables = [c for c in connues if c.nom == nom and c.debut <= place < c.fin]
    return max(valables, key=lambda c: c.debut).lue if valables else _Lue("", place)


def _fin_du_bloc(texte: str, place: int) -> int:
    """Trouve la fin des accolades qui entourent une place.

    Args:
        texte: Le code.
        place: La place.

    Returns:
        La place de l'accolade fermante, ou la fin du texte.
    """
    ouvertes = 1
    for accolade in re.compile(r"[{}]").finditer(texte, place):
        ouvertes += 1 if accolade[0] == "{" else -1
        if not ouvertes:
            return accolade.start()
    return len(texte)


def _fin_du_trou(texte: str, place: int) -> int:
    """Trouve la fin d'un « ${…} », qui peut contenir d'autres textes et d'autres accolades.

    Args:
        texte: Le code.
        place: Juste après « ${ ».

    Returns:
        La place qui suit l'accolade fermante.
    """
    ouvertes = 1
    while place < len(texte) and ouvertes:
        if texte[place] == "`":
            place += 1
            while place < len(texte) and texte[place] != "`":
                place = (
                    _fin_du_trou(texte, place + 2)
                    if texte[place : place + 2] == "${"
                    else place + 1
                )
        elif texte[place] in "{}":
            ouvertes += 1 if texte[place] == "{" else -1
        place += 1
    return place


def _emplois(texte: str, debut: int, fin: int) -> list[tuple[str | None, str]]:
    """Dit ce que le code fait d'une adresse, d'après ce qui l'entoure.

    Args:
        texte: Le code.
        debut: Début de l'adresse.
        fin: Sa fin.

    Returns:
        Pour chaque demande, la méthode, ou None si elle ne se lit pas, et ce qui suit l'adresse.
    """
    avant = texte[max(0, debut - _AVANT) : debut]
    if envoi := _ENVOYER.search(avant):
        return [(envoi["methode"], "")]
    if _LIRE.search(avant) or _ATTRIBUT.search(avant):
        return [("GET", "")]
    if _FETCH.search(avant):
        return [(_methode_de_fetch(texte, fin), "")]
    if _CORBEILLE.search(avant):
        return [("GET", "/corbeille"), ("POST", "/corbeille/{}")]
    if _MODIFICATION.search(avant):
        return [("GET", "/{}"), ("PUT", "/{}")]
    return [(None, "")]


def _methode_de_fetch(texte: str, fin: int) -> str | None:
    """Lit la méthode d'un « fetch(adresse, { … }) ».

    Args:
        texte: Le code.
        fin: Fin de l'adresse.

    Returns:
        La méthode, « GET » si les options n'en disent rien, ou None si elles sont écrites ailleurs.
    """
    if re.compile(r"\s*,?\s*\)").match(texte, fin):
        return "GET"
    options = re.compile(r"\s*,\s*\{").match(texte, fin)
    if options is None:
        return None
    # Seul le premier niveau compte : « headers: { method: … } » ne dit rien de la demande.
    niveau, vus = 1, ""
    for morceau in re.compile(rf"{_TEXTE}|[{{}}()\[\]]|[^{{}}()\[\]\"'`]+").finditer(
        texte, options.end()
    ):
        if morceau[0] in ("}", ")", "]"):
            niveau -= 1
        if not niveau:
            break
        if niveau == 1:
            vus += morceau[0]
        if morceau[0] in ("{", "(", "["):
            niveau += 1
    if methode := _METHODE.search(vus):
        return methode[1].upper()
    return None if re.search(r"\bmethod\b|\.\.\.", vus) else "GET"
