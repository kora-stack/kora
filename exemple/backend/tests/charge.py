"""De quoi mesurer l'application quand elle est pleine, avec plusieurs personnes à la fois.

« tests/test_charge.py » s'en sert sur toutes les listes des modules du projet : une liste
ajoutée est mesurée sans rien écrire de plus. Le temps dépend du poste, et ne fait donc
jamais échouer un test : une liste qui peine est dite à la fin de « kora test ».

Avec 10 000 éléments, un poste rapide cache bien des défauts. Le nombre de requêtes et de
lignes lues, lui, est le même partout : il montre la page qui sera lente chez le client.
"""

import time
from collections import Counter
from collections.abc import Generator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, contextmanager, nullcontext
from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

import sqlalchemy as sa
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.base.connexion import Base, agir_pour
from app.base.corbeille import ouvrir_la_corbeille
from app.base.portees import sans_limite
from app.base.tables import citer
from app.comptes.modeles import Compte
from app.modules.registre import MODULES
from tests.attaques import CORBEILLE, Demande, existants, lire_les_parametres, ordinaire
from tests.conformite import Operation, operations, suivre
from tests.donnees import en_proprietaire
from tests.scene import Scene

ELEMENTS = 10_000
"""Éléments de chaque liste : quelques années de travail pour une petite structure."""

PERSONNES = 5
"""Personnes qui ouvrent la même liste au même moment."""

DEMANDES = 20
"""Demandes mesurées pour chaque liste, partagées entre ces personnes."""

LIMITE = 1.0
"""Secondes au-delà desquelles une liste est dite lente : une personne se met à attendre. Une
liste de Kora répond dix fois plus vite, même sur un poste occupé par d'autres tests. Une liste
trop lente est mesurée une seconde fois avant d'être nommée."""

REQUETES = 40
"""Requêtes au-delà desquelles une réponse en fait trop. Une liste de Kora en fait sept, sa
corbeille quatorze, et chaque module désigné par un lien en ajoute une ; une requête de plus par
ligne en fait 50 par page."""

LIGNES = 1_000
"""Lignes lues au-delà desquelles une réponse en lit trop : elle trie ou compte elle-même, au
lieu de le demander à la base."""

PEINE = "liste qui peine"
"""Nom de ce que retient le test. tests/conftest.py le montre à la fin."""

NON_MESUREE = "liste non mesurée"
"""Nom de ce que retient le test quand il ne peut rien dire d'une liste."""

INTROUVABLE = "introuvable zzz"
"""Texte cherché : la base doit tout relire pour répondre qu'il n'y est pas."""

TABLES = """
select table_name from information_schema.columns
where table_schema = 'public' and column_name = 'id' and data_type = 'uuid'
"""
"""Tables des modules : toutes ont cet identifiant (app/base/tables.py)."""

COLONNES = """
select a.attname as nom, format_type(a.atttypid, a.atttypmod) as genre,
    t.typcategory::text as famille,
    exists (
        select from pg_index i where i.indrelid = a.attrelid and i.indisunique
            and not cle.attnum = any(i.indkey) and (
                a.attnum = any(i.indkey)
                -- « lower(code) » : un calcul n'a pas de numéro de colonne.
                or pg_get_expr(i.indexprs, i.indrelid) ~ ('\\m' || a.attname || '\\M')
            )
    ) or exists (
        -- Le début et la fin d'une période que rien ne chevauche (app/base/periodes.py) : ce sont
        -- le deuxième et le troisième argument de sa règle.
        select from pg_trigger d where d.tgrelid = a.attrelid
            and d.tgfoid = to_regproc('public.kora_periode')
            and a.attname = any((string_to_array(encode(d.tgargs, 'escape'), '\\000'))[2:3])
    ) as unique
from pg_attribute a
join pg_type t on t.oid = a.atttypid
join pg_attribute cle on cle.attrelid = a.attrelid and cle.attname = 'id'
where a.attrelid = cast(:table as regclass) and a.attnum > 0 and not a.attisdropped
    and a.attgenerated = '' and a.attidentity <> 'a'
"""
"""Colonnes à recopier. « unique » : deux lignes ne peuvent pas y avoir la même valeur, ou pas en
même temps."""

VARIER = {
    "S": """{0} || '-' || "kora rang\"""",
    "N": '{0} + "kora rang"',
    "D": """{0} + "kora rang" * interval '1 day 1 minute'""",
}
"""Comment changer une valeur unique d'une ligne à l'autre, selon la famille de son genre dans
PostgreSQL : texte, nombre, date. La minute est pour une heure seule, qu'un jour ne change pas.
Aucun champ ne peut s'appeler « kora rang »."""

DATES = ("date", "timestamp without time zone")
"""Genres des dates d'une saisie. Celles de Kora, comme « ajoute_le », ont un fuseau."""

PATIENCE = "5min"
"""Temps laissé à PostgreSQL pour les copies. Une règle regardée ligne par ligne, comme celle des
périodes, dépasse sur un poste occupé les trente secondes d'une demande ordinaire."""


class RemplissageError(Exception):
    """Une liste n'a pas pu être remplie. Le message dit pourquoi."""


@dataclass(frozen=True)
class Lecture:
    """Une route qui lit des données, sans viser un élément précis.

    Attributes:
        module: Titre du module.
        operation: La route, comme « GET /api/factures ».
    """

    module: str
    operation: Operation


def lectures() -> list[Lecture]:
    """Cherche les listes des modules du projet, et leurs autres lectures, comme un total.

    Returns:
        Chaque route « GET » dont l'adresse ne contient pas d'identifiant.
    """
    decrites = {o.chemin: o for o in operations() if o.methode == "GET" and "{" not in o.chemin}
    trouvees: list[Lecture] = []
    for module in MODULES:
        for route in iter_route_contexts(module.routeur.routes):
            chemin = str(route.path)
            methodes = cast("set[str]", getattr(route, "methods", None) or set())
            if "GET" in methodes and chemin in decrites:
                trouvees.append(Lecture(module.titre, decrites[chemin]))
    return trouvees


def remplir(scene: Scene, visite: TestClient, liste: Operation) -> None:
    """Remplit une liste : ajoute un élément par l'application, puis le recopie dans la base.

    Args:
        scene: L'application.
        visite: Un navigateur chez « acme », où un administrateur est connecté.
        liste: Une route comme « GET /api/factures », ou « GET /api/factures/corbeille » : les
            copies sont alors supprimées à leur tour.

    Raises:
        RemplissageError: L'élément n'a pas pu être ajouté, ou recopié, ou ses copies ne
            respectent pas le contrat. Il reste alors seul.
    """
    connues = existants(visite, replace(liste, chemin=liste.chemin + "/{id}"))
    jetee = liste.chemin.endswith(CORBEILLE)
    if "id" not in connues and jetee:
        raise RemplissageError("rien de ce que le module supprime n'y arrive")
    if "id" not in connues:
        ajout = next(o for o in operations() if (o.methode, o.chemin) == ("POST", liste.chemin))
        reponse = visite.request(**ordinaire(ajout, connues).arguments())
        raise RemplissageError(
            "ce qu'elle ajoute n'a pas d'identifiant"
            if reponse.is_success
            else f"l'exemple du contrat y est refusé : {raison(reponse)}"
        )
    try:
        element = UUID(connues["id"])
    except ValueError:
        raise RemplissageError("ses éléments n'ont pas l'identifiant des tables de Kora") from None
    refusait = _refus(visite, liste)
    table = scene.faire(lambda base: recopier(base, scene.acme, element, jetee=jetee))
    if not refusait and (refus := _refus(visite, liste)):

        async def effacer(base: Base) -> None:
            """Retire les copies, qui gêneraient les autres mesures.

            Args:
                base: La base ouverte.
            """
            # Une liste et sa corbeille partagent la table : l'autre reste pleine.
            async with base.session(scene.acme) as session, _voir(session, jetee):
                copies = f"delete from {citer(table)} where id <> :id"  # noqa: S608
                if jetee:
                    copies += " and supprime_le is not null"
                await session.execute(sa.text(copies), {"id": element})

        scene.faire(effacer)
        raise RemplissageError(
            "pleine, elle répond mal. Soit elle ne supporte pas autant d'éléments, soit le contrat "
            f"refuse une valeur unique recopiée, comme « F-1 » devenue « F-1-2 » ({refus})"
        )

    async def ranger(moteur: AsyncEngine) -> None:
        """Range la table, ce que PostgreSQL fait seul peu après un gros ajout.

        Args:
            moteur: Moteur ouvert avec le compte propriétaire.
        """
        # « vacuum » est refusé dans une transaction.
        seul = moteur.execution_options(isolation_level="AUTOCOMMIT")
        async with seul.connect() as connexion:
            await connexion.execute(sa.text(f"vacuum analyze {citer(table)}"))

    en_proprietaire(scene.adresses, ranger)


def raison(reponse: Response) -> str:
    """Dit en une ligne pourquoi une demande est refusée.

    Args:
        reponse: La réponse.

    Returns:
        Le code, puis ce que l'application explique, ou le début de la réponse.
    """
    dit = reponse.text
    if "json" in reponse.headers.get("content-type", "") and isinstance(reponse.json(), dict):
        probleme = cast("dict[str, Any]", reponse.json())
        champs = [f"{e['champ']} : {e['message']}" for e in probleme.get("erreurs", [])]
        dit = " ".join([str(probleme.get("detail", dit)), *champs])
    return f"{reponse.status_code}, {' '.join(dit.split())[:200]}"


def _refus(visite: TestClient, liste: Operation) -> str:
    """Ouvre une liste une fois.

    Args:
        visite: Un navigateur connecté.
        liste: La liste.

    Returns:
        Pourquoi elle ne répond pas comme son contrat, ou un texte vide.
    """
    try:
        reponse = visite.request(**ordinaire(liste).arguments())
    except AssertionError as ecart:
        # tests/conformite.py compare chaque réponse à son contrat.
        return str(ecart)[:200]
    return "" if reponse.is_success else raison(reponse)


def _voir(session: AsyncSession, jetee: bool) -> AbstractAsyncContextManager[None]:
    """Fait voir les lignes supprimées, s'il s'agit d'une corbeille.

    Args:
        session: Session de la base.
        jetee: Vrai pour une corbeille.

    Returns:
        De quoi entourer les requêtes.
    """
    return ouvrir_la_corbeille(session) if jetee else nullcontext()


async def recopier(
    base: Base, client: UUID, element: UUID, nombre: int = ELEMENTS, *, jetee: bool = False
) -> str:
    """Recopie une ligne, avec le compte de l'application : la séparation des clients s'applique.

    Args:
        base: La base ouverte.
        client: Le client à qui est la ligne.
        element: Son identifiant.
        nombre: Nombre de copies.
        jetee: Vrai si la ligne est dans la corbeille : ses copies y vont aussi.

    Returns:
        La table qui la contient.

    Raises:
        RemplissageError: Aucune table ne la contient, ou une règle de la table refuse la copie.
    """
    # Un auteur n'a ici aucun droit : sans « sans_limite », la base lui cacherait la ligne à copier.
    async with base.session(client) as session, _voir(session, jetee), sans_limite(session):
        # Avec un auteur, comme de vraies lignes : lire son nom fait aussi travailler la base.
        if compte := await session.scalar(sa.select(Compte.id).limit(1)):
            await agir_pour(session, compte)
        for table in await session.scalars(sa.text(TABLES)):
            # Les noms sont lus dans la base et mis entre guillemets : rien ne vient d'une personne.
            present = f"select 1 from {citer(table)} where id = :id"  # noqa: S608
            if await session.scalar(sa.text(present), {"id": element}) is None:
                continue
            colonnes = await session.execute(sa.text(COLONNES), {"table": f"public.{citer(table)}"})
            valeurs = _valeurs(colonnes.all())
            copie = (
                f"insert into {citer(table)} ({', '.join(valeurs)})"  # noqa: S608
                f" select {', '.join(valeurs.values())}"
                f" from {citer(table)}, generate_series(cast(:debut as int), cast(:fin as int))"
                ' as "kora rang" where id = :id'
            )
            # Une copie naît hors de la corbeille : ses valeurs uniques ne sont pas celles que les
            # copies de la liste ont déjà.
            debut = 2 * nombre if jetee else 1
            rangs = {"debut": debut, "fin": debut + nombre - 1}
            await session.execute(sa.text(f"set local statement_timeout = '{PATIENCE}'"))
            try:
                await session.execute(sa.text(copie), rangs | {"id": element})
                if jetee:
                    # Une ligne ne naît pas supprimée : la base l'interdit. « now » est le début de
                    # cette transaction, donc avant les copies et après tout le reste.
                    jeter = (
                        f"update {citer(table)} set supprime_le = now()"  # noqa: S608
                        " where supprime_le is null and ajoute_le >= now()"
                    )
                    await session.execute(sa.text(jeter))
                # Une règle contrôlée à la validation l'est ainsi tout de suite.
                await session.execute(sa.text("set constraints all immediate"))
            except DBAPIError as erreur:
                raison = str(erreur.orig).partition("\n")[0]
                raise RemplissageError(f"la table {table} refuse la copie : {raison}") from erreur
            return table
    raise RemplissageError("aucune table ne contient l'élément ajouté")


def _valeurs(colonnes: Sequence[Any]) -> dict[str, str]:
    """Écrit les valeurs d'une copie.

    Si une date change d'une copie à l'autre, toutes celles de la saisie avancent d'autant : une
    tournée garde son retour après son départ, comme sa table l'exige. Une heure seule n'avance
    pas avec elles, car elle repasserait par minuit.

    Args:
        colonnes: Les lignes de COLONNES.

    Returns:
        Un morceau de SQL pour chaque colonne, dont le nom est entre guillemets.
    """
    avancent = any(c.unique and c.genre in DATES for c in colonnes)
    return {
        citer(c.nom): _valeur(c, varie=c.unique or (avancent and c.genre in DATES))
        for c in colonnes
    }


def _valeur(colonne: Any, *, varie: bool) -> str:  # noqa: ANN401
    """Écrit la valeur d'une colonne dans une copie.

    Args:
        colonne: Une ligne de COLONNES.
        varie: Vrai si elle change d'une copie à l'autre.

    Returns:
        Un morceau de SQL.
    """
    nom = citer(colonne.nom)
    if colonne.nom == "id":
        return "gen_random_uuid()"
    if colonne.nom == "tenant_id" or not varie or colonne.famille not in VARIER:
        return nom
    return f"cast({VARIER[colonne.famille].format(nom)} as {colonne.genre})"


@dataclass
class Travail:
    """Ce qu'une demande fait faire à la base.

    Attributes:
        requetes: Nombre de requêtes.
        lignes: Nombre de lignes lues ou changées.
    """

    requetes: int = 0
    lignes: int = 0


@contextmanager
def compter() -> Generator[Travail]:
    """Compte ce que la base fait pendant le bloc, quelle que soit la connexion.

    Yields:
        Le compte, juste à la sortie du bloc.
    """
    travail = Travail()

    def noter(_connexion: object, curseur: Any, *_autres: object) -> None:  # noqa: ANN401
        """Ajoute une requête au compte.

        Args:
            _connexion: Non lue.
            curseur: Ce que la requête a rendu.
            *_autres: Non lus.
        """
        travail.requetes += 1
        travail.lignes += max(0, curseur.rowcount)

    event.listen(sa.Engine, "after_cursor_execute", noter)
    try:
        yield travail
    finally:
        event.remove(sa.Engine, "after_cursor_execute", noter)


def mesurer(visite: TestClient, demande: Demande) -> tuple[float, Counter[int]]:
    """Fait la même demande par plusieurs personnes à la fois.

    Args:
        visite: Un navigateur connecté. Tous s'en servent.
        demande: La demande.

    Returns:
        Le temps, en secondes, que 95 demandes sur 100 ne dépassent pas, et le nombre de refus
        par code de réponse.
    """

    def une() -> tuple[float, Response]:
        """Fait une demande.

        Returns:
            Sa durée, en secondes, et la réponse.
        """
        debut = time.perf_counter()
        reponse = visite.request(**demande.arguments())
        return time.perf_counter() - debut, reponse

    with ThreadPoolExecutor(PERSONNES) as personnes:
        lancees = [personnes.submit(une) for _ in range(DEMANDES)]
        faites = [lancee.result() for lancee in lancees]
    durees = sorted(duree for duree, _ in faites)
    refus = Counter(reponse.status_code for _, reponse in faites if not reponse.is_success)
    return durees[int(DEMANDES * 0.95) - 1], refus


def regarder(
    visite: TestClient, lecture: Lecture, *, dite: bool = False
) -> Iterator[tuple[str, str]]:
    """Mesure une route, seule puis avec chaque recherche qu'elle permet.

    Args:
        visite: Un navigateur où un administrateur est connecté.
        lecture: La route.
        dite: Vrai si l'on a déjà dit pourquoi la liste n'est pas remplie.

    Yields:
        PEINE ou NON_MESUREE, et une phrase, pour chaque demande qui n'est pas juste.
    """
    simple = _sans_viser(lecture.operation)
    cas = {"": simple} | {
        f", en cherchant dans « {nom} »": replace(
            simple, parametres={**simple.parametres, nom: texte}
        )
        for nom, texte in _recherches(lecture.operation).items()
    }
    for precision, demande in cas.items():
        nom = f"{lecture.module} : {lecture.operation.chemin}{precision}"
        # La première est comparée au contrat, comme toute réponse. Pas les suivantes : cela
        # prendrait plus de temps que la réponse elle-même.
        with compter() as travail:
            reponse = visite.request(**demande.arguments())
        if not reponse.is_success:
            yield NON_MESUREE, f"{nom}, non mesurée : {raison(reponse)}"
            continue
        if demande is simple and not dite and _vide(reponse):
            yield NON_MESUREE, f"{nom}, vide : aucune route n'y ajoute d'élément à cette adresse"
            continue
        gardes, visite.event_hooks = visite.event_hooks, {}
        try:
            duree, refus = mesurer(visite, demande)
            if duree > LIMITE:
                # Un poste occupé un instant ralentit tout. Une liste lente, elle, l'est deux fois.
                seconde, autres = mesurer(visite, demande)
                duree, refus = min(duree, seconde), refus | autres
        finally:
            visite.event_hooks = gardes
        defauts = [
            f"refuse {nombre} demandes sur {DEMANDES} quand {PERSONNES} personnes l'ouvrent "
            f"(code {code})"
            for code, nombre in refus.items()
        ]
        if travail.requetes > REQUETES:
            defauts.append(f"fait {travail.requetes} requêtes à la base pour une seule réponse")
        # Un fichier à télécharger contient tout : lire toutes les lignes y est normal.
        if travail.lignes > LIGNES and "json" in reponse.headers.get("content-type", ""):
            defauts.append(f"lit {travail.lignes} lignes pour une seule réponse")
        if duree > LIMITE:
            defauts.append(f"répond en {f'{duree:.1f}'.replace('.', ',')} s")
        if defauts:
            yield PEINE, f"{nom}, {', '.join(defauts)}"


def _sans_viser(operation: Operation) -> Demande:
    """Prépare la demande d'une liste entière, sans les paramètres qui désignent un élément.

    L'exemple d'un identifiant ne désigne personne : l'étage de l'arbre « sous » lui serait vide, et
    ne mesurerait rien.

    Args:
        operation: La route.

    Returns:
        La demande. Un identifiant obligatoire y reste.
    """
    demande = ordinaire(operation)
    vises = {
        parametre["name"]
        for contrat, parametre in lire_les_parametres(operation)
        if parametre["in"] == "query"
        and not parametre.get("required")
        and suivre(contrat, parametre.get("schema", {}))[1].get("format") == "uuid"
    }
    gardes = {nom: valeur for nom, valeur in demande.parametres.items() if nom not in vises}
    return replace(demande, parametres=gardes)


def _vide(reponse: Response) -> bool:
    """Dit si une réponse est une liste sans élément.

    Args:
        reponse: Une réponse réussie.

    Returns:
        Vrai pour « [] », ou pour un objet dont une valeur est « [] » et aucune une liste pleine.
    """
    if "json" not in reponse.headers.get("content-type", ""):
        return False
    lu: Any = reponse.json()
    valeurs = list(cast("dict[str, Any]", lu).values()) if isinstance(lu, dict) else [lu]
    listes = [cast("list[object]", valeur) for valeur in valeurs if isinstance(valeur, list)]
    return bool(listes) and not any(listes)


def _recherches(operation: Operation) -> dict[str, str]:
    """Cherche les paramètres où une personne tape un texte libre.

    Args:
        operation: La route.

    Returns:
        Le texte à y chercher, par nom, comme « recherche ».
    """
    textes: dict[str, str] = {}
    for contrat, parametre in lire_les_parametres(operation):
        _, forme = suivre(contrat, parametre.get("schema", {}))
        genre = forme.get("type")
        genres = cast("list[str]", genre) if isinstance(genre, list) else [genre]
        fixe = {"enum", "format", "pattern", "const"} & set(forme)
        if parametre["in"] == "query" and "string" in genres and not fixe:
            textes[parametre["name"]] = INTROUVABLE[: forme.get("maxLength")]
    return textes
