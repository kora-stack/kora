"""Remise des données d'un seul client, comme elles étaient dans une sauvegarde.

« kora-wrapper tenant restaurer » remplit une base à part avec la sauvegarde, puis appelle ce
module. Il copie de cette base vers celle qui sert les lignes d'un client, en une transaction : tout
revient, ou rien. Les autres clients travaillent pendant ce temps.

La séparation des clients reste en place, FORCE compris : même avec une faute ici, PostgreSQL ne
montre et ne retire que les lignes de ce client.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid7

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from app.base import isolation, migrer
from app.base.connexion import FERMETURE, OuvrirSession, attacher, cle_de_fermeture
from app.base.numeros import avancer_les_compteurs
from app.base.tables import CORBEILLE, MIGRATION, REGLAGE, citer
from app.droits.modeles import ADMINISTRATEUR
from app.fichiers.menage import SANS_DELAI
from app.personnes.effacement import RefuseError, refaire
from app.personnes.effaces import Effacement

GARDEES = ("audit", "audit_sceaux", "compteurs")
"""Tables qui ne changent pas : le journal raconte ce qui s'est passé, et ses lignes sont
scellées. Un compteur ne recule jamais, car le numéro d'une fiche perdue est peut-être sur un
papier ; « avancer_les_compteurs » le porte au moins à celui de la sauvegarde."""

VIDEES = ("echecs_de_connexion", "envois", "liens", "sessions")
"""Tables qui ne reviennent pas. Chacun se reconnecte, un vieux lien ne remarche pas, et une demande
déjà faite n'est plus reconnue : ce qu'elle a créé n'est peut-être plus là."""

SOURCE = "serveur"
"""Ce que le journal d'audit donne comme origine à un geste fait hors de l'application."""

_ATTENTE = "60s"
"""Temps laissé à ceux qui enregistrent encore quelque chose chez ce client."""

_OCCUPE = {"55P03", "40P01"}
"""Codes de PostgreSQL pour une attente trop longue, et pour deux travaux qui s'attendent l'un
l'autre."""

_EN_VOL = 64
"""Morceaux gardés en mémoire entre les deux bases, d'environ 64 Ko chacun."""

_REGLER = sa.text("select set_config(:reglage, :valeur, true)")

_CLIENT = sa.text("select id from kora.tenants where identifiant = :nom")

_TABLES = sa.text("""
    select c.relname::text, array_agg(a.attname::text order by a.attname::text)
    from pg_class c join pg_attribute a on a.attrelid = c.oid
    where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
        and not c.relispartition and a.attnum > 0 and not a.attisdropped
        -- PostgreSQL recalcule les autres, comme celle de la recherche.
        and a.attgenerated = ''
    group by c.relname order by c.relname
""")

_EFFACEMENTS = sa.text("""
    select id, tenant_id, source, element_id, le from kora.effacements where tenant_id = :client
""")

# Le journal d'audit, et non les comptes : lui seul dit si une personne a désactivé celui-là, ou si
# c'est une remise faite plus tôt, que l'on est peut-être en train de défaire.
_ACCES = sa.text("""
    select id, element, apres -> 'actif' = 'false' from audit
    where source = 'comptes' and geste = 'modifie' and apres ? 'actif' order by le, id
""")

_FERMER = sa.text("""
    update comptes set actif = false where actif and id = any(cast(:comptes as uuid[]))
""")

_VERSION = sa.text("select coalesce(max(version), 0) from versions_des_droits")

_AVANCER = sa.text("""
    insert into versions_des_droits (id, version) values (:id, :version)
    on conflict (tenant_id) do update set version = excluded.version
""")

_ADMINISTRATEUR = sa.text("""
    select exists (
        select from comptes c join roles_des_comptes r on r.compte_id = c.id
        where r.role = :role and c.actif and c.mot_de_passe is not null
    )
""")

# Fichiers d'une personne effacée que le stockage n'a pas encore supprimés : sans leur ligne, ils y
# resteraient pour toujours (app/personnes/restes.py).
_GARDER_LES_RESTES = sa.text("""
    create temp table kora_restes on commit drop as
    select * from fichiers_joints where envoye_le = :sans_delai
""")

# Le compte qui avait envoyé le fichier n'est peut-être plus là. La ligne va partir : n'importe
# lequel convient.
_RENDRE_LES_RESTES = """
    insert into fichiers_joints ({colonnes})
    select {colonnes} from (
        select (jsonb_populate_record(r, jsonb_build_object('envoye_par', coalesce(
            (select id from comptes where id = r.envoye_par),
            (select id from comptes order by id limit 1)
        )))).* from pg_temp.kora_restes r
    ) restes
    where envoye_par is not null
    on conflict do nothing
"""

# La file revient avec le reste. Un travail dont l'heure est passée s'est peut-être fait depuis la
# sauvegarde : un message repartirait. Le wrapper fait pareil quand il remet toute la base
# (internal/base/travaux.go).
_DEMANDER = sa.text("""
    update travaux set etat = 'retard', commence_le = null,
        erreur = 'Les données viennent d''une sauvegarde : ce travail est peut-être déjà fait.'
    where etat = 'attente' and not regulier and a_faire_le <= now()
""")

_NOTER = sa.text("""
    insert into audit (id, source, geste, fait) values (:id, :source, 'fait', :fait)
""")

journal = logging.getLogger("app")


class RefusError(Exception):
    """Ces données ne peuvent pas être remises. Le message dit pourquoi, et rien n'a changé."""


@dataclass(frozen=True, slots=True)
class Remise:
    """Ce qui a été fait.

    Attributes:
        lignes: Nombre de lignes remises, toutes tables ensemble.
        effacees: Fiches de la sauvegarde effacées de nouveau : la personne l'avait demandé depuis.
        administrateur: Faux si plus aucun administrateur de ce client ne peut se connecter.
    """

    lignes: int
    effacees: int
    administrateur: bool


async def remettre(
    vivante: AsyncEngine,
    essai: AsyncEngine,
    nom: str,
    date: str,
    une_fois_ferme: Callable[[], Awaitable[None]] | None = None,
) -> Remise:
    """Remet les données d'un client telles que les garde une autre base.

    Le client est fermé pendant ce temps : l'API lui répond 503. Le journal d'audit ne revient pas
    en arrière, et reçoit la date. Un compte désactivé depuis le reste. Le nom du client, sa place
    et son accès ne changent pas : ce sont des réglages du serveur.

    Un déclencheur d'un module qui change ce qu'il reçoit fait échouer la remise. Il doit laisser
    passer les lignes telles quelles pendant une remise : voir « EN_MIGRATION »
    (app/base/tables.py), et « Remettre un seul client » dans le manuel.

    Args:
        vivante: Base qui sert, avec le compte propriétaire.
        essai: Base où la sauvegarde a été remise, avec le même compte. Les fiches effacées depuis y
            sont effacées aussi, avant que rien ne soit copié.
        nom: Nom court du client.
        date: Date de la sauvegarde, telle qu'elle doit se lire dans le journal d'audit.
        une_fois_ferme: Travail à faire quand plus rien ne s'enregistre chez ce client, avant de
            toucher à ses données : le wrapper sauvegarde alors toute la base. Son erreur arrête
            tout.

    Returns:
        Ce qui a été fait.

    Raises:
        RefusError: Le client n'est pas dans les deux bases, elles n'ont pas les mêmes tables, ou
            quelqu'un travaille encore chez lui.
        VersionInconnueError: Une base est plus récente que l'application.
        IsolationIncompleteError: La base qui sert ne sépare pas bien ses clients.
        SQLAlchemyError: PostgreSQL refuse le travail.
    """
    if await migrer.en_attente(vivante) or await migrer.en_attente(essai):
        raise RefusError("une des deux bases attend une mise à jour")
    async with vivante.begin() as la:
        await la.run_sync(lambda c: isolation.exiger(isolation.manques_des_tables(c)))
        client = await _fermer(la, nom)
        if une_fois_ferme is not None:
            await une_fois_ferme()
        effacees = await _effacer_de_nouveau(la, essai, client)
        async with essai.begin() as ici:
            await _regler(ici, client)
            tables = await _tables_communes(la, ici)
            ecartes = await _ecartes_depuis(la, ici)
            lignes = await _echanger(la, ici, client, tables)
        await la.execute(_FERMER, {"comptes": ecartes})
        await la.execute(_DEMANDER)
        await la.execute(
            _NOTER, {"id": uuid7(), "source": SOURCE, "fait": f"Données remises comme le {date}"}
        )
        administrateur = await la.scalar(_ADMINISTRATEUR, {"role": ADMINISTRATEUR})
    return Remise(lignes, effacees, administrateur=bool(administrateur))


async def _fermer(la: AsyncConnection, nom: str) -> UUID:
    """Ferme un client jusqu'à la fin de la transaction, et attend ceux qui y travaillent encore.

    Args:
        la: Base qui sert.
        nom: Nom court du client.

    Returns:
        Son identifiant.

    Raises:
        RefusError: Il n'existe pas, ou l'attente est trop longue.
        DBAPIError: PostgreSQL refuse autre chose.
    """
    client = await la.scalar(_CLIENT, {"nom": nom})
    if client is None:
        raise RefusError(f"aucun client « {nom} »")
    await _regler(la, client)
    await la.execute(_REGLER, {"reglage": "lock_timeout", "valeur": _ATTENTE})
    # Un serveur réglé pour couper les transactions qui ne font rien couperait celle-ci pendant la
    # sauvegarde.
    await la.execute(_REGLER, {"reglage": "idle_in_transaction_session_timeout", "valeur": "0"})
    try:
        await la.execute(
            sa.text("select pg_advisory_xact_lock(:fermeture, :cle)"),
            {"fermeture": FERMETURE, "cle": cle_de_fermeture(client)},
        )
        # Un travail fait hors de l'application ne prend pas ce verrou. Mais toute ligne ajoutée
        # retient celle de son client, à cause de sa clé étrangère.
        await la.execute(
            sa.text("select from kora.tenants where id = :client for update"), {"client": client}
        )
    except DBAPIError as erreur:
        if getattr(erreur.orig, "sqlstate", None) not in _OCCUPE:
            raise
        raise RefusError(
            f"un travail est encore en cours chez « {nom} ». Réessayez dans un moment"
        ) from erreur
    return client


async def _regler(connexion: AsyncConnection, client: UUID) -> None:
    """Prépare une transaction : elle ne voit que ce client, corbeille comprise.

    Args:
        connexion: La base.
        client: Le client.
    """
    # « MIGRATION » : les lignes gardent leurs auteurs et leurs dates, le journal d'audit n'en
    # reçoit pas une par ligne, et un élément validé revient comme il était.
    for reglage, valeur in ((REGLAGE, str(client)), (MIGRATION, "oui"), (CORBEILLE, "ouverte")):
        await connexion.execute(_REGLER, {"reglage": reglage, "valeur": valeur})


async def _effacer_de_nouveau(la: AsyncConnection, essai: AsyncEngine, client: UUID) -> int:
    """Efface de la sauvegarde les fiches qui l'ont été depuis à la demande d'une personne.

    Fait une fois le client fermé : aucune ne peut l'être pendant la copie.

    Args:
        la: Base qui sert. Sa liste d'effacements est complète, même après une restauration : elle
            ne s'ouvre qu'à cette condition (« app.personnes.effacement.reprendre »).
        essai: Base de la sauvegarde.
        client: Le client.

    Returns:
        Combien de fiches ont été effacées.

    Raises:
        RefusError: Le client n'existe pas encore dans la sauvegarde, ou un module n'accepte plus
            qu'une fiche soit effacée.
    """
    async with essai.connect() as ici:
        if not await ici.scalar(
            sa.text("select exists (select from kora.tenants where id = :client)"),
            {"client": client},
        ):
            raise RefusError("ce client n'existait pas encore dans cette sauvegarde")
        connus = {ligne[0] for ligne in await ici.execute(_EFFACEMENTS, {"client": client})}
    faits = [Effacement(*ligne) for ligne in await la.execute(_EFFACEMENTS, {"client": client})]
    manquants = [fait for fait in faits if fait.id not in connus]
    if not manquants:
        return 0
    try:
        return await refaire(_sessions(essai), journal.warning, client, manquants)
    except RefuseError as refus:
        raise RefusError(f"une fiche effacée depuis reviendrait, car {refus}") from refus


def _sessions(moteur: AsyncEngine) -> OuvrirSession:
    """Donne de quoi ouvrir une session chez un client, sans toute la surveillance de « Base ».

    Args:
        moteur: La base, avec le compte propriétaire.

    Returns:
        Une fonction comme « Base.session ».
    """
    fabrique = async_sessionmaker(moteur, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def ouvrir(client: UUID) -> AsyncGenerator[AsyncSession]:
        """Ouvre une session, que l'appelant valide.

        Args:
            client: Client à servir.

        Yields:
            La session.
        """
        async with fabrique() as session:
            attacher(session, client)
            yield session

    return ouvrir


async def _tables(connexion: AsyncConnection) -> dict[str, list[str]]:
    """Lit les tables d'une base.

    Args:
        connexion: La base.

    Returns:
        Les colonnes de chaque table, sauf celles que PostgreSQL calcule.
    """
    return {table: [*colonnes] for table, colonnes in await connexion.execute(_TABLES)}


async def _tables_communes(la: AsyncConnection, ici: AsyncConnection) -> dict[str, list[str]]:
    """Lit les tables à échanger, et leurs colonnes.

    Args:
        la: Base qui sert.
        ici: Base de la sauvegarde.

    Returns:
        Les colonnes de chaque table, sauf celles que PostgreSQL calcule.

    Raises:
        RefusError: Les deux bases n'ont pas les mêmes. Quelqu'un a changé une table à la main.
    """
    servies, gardees = [await _tables(base) for base in (la, ici)]
    if servies != gardees:
        autres = sorted(
            table
            for table in servies.keys() | gardees.keys()
            if servies.get(table) != gardees.get(table)
        )
        raise RefusError(
            "la base qui sert et la sauvegarde n'ont pas les mêmes tables ou les mêmes colonnes : "
            + ", ".join(autres)
        )
    return {table: colonnes for table, colonnes in servies.items() if table not in GARDEES}


async def _ecartes_depuis(la: AsyncConnection, ici: AsyncConnection) -> list[UUID]:
    """Cherche les comptes qu'une personne a désactivés depuis la sauvegarde.

    Args:
        la: Base qui sert.
        ici: Base de la sauvegarde.

    Returns:
        Les comptes, sauf ceux réactivés ensuite.
    """
    connus = {ligne[0] for ligne in await ici.execute(_ACCES)}
    dernier = {
        compte: ecarte for id, compte, ecarte in await la.execute(_ACCES) if id not in connus
    }
    return [compte for compte, ecarte in dernier.items() if ecarte]


async def _echanger(
    la: AsyncConnection, ici: AsyncConnection, client: UUID, tables: Mapping[str, Sequence[str]]
) -> int:
    """Remplace les lignes d'un client par celles de la sauvegarde.

    Args:
        la: Base qui sert.
        ici: Base de la sauvegarde.
        client: Le client.
        tables: Les tables, avec leurs colonnes.

    Returns:
        Nombre de lignes remises.

    Raises:
        RefusError: Une table n'a pas gardé ce qu'elle a reçu, tel quel.
    """
    version = max(await la.scalar(_VERSION) or 0, await ici.scalar(_VERSION) or 0)
    # Par une table temporaire : PostgreSQL refuse de copier droit dans une table qui sépare ses
    # clients.
    recues = {
        table: (f"kora_remise_{rang}", colonnes)
        for rang, (table, colonnes) in enumerate(tables.items())
        if table not in VIDEES
    }
    comptes: dict[str, int] = {}
    for table, (tampon, colonnes) in recues.items():
        comptes[table] = await _copier(la, ici, client, table, tampon, colonnes)
    await la.execute(_GARDER_LES_RESTES, {"sans_delai": SANS_DELAI})
    # Un seul ordre pour toutes les tables, à l'aller comme au retour. PostgreSQL ne contrôle les
    # liens qu'à la fin de l'ordre : aucun rang à trouver, même si deux tables se citent l'une
    # l'autre.
    await _d_un_coup(
        la,
        [f"delete from public.{citer(table)} where tenant_id = '{client}'" for table in tables],  # noqa: S608
    )
    await _d_un_coup(
        la,
        [
            f"insert into public.{citer(table)} ({_liste(colonnes)}) overriding system value"  # noqa: S608
            f" select {_liste(colonnes)} from pg_temp.{tampon}"
            for table, (tampon, colonnes) in recues.items()
        ],
    )
    for table, (tampon, colonnes) in recues.items():
        await _comparer(la, table, tampon, colonnes, comptes[table])
    await la.exec_driver_sql(_RENDRE_LES_RESTES.format(colonnes=_liste(tables["fichiers_joints"])))
    await avancer_les_compteurs(la, ici)
    # Toujours vers l'avant : l'application croirait sinon à jour les règles qu'elle a en mémoire.
    await la.execute(_AVANCER, {"id": uuid7(), "version": version + 1})
    return sum(comptes.values())


async def _comparer(
    la: AsyncConnection, table: str, tampon: str, colonnes: Sequence[str], attendues: int
) -> None:
    """Vérifie qu'une table a gardé chaque ligne reçue, telle quelle.

    Args:
        la: Base qui les a reçues.
        table: La table.
        tampon: Table temporaire d'où elles viennent.
        colonnes: Ses colonnes.
        attendues: Nombre de lignes reçues.

    Raises:
        RefusError: Il en manque, ou un déclencheur en a changé.
    """
    # Une somme d'empreintes : elle ne dépend pas de l'ordre, et ne demande aucun tri.
    vues = [
        (
            await la.execute(
                sa.text(
                    "select count(*), sum(hashtextextended(t::text, 0))"  # noqa: S608
                    f" from (select {_liste(colonnes)} from {source}) t"
                )
            )
        ).one()
        for source in (f"pg_temp.{tampon}", f"public.{citer(table)}")
    ]
    if vues[1][0] != attendues:
        raise RefusError(
            f"la table « {table} » garde {vues[1][0]} lignes sur {attendues} : un déclencheur ou"
            " une règle en refuse"
        )
    if vues[0] != vues[1]:
        raise RefusError(
            f"un déclencheur de la table « {table} » change les lignes qu'elle reçoit. Dans le"
            " manuel, « Remettre un seul client » dit quoi y ajouter"
        )


def _liste(colonnes: Sequence[str]) -> str:
    """Écrit des colonnes en SQL.

    Args:
        colonnes: Leurs noms.

    Returns:
        Les noms cités, séparés par des virgules.
    """
    return ", ".join(citer(colonne) for colonne in colonnes)


async def _d_un_coup(connexion: AsyncConnection, ordres: Sequence[str]) -> None:
    """Exécute plusieurs ordres comme un seul.

    Args:
        connexion: La base.
        ordres: Des ordres qui changent des lignes, sans paramètre.
    """
    parties = ", ".join(f"o{rang} as ({ordre})" for rang, ordre in enumerate(ordres))
    await connexion.exec_driver_sql(f"with {parties} select 1")


async def _copier(
    la: AsyncConnection,
    ici: AsyncConnection,
    client: UUID,
    table: str,
    tampon: str,
    colonnes: Sequence[str],
) -> int:
    """Copie les lignes d'un client dans une table temporaire de l'autre base.

    Rien ne passe par un fichier, et la mémoire ne grandit pas avec la table.

    Args:
        la: Base qui les reçoit.
        ici: Base qui les a.
        client: Le client.
        table: La table.
        tampon: Nom de la table temporaire.
        colonnes: Ses colonnes.

    Returns:
        Nombre de lignes copiées.

    Raises:
        Exception: Ce que PostgreSQL refuse, d'un côté ou de l'autre.
    """
    liste = _liste(colonnes)
    await la.execute(
        sa.text(
            f"create temp table {tampon} on commit drop as"  # noqa: S608
            f" select {liste} from public.{citer(table)} with no data"
        )
    )
    source, cible = [await _pilote(base) for base in (ici, la)]
    morceaux: asyncio.Queue[bytes | None] = asyncio.Queue(_EN_VOL)

    async def lire() -> None:
        """Lit la table, morceau par morceau."""
        await source.copy_from_query(
            f"select {liste} from public.{citer(table)} where tenant_id = '{client}'",  # noqa: S608
            output=morceaux.put,
        )
        await morceaux.put(None)

    async def arriver() -> AsyncGenerator[bytes]:
        """Donne les morceaux dans l'ordre.

        Yields:
            Un morceau, au format texte de COPY. L'autre, binaire, contient des numéros de types
            qui changent d'une base à l'autre.
        """
        while (morceau := await morceaux.get()) is not None:
            yield morceau

    try:
        async with asyncio.TaskGroup() as taches:
            taches.create_task(lire())
            fait = await cible.copy_to_table(
                tampon, source=arriver(), columns=[*colonnes], schema_name="pg_temp"
            )
    except BaseExceptionGroup as groupe:
        # La première cause : l'autre côté n'a fait que s'arrêter avec lui.
        raise groupe.exceptions[0] from None
    return int(str(fait).removeprefix("COPY "))


async def _pilote(connexion: AsyncConnection) -> Any:  # noqa: ANN401
    """Donne la connexion d'asyncpg, la seule à savoir copier en masse.

    Args:
        connexion: Une connexion de SQLAlchemy, dans une transaction.

    Returns:
        Celle d'asyncpg, dans la même transaction. Asyncpg ne publie pas ses types.
    """
    brute = await connexion.get_raw_connection()
    return cast("Any", brute.driver_connection)
