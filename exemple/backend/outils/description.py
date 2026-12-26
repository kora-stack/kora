"""Description de l'application pour « outils.carte » : modules, routes, tables et pages.

Trois choses se lisent dans les fichiers, parce que le code qui tourne ne les dit pas : les liens
qu'un contrat annonce, ce qu'un module importe d'un autre, et ce que les pages demandent.
"""

import ast
import asyncio
import functools
import hashlib
import importlib
import inspect
import json
import pkgutil
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, TypedDict, cast

import sqlalchemy as sa
import yaml
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy import Connection
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import CompileError, SQLAlchemyError

from app import modules as dossier_des_modules
from app.base import migrer
from app.base.isolation import etat_des_tables
from app.base.modeles import Modele
from app.comptes.acces import Acces
from app.droits.catalogue import Droit, catalogue_de
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, ROLES
from app.droits.politique import CONNECTE, PUBLIQUE
from app.module import Module
from app.modules.registre import MODULES
from app.principal import creer_api
from app.reglages import Reglages
from outils.pages import Appel, lire_les_pages

VERSION = 1
"""Forme de la carte. « kora » refuse celle qu'il ne connaît pas."""

SOCLE = ""
"""Identifiant de ce que Kora fournit. Aucun module ne peut le porter."""

ATTENTE = 5
"""Secondes laissées à la base pour répondre."""

# Les noms sont donnés sans guillemets, comme dans « etat_des_tables ».
_LIENS = sa.text("""
    select sd.nspname || '.' || d.relname as de, sv.nspname || '.' || v.relname as vers,
           array(select attname::text from unnest(conkey) as cle
                 join pg_attribute on attrelid = conrelid and attnum = cle) as champs
    from pg_constraint join pg_class d on d.oid = conrelid join pg_class v on v.oid = confrelid
    join pg_namespace sd on sd.oid = d.relnamespace join pg_namespace sv on sv.oid = v.relnamespace
    where contype = 'f' and sd.nspname = 'public'
""")


class RoleDecrit(TypedDict):
    """Un rôle fourni : sa clé, et son nom."""

    cle: str
    nom: str


class DroitDecrit(TypedDict):
    """Un droit. « roles » donne les rôles fournis qui l'ont ; « champ », la colonne réservée."""

    nom: str
    phrase: str
    roles: list[str]
    sensible: bool
    portee: bool
    champ: str


class Ecoute(TypedDict):
    """Ce qu'un module écoute chez un autre, et la fonction appelée."""

    module: str
    gestes: list[str]
    fonction: str
    fichier: str
    ligne: int


class Interdit(TypedDict):
    """Un import qui entre dans un module sans passer par son public.py."""

    module: str
    importe: str
    fichier: str
    ligne: int


class ModuleDecrit(TypedDict):
    """Un module. L'identifiant du socle est vide.

    « demande_par » et « ecoute_par » nomment ceux qui dépendent de lui.
    """

    titre: str
    identifiant: str
    dossier: str
    droits: list[DroitDecrit]
    demande_a: list[str]
    demande_par: list[str]
    ecoute: list[Ecoute]
    ecoute_par: list[str]
    interdits: list[Interdit]


class RouteDecrite(TypedDict):
    """Une route. « acces » vaut « publique », « connecte » ou « droit ».

    « methode » vaut « WS » pour un WebSocket.
    """

    methode: str
    adresse: str
    module: str
    acces: str
    droit: str
    preuve: bool
    fichier: str
    ligne: int


class ChampDecrit(TypedDict):
    """Une colonne. « droit » est celui qui la réserve, ou vide."""

    nom: str
    type: str
    facultatif: bool
    droit: str


class LienDecrit(TypedDict):
    """Une colonne qui désigne une ligne d'une autre table."""

    champ: str
    table: str


class TableDecrite(TypedDict):
    """Une table.

    « separation » vaut « oui », « non », « absente » si la base n'a pas encore la table, ou
    « inconnue » si la base ne répond pas. « module » est None si aucune classe ne la décrit :
    elle est alors faite à la main, dans la base ou par « sa.Table ».
    """

    nom: str
    module: str | None
    fichier: str
    ligne: int
    champs: list[ChampDecrit]
    liens: list[LienDecrit]
    separation: str
    defaut: str


class AppelDecrit(TypedDict):
    """Une demande d'une page.

    « etat » vaut « trouvee », « absente » si l'API n'a pas cette route, ou « inconnue » si cela
    dépend de ce que le code calcule.
    """

    methode: str | None
    adresse: str
    fichier: str
    ligne: int
    routes: list[str]
    etat: str


class PageDecrite(TypedDict):
    """Une page. « module » est None si l'équipe l'a écrite hors d'un module.

    « droit » est vide si elle n'en demande aucun, et None si elle en demande un que la carte ne
    sait pas lire.
    """

    adresse: str
    fichier: str
    module: str | None
    droit: str | None
    appels: list[AppelDecrit]


class Carte(TypedDict):
    """L'application entière. Les fichiers sont donnés depuis la racine du projet."""

    version: int
    roles: list[RoleDecrit]
    modules: list[ModuleDecrit]
    routes: list[RouteDecrite]
    tables: list[TableDecrite]
    pages: list[PageDecrite]
    base_lue: bool


type EtatDeLaBase = tuple[dict[str, str], list[tuple[str, str, list[str]]]]
"""Ce que la base dit : le défaut de chaque table, et ses liens (de, vers, colonnes)."""


def decrire(racine: Path, base: str | None) -> Carte:
    """Décrit l'application.

    Args:
        racine: Dossier du projet.
        base: Adresse de sa base, avec n'importe quel compte, ou None.

    Returns:
        La carte. Elle ne contient ni donnée d'un client ni réglage.
    """
    # Jamais servie : le secret et l'adresse n'ont pas à être vrais.
    api = creer_api(Reglages(hote="127.0.0.1", port=1, secret=""))
    lecture = _Lecture(racine)
    routes = lecture.routes(api)
    etat = asyncio.run(_lire_la_base(base)) if base else None
    return Carte(
        version=VERSION,
        roles=[RoleDecrit(cle=cle, nom=nom) for cle, nom in ROLES.items()],
        modules=lecture.modules(api),
        routes=routes,
        tables=lecture.tables(api, routes, etat),
        pages=lecture.pages(routes),
        base_lue=etat is not None,
    )


async def _lire_la_base(adresse: str) -> EtatDeLaBase | None:
    """Lit dans la base ce que le code ne dit pas.

    Args:
        adresse: Son adresse.

    Returns:
        L'état des tables et leurs liens, ou None si la base ne répond pas.
    """

    def lire(connexion: Connection) -> EtatDeLaBase:
        """Pose les deux questions.

        Args:
            connexion: Connexion ouverte.

        Returns:
            Les deux réponses, les tables nommées sans leur schéma habituel.
        """
        tables = {_court(nom): manque for nom, manque in etat_des_tables(connexion).items()}
        liens = [
            (_court(de), _court(vers), champs) for de, vers, champs in connexion.execute(_LIENS)
        ]
        return tables, liens

    moteur = migrer.ouvrir(adresse)
    try:
        async with asyncio.timeout(ATTENTE), moteur.connect() as connexion:
            return await connexion.run_sync(lire)
    except OSError, TimeoutError, SQLAlchemyError, migrer.asyncpg.PostgresError:
        return None
    finally:
        await moteur.dispose()


def _court(nom: str) -> str:
    """Retire d'un nom de table le schéma que toutes ont.

    Args:
        nom: Par exemple « public.factures ».

    Returns:
        Par exemple « factures ».
    """
    return nom.removeprefix("public.")


class _Lecture:
    """Lecture d'un projet."""

    def __init__(self, racine: Path) -> None:
        """Cherche les modules branchés.

        Args:
            racine: Dossier du projet.
        """
        # Le chemin d'un fichier de code peut passer par un lien : les deux se comparent sans.
        self._racine = racine.resolve()
        self._backend = self._racine / "backend"
        # Un module se reconnaît à son dossier : son titre peut changer, ou se répéter.
        self._branches: dict[str, Module] = {}
        for trouve in pkgutil.iter_modules(dossier_des_modules.__path__):
            if trouve.ispkg:
                charge = importlib.import_module(f"{dossier_des_modules.__name__}.{trouve.name}")
                for module in MODULES:
                    if module is getattr(charge, "MODULE", None):
                        self._branches[trouve.name] = module

    def _endroit(self, objet: Callable[..., Any]) -> tuple[str, int]:
        """Dit où une fonction ou une classe est écrite.

        Args:
            objet: La fonction ou la classe.

        Returns:
            Son fichier depuis la racine du projet, et sa ligne. Vide et 0 s'il est ailleurs, ou
            si Python ne sait pas le dire.
        """
        objet = _deplier(objet)
        try:
            fichier = Path(inspect.getsourcefile(objet) or "").resolve()
            ligne = inspect.getsourcelines(objet)[1]
        except TypeError, OSError:
            return "", 0
        return (self._nom(fichier), ligne) if fichier.is_relative_to(self._racine) else ("", 0)

    def _nom(self, fichier: Path) -> str:
        """Nomme un fichier.

        Args:
            fichier: Son chemin.

        Returns:
            Son chemin depuis la racine du projet, avec des « / » sur tout système.
        """
        return fichier.relative_to(self._racine).as_posix()

    def _module_de(self, fichier: str) -> str:
        """Dit à quel module un fichier appartient.

        Args:
            fichier: Son chemin depuis la racine du projet.

        Returns:
            L'identifiant du module, ou celui du socle.
        """
        parties = Path(fichier).parts
        if parties[:3] == ("backend", "app", "modules") and len(parties) > 4:
            return parties[3]
        return SOCLE

    def modules(self, api: FastAPI) -> list[ModuleDecrit]:
        """Décrit le socle, puis chaque module.

        Args:
            api: L'API complète.

        Returns:
            Les modules, le socle en premier.
        """
        demandes, interdits = self._imports()
        siens = {droit.nom for module in self._branches.values() for droit in module.droits}
        du_socle = [droit for nom, droit in catalogue_de(api).items() if nom not in siens]
        decrits: list[ModuleDecrit] = []
        for identifiant, titre, droits, abonnements in [
            (SOCLE, "Kora", du_socle, ()),
            *((nom, m.titre, m.droits, m.abonnements) for nom, m in self._branches.items()),
        ]:
            ecoutes: list[Ecoute] = []
            for abonnement in abonnements:
                fichier, ligne = self._endroit(abonnement.abonne)
                ecoutes.append(
                    Ecoute(
                        module=self._qui_annonce(abonnement.annonces),
                        gestes=sorted(abonnement.gestes),
                        fonction=getattr(_deplier(abonnement.abonne), "__name__", "une fonction"),
                        fichier=fichier,
                        ligne=ligne,
                    )
                )
            decrits.append(
                ModuleDecrit(
                    titre=titre,
                    identifiant=identifiant,
                    dossier=f"backend/app/modules/{identifiant}" if identifiant else "backend/app",
                    droits=[_decrire_le_droit(droit) for droit in droits],
                    demande_a=sorted(demandes.get(identifiant, ())),
                    demande_par=sorted(
                        qui for qui, vises in demandes.items() if identifiant in vises
                    ),
                    ecoute=ecoutes,
                    ecoute_par=[],
                    interdits=interdits.get(identifiant, []),
                )
            )
        for decrit in decrits:
            decrit["ecoute_par"] = [
                autre["identifiant"]
                for autre in decrits
                if any(e["module"] == decrit["identifiant"] for e in autre["ecoute"])
            ]
        return decrits

    def _qui_annonce(self, annonces: object) -> str:
        """Cherche le module dont viennent des annonces.

        Args:
            annonces: Celles qu'un autre module écoute.

        Returns:
            Son identifiant, ou celui du socle si aucun module ne les montre.
        """
        for nom in self._branches:
            try:
                public = importlib.import_module(f"{dossier_des_modules.__name__}.{nom}.public")
            except ModuleNotFoundError:
                continue
            if annonces in vars(public).values():
                return nom
        return SOCLE

    def _imports(self) -> tuple[dict[str, set[str]], dict[str, list[Interdit]]]:
        """Lit ce que chaque module importe des autres.

        Returns:
            Par module, ceux à qui il demande quelque chose par leur public.py, puis ses imports
            interdits.
        """
        demandes: dict[str, set[str]] = {}
        interdits: dict[str, list[Interdit]] = {}
        app = self._backend / "app"
        for fichier in sorted(app.rglob("*.py")):
            nom = self._nom(fichier)
            ici = self._module_de(nom)
            if fichier == app / "modules" / "registre.py":
                continue
            paquet = fichier.relative_to(self._backend).with_suffix("").parts[:-1]
            for importe, ligne in _noms_importes(fichier, paquet):
                vise, *suite = importe.removeprefix("app.modules.").split(".")
                if vise == ici or vise not in self._branches:
                    continue
                if ici != SOCLE and suite[:1] == ["public"]:
                    demandes.setdefault(ici, set()).add(vise)
                else:
                    interdits.setdefault(ici, []).append(
                        Interdit(module=vise, importe=importe, fichier=nom, ligne=ligne)
                    )
        return demandes, interdits

    def routes(self, api: FastAPI) -> list[RouteDecrite]:
        """Décrit chaque route.

        Args:
            api: L'API complète.

        Returns:
            Les routes, dans l'ordre où l'API les essaie. Une route sans accès y est « interdite » :
            l'application ne démarrerait pas.
        """
        decrites: list[RouteDecrite] = []
        genres = {PUBLIQUE: "publique", CONNECTE: "connecte"}
        # Une fonction commune peut faire des routes pour plusieurs modules : c'est le routeur qui
        # dit alors à qui elles sont.
        faites = {
            (route.path, id(route.endpoint)): nom
            for nom, module in self._branches.items()
            for route in iter_route_contexts(module.routeur.routes)
        }
        for route in iter_route_contexts(api.routes):
            dependances = cast("list[Any]", getattr(route, "dependencies", []))
            demandes = [d.dependency for d in dependances if isinstance(d.dependency, Acces)]
            nom = demandes[0].nom if demandes else ""
            fichier, ligne = self._endroit(route.endpoint) if route.endpoint else ("", 0)
            acces = genres.get(nom, "droit") if demandes else "interdite"
            decrites.extend(
                RouteDecrite(
                    methode=methode,
                    adresse=route.path or "",
                    module=self._module_de(fichier)
                    or faites.get((route.path, id(route.endpoint)), SOCLE),
                    acces=acces,
                    droit=nom if acces == "droit" else "",
                    preuve=bool(demandes and getattr(demandes[0], "preuve", False)),
                    fichier=fichier,
                    ligne=ligne,
                )
                # Un WebSocket n'a pas de méthode : la page ouvre un échange, et le garde.
                for methode in sorted(route.methods or ("WS",))
            )
        return decrites

    def tables(
        self, api: FastAPI, routes: Sequence[RouteDecrite], base: EtatDeLaBase | None
    ) -> list[TableDecrite]:
        """Décrit chaque table, y compris celles que seule la base connaît.

        Args:
            api: L'API complète, qui sait quels droits réservent un champ.
            routes: Ses routes, pour suivre les liens d'un contrat.
            base: Ce que la base dit, ou None.

        Returns:
            Les tables, par ordre de nom.
        """
        reserves = {droit.champ: droit.nom for droit in catalogue_de(api).values() if droit.champ}
        classes = {m.local_table: m.class_ for m in Modele.registry.mappers}
        etats, liens_de_la_base = base or ({}, [])
        decrites: dict[str, TableDecrite] = {}
        for table in Modele.metadata.tables.values():
            fichier, ligne = self._endroit(classes[table]) if table in classes else ("", 0)
            decrites[table.name] = TableDecrite(
                nom=table.name,
                module=self._module_de(fichier) if table in classes else None,
                fichier=fichier,
                ligne=ligne,
                champs=[
                    ChampDecrit(
                        nom=colonne.name,
                        type=_type_de(colonne),
                        facultatif=bool(colonne.nullable),
                        droit=reserves.get(f"{table.name}.{colonne.name}", ""),
                    )
                    for colonne in table.columns
                ],
                liens=[
                    lien
                    for contrainte in table.foreign_key_constraints
                    # Lu dans le texte : la table désignée peut n'avoir aucune classe.
                    for lien in _liens(
                        contrainte.column_keys,
                        _court(contrainte.elements[0].target_fullname.rpartition(".")[0]),
                    )
                ],
                separation="inconnue" if base is None else "absente",
                defaut="",
            )
        for nom, manque in etats.items():
            if nom not in decrites:
                decrites[nom] = TableDecrite(
                    nom=nom,
                    module=None,
                    fichier="",
                    ligne=0,
                    champs=[],
                    liens=[],
                    separation="",
                    defaut="",
                )
            decrites[nom]["separation"], decrites[nom]["defaut"] = (
                "non" if manque else "oui",
                manque,
            )
        for de, vers, champs in liens_de_la_base:
            if de in decrites:
                _ajouter(decrites[de]["liens"], _liens(champs, vers))
        self._suivre_les_contrats(decrites, routes)
        return sorted(decrites.values(), key=lambda table: table["nom"])

    def _suivre_les_contrats(
        self, tables: dict[str, TableDecrite], routes: Sequence[RouteDecrite]
    ) -> None:
        """Ajoute aux tables les liens que les contrats annoncent par « x-lien ».

        Args:
            tables: Les tables, complétées sur place.
            routes: Les routes, dont « x-lien » donne l'adresse.
        """
        listes = {r["adresse"]: r["module"] for r in routes if r["methode"] == "GET"}
        for contrat in sorted((self._racine / "contrats").glob("*.yaml")):
            siennes = [table for table in tables.values() if table["module"] == contrat.stem]
            for champ, adresse in _champs_lies(yaml.safe_load(contrat.read_text("utf-8"))):
                cibles = [t["nom"] for t in tables.values() if t["module"] == listes.get(adresse)]
                if adresse not in listes or not cibles:
                    continue
                # Un module à plusieurs tables montre d'ordinaire celle qui porte son nom. Sinon,
                # rien ne dit laquelle : la carte ne devine pas.
                if listes[adresse] in cibles:
                    cibles = [listes[adresse]]
                elif len(cibles) > 1:
                    continue
                for table in siennes:
                    if champ in {colonne["nom"] for colonne in table["champs"]}:
                        _ajouter(table["liens"], _liens([champ], cibles[0]))

    def pages(self, routes: Sequence[RouteDecrite]) -> list[PageDecrite]:
        """Décrit chaque page, et cherche la route de chacune de ses demandes.

        Args:
            routes: Les routes de l'API.

        Returns:
            Les pages, par ordre d'adresse.
        """
        src = self._racine / "frontend" / "src"
        debut = src.relative_to(self._racine).as_posix()
        de_kora = self._fichiers_de_kora()
        decrites: list[PageDecrite] = []
        for page in lire_les_pages(src):
            fichier = f"{debut}/{page.fichier}"
            # La page « Journal » emploie tous les modules, et n'est à aucun.
            module = page.modules[0] if len(page.modules) == 1 else None
            decrites.append(
                PageDecrite(
                    adresse=page.adresse,
                    fichier=fichier,
                    module=SOCLE if fichier in de_kora else module,
                    droit=page.droit,
                    appels=[_decrire_l_appel(appel, debut, routes) for appel in page.appels],
                )
            )
        return decrites

    def _fichiers_de_kora(self) -> set[str]:
        """Lit la liste des fichiers que Kora a écrits.

        Returns:
            Leurs chemins depuis la racine du projet, sans ceux que l'équipe a le droit de changer
            et a changés. Aucun si le projet n'a pas cette liste.
        """
        liste = self._racine / "kora-socle.json"
        if not liste.exists():
            return set()
        lue = cast("dict[str, Any]", json.loads(liste.read_text(encoding="utf-8")))
        intacts = {
            nom
            for nom, empreinte in lue.get("partages", {}).items()
            if nom.endswith("page.tsx") and self._empreinte(nom) == empreinte
        }
        return {*lue.get("fichiers", {}), *intacts}

    def _empreinte(self, nom: str) -> str:
        """Calcule l'empreinte d'un fichier comme « kora » (internal/socle).

        Args:
            nom: Son chemin depuis la racine du projet.

        Returns:
            L'empreinte, ou un texte vide s'il n'existe plus.
        """
        fichier = self._racine / nom
        if not fichier.is_file():
            return ""
        # Git peut changer les fins de ligne sans que personne n'ait touché au fichier.
        return hashlib.sha256(fichier.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _deplier(objet: Callable[..., Any]) -> Callable[..., Any]:
    """Retrouve la fonction qu'une personne a écrite.

    Args:
        objet: Une fonction, peut-être décorée, à qui « functools.partial » a pu donner des
            arguments, ou un objet qui s'appelle comme une fonction.

    Returns:
        La fonction, ou la classe de l'objet.
    """
    objet = inspect.unwrap(objet)
    while isinstance(objet, functools.partial):
        objet = inspect.unwrap(cast("functools.partial[Any]", objet).func)
    return objet if inspect.isroutine(objet) or inspect.isclass(objet) else type(objet)


def _type_de(colonne: sa.Column[Any]) -> str:
    """Nomme le type d'une colonne comme PostgreSQL.

    Args:
        colonne: La colonne.

    Returns:
        Son type, comme « varchar », ou « type inconnu » si le modèle n'en dit pas assez.
    """
    try:
        return colonne.type.compile(dialect=postgresql.dialect()).lower()
    except CompileError:
        return "type inconnu"


def _decrire_le_droit(droit: Droit) -> DroitDecrit:
    """Décrit un droit.

    Args:
        droit: Le droit déclaré.

    Returns:
        Sa description, avec les rôles fournis qui l'ont.
    """
    ont = {ADMINISTRATEUR: True, MEMBRE: droit.membre, LECTEUR: droit.lecture}
    return DroitDecrit(
        nom=droit.nom,
        phrase=droit.phrase,
        roles=[cle for cle in ROLES if ont.get(cle)],
        sensible=droit.sensible,
        portee=droit.portee,
        champ=droit.champ,
    )


def _decrire_l_appel(appel: Appel, debut: str, routes: Sequence[RouteDecrite]) -> AppelDecrit:
    """Cherche la route qui répond à une demande.

    Args:
        appel: La demande.
        debut: Dossier « src » du front, depuis la racine du projet.
        routes: Les routes de l'API.

    Returns:
        La demande, avec les routes trouvées.
    """
    # Collée à un mot en fin d'adresse, une partie variable est d'ordinaire la question, et sinon la
    # fin du mot. Une route qui a tout à fait cette adresse tranche.
    ouverte = re.fullmatch(r"(.*[^/])\{\}", appel.adresse)
    formes = [(ouverte[1], True)] if ouverte else []
    formes += [(appel.adresse, True), (appel.adresse, False)]
    formes += [(ouverte[1], False)] if ouverte else []
    siennes = [r for r in routes if appel.methode in (None, r["methode"])]
    adresse, trouvees = appel.adresse, list[RouteDecrite]()
    for essayee, exacte in formes:
        trouvees = [
            r
            for r in siennes
            if (r["adresse"].rstrip("/") == essayee if exacte else _repond(r["adresse"], essayee))
        ]
        if trouvees:
            adresse = essayee
            break
    if appel.calculee:
        trouvees = []
    ouverte_a_tout = appel.calculee or ouverte is not None
    possible = any(_se_peut(r["adresse"], appel.adresse, ouverte_a_tout) for r in siennes)
    return AppelDecrit(
        methode=appel.methode,
        adresse=adresse.replace("{}{}", "{}"),
        fichier=f"{debut}/{appel.fichier}",
        ligne=appel.ligne,
        routes=[f"{route['methode']} {route['adresse']}" for route in trouvees],
        etat="trouvee" if trouvees else "inconnue" if possible else "absente",
    )


def _repond(route: str, demandee: str) -> bool:
    """Dit si une route répond à une adresse, quoi que le code y calcule.

    Args:
        route: Adresse de la route, où « {id} » accepte tout sauf « / », et « {chemin:path} » tout.
        demandee: Adresse, où « {} » remplace ce que le code calcule.

    Returns:
        Vrai si chaque partie calculée tombe sur une partie libre de la route.
    """
    motif = "".join(
        {"mot": "[^/]+", "suite": ".*"}.get(morceau, re.escape(morceau))
        for morceau in _morceaux(route.rstrip("/"))
    )
    # Un caractère qu'aucune adresse ne contient : seule une partie libre l'accepte.
    return re.fullmatch(motif, demandee.replace("{}", "\0")) is not None


def _se_peut(route: str, demandee: str, ouverte: bool) -> bool:
    """Dit si une route peut répondre à une adresse, selon ce que le code y calcule.

    Args:
        route: Adresse de la route.
        demandee: Adresse, où « {} » remplace ce que le code calcule.
        ouverte: Vrai si l'adresse peut continuer.

    Returns:
        Faux si aucune valeur ne mène l'une à l'autre.
    """
    attendus = _morceaux(route.rstrip("/"))
    donnes = _morceaux(demandee.removesuffix("{}") if ouverte else demandee)
    donnes += ["suite"] if ouverte else []
    reste, vus = [(0, 0)], set[tuple[int, int]]()
    # Les deux adresses s'avancent ensemble, un caractère à la fois.
    while reste:
        if (place := reste.pop()) in vus:
            continue
        vus.add(place)
        i, j = place
        if i == len(attendus) and j == len(donnes):
            return True
        a = attendus[i] if i < len(attendus) else ""
        b = donnes[j] if j < len(donnes) else ""
        # « suite » accepte aussi de ne rien valoir.
        reste += [(i + 1, j)] if a == "suite" else []
        reste += [(i, j + 1)] if b == "suite" else []
        if not a or not b or {a, b} == {"mot", "/"} or (len(a) == len(b) == 1 and a != b):
            continue
        reste.append((i + 1, j + 1))
        reste += [(i, j + 1)] if len(a) > 1 else []
        reste += [(i + 1, j)] if len(b) > 1 else []
    return False


def _morceaux(adresse: str) -> list[str]:
    """Découpe une adresse en ce qui se compare.

    Args:
        adresse: Celle d'une route, ou d'une demande.

    Returns:
        Chaque caractère fixe, « mot » pour une partie libre sans « / », et « suite » pour une
        partie qui les accepte.
    """
    trouves = re.finditer(r"\{([^}]*)\}|.", adresse, re.DOTALL)
    return [
        trouve[0] if trouve[1] is None else "suite" if trouve[1].endswith(":path") else "mot"
        for trouve in trouves
    ]


def _noms_importes(fichier: Path, paquet: Sequence[str]) -> Iterator[tuple[str, int]]:
    """Lit les modules de l'application qu'un fichier importe.

    Args:
        fichier: Le fichier Python.
        paquet: Dossiers qui le contiennent, depuis « backend », pour les imports relatifs.

    Yields:
        Le nom complet de chaque import dans app.modules, et sa ligne.
    """
    try:
        # Des octets, pas un texte : Python y lit lui-même le codage du fichier.
        arbre = ast.parse(fichier.read_bytes(), str(fichier))
    except SyntaxError, ValueError:
        # L'application s'est chargée : ce brouillon ne lui sert pas.
        return
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            noms = [nom.name for nom in noeud.names]
        elif isinstance(noeud, ast.ImportFrom):
            # « from . import x » part du dossier du fichier, « from .. » du dossier au-dessus.
            avant = paquet[: len(paquet) - noeud.level + 1] if noeud.level else ()
            source = ".".join([*avant, *([noeud.module] if noeud.module else [])])
            noms = [f"{source}.{nom.name}" for nom in noeud.names]
        else:
            continue
        yield from ((nom, noeud.lineno) for nom in noms if nom.startswith("app.modules."))


def _champs_lies(contenu: object) -> Iterator[tuple[str, str]]:
    """Cherche dans un contrat les champs qui désignent un élément d'une autre liste.

    Args:
        contenu: Une partie du contrat.

    Yields:
        Le nom du champ, et l'adresse de la liste.
    """
    if isinstance(contenu, list):
        for element in cast("list[object]", contenu):
            yield from _champs_lies(element)
    if isinstance(contenu, dict):
        for nom, valeur in cast("dict[object, object]", contenu).items():
            reglages = cast("dict[object, object]", valeur) if isinstance(valeur, dict) else {}
            if "x-lien" in reglages:
                yield str(nom), str(reglages["x-lien"])
            yield from _champs_lies(cast("object", valeur))


def _liens(champs: Iterable[str], vers: str) -> list[LienDecrit]:
    """Prépare les liens d'une clé étrangère.

    Args:
        champs: Ses colonnes. Celle du client est dans toutes : elle ne dit rien.
        vers: Table désignée.

    Returns:
        Un lien par colonne utile.
    """
    return [LienDecrit(champ=champ, table=vers) for champ in champs if champ != "tenant_id"]


def _ajouter(liens: list[LienDecrit], nouveaux: Iterable[LienDecrit]) -> None:
    """Ajoute des liens à une table, sans en répéter.

    Args:
        liens: Ceux de la table, complétés sur place.
        nouveaux: Ceux à ajouter.
    """
    liens.extend(lien for lien in nouveaux if lien not in liens)
