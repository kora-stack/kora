"""Corbeille : une ligne supprimée se garde 30 jours, et peut revenir.

PostgreSQL cache ces lignes à toute requête (« ajouter_une_corbeille », dans
app/base/tables.py). Les fonctions d'ici sont les seules à les voir.
"""

import contextlib
from collections.abc import AsyncGenerator
from datetime import timedelta
from typing import cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.listes import lire_page
from app.base.modeles import DuClient, Jetable
from app.base.portees import sans_limite
from app.base.tables import COMPTE, CORBEILLE, citer

DUREE = timedelta(days=30)
"""Temps pendant lequel une ligne supprimée peut revenir."""

MENAGE = 500
"""Lignes effacées au plus à chaque suppression : la personne attend pendant ce temps."""


_REGLER = sa.text("select set_config(:reglage, :valeur, true)")

_LIENS = sa.text("""
select n.nspname::text as schema, t.relname::text as nom,
    array(
        select a.attname::text from unnest(c.conkey) with ordinality as k (numero, rang)
        join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.numero order by k.rang
    ) as de,
    array(
        select a.attname::text from unnest(c.confkey) with ordinality as k (numero, rang)
        join pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.numero order by k.rang
    ) as vers
from pg_constraint c
join pg_class t on t.oid = c.conrelid
join pg_namespace n on n.oid = t.relnamespace
where c.contype = 'f' and c.confdeltype in ('a', 'r')
    and c.confrelid = cast(:table as regclass)
""")
"""Clés étrangères vers une table qui empêchent d'effacer la ligne désignée, avec leurs colonnes."""


@contextlib.asynccontextmanager
async def ouvrir_la_corbeille(session: AsyncSession) -> AsyncGenerator[None]:
    """Fait voir les lignes supprimées aux requêtes du bloc.

    À garder court : dans ce bloc, une requête qui ne filtre pas « supprime_le » les mélange
    aux autres. Une erreur défait ce que le bloc a fait, et referme la corbeille.

    Args:
        session: Session de la base.

    Yields:
        Rien.

    Example:
        ::

            async with ouvrir_la_corbeille(session):
                nombre = await session.scalar(
                    sa.select(sa.func.count()).where(Facture.supprime_le.is_not(None))
                )
    """
    # Un point de reprise : y revenir rend aussi au réglage sa valeur d'avant, même quand la base
    # refuse toute autre requête après une erreur.
    async with session.begin_nested():
        avant = await session.scalar(sa.select(sa.func.current_setting(CORBEILLE, True)))
        await session.execute(_REGLER, {"reglage": CORBEILLE, "valeur": "ouverte"})
        yield
        await session.execute(_REGLER, {"reglage": CORBEILLE, "valeur": avant or ""})


async def jeter[Ligne: Jetable](
    session: AsyncSession, table: type[Ligne], id: UUID, version: int
) -> bool:
    """Met une ligne dans la corbeille, et efface celles qui y sont depuis trop longtemps.

    Args:
        session: Session de la base.
        table: Modèle de la table.
        id: Identifiant de la ligne.
        version: Version que la personne a lue.

    Returns:
        Faux si la ligne n'existe pas chez ce client sous cette version, ou y est déjà.

    Example:
        ::

            if not await jeter(session, Facture, id, version):
                raise ModifieEntreTempsError
    """
    async with ouvrir_la_corbeille(session):
        jetee = await session.scalar(
            sa.update(table)
            .where(table.id == id, table.version == version, table.supprime_le.is_(None))
            # La base remplace cette date par la sienne, et ajoute la personne.
            .values(supprime_le=sa.func.now(), version=version + 1)
            .returning(table.id)
        )
        if jetee is not None:
            # Le ménage est celui de l'application : il vaut pour les lignes de tous.
            async with sans_limite(session):
                await _faire_le_menage(session, table)
    return jetee is not None


async def remettre[Ligne: Jetable](
    session: AsyncSession, table: type[Ligne], id: UUID
) -> Ligne | None:
    """Sort une ligne de la corbeille, telle qu'elle était.

    Args:
        session: Session de la base.
        table: Modèle de la table.
        id: Identifiant de la ligne.

    Returns:
        La ligne, ou None si elle n'est pas, ou plus, dans la corbeille de ce client.

    Raises:
        IntegrityError: Une valeur unique a été reprise entre-temps par une autre ligne.
    """
    async with ouvrir_la_corbeille(session):
        return await session.scalar(
            sa.update(table)
            .where(table.id == id, _recuperable(table))
            .values(supprime_le=None, version=table.version + 1)
            .returning(table)
            # Sans cela, la session rendrait la ligne telle qu'elle l'a déjà lue.
            .execution_options(populate_existing=True)
        )


async def lire_la_corbeille[Ligne: Jetable](
    session: AsyncSession, table: type[Ligne], taille: int, page: int = 1
) -> tuple[int, list[Ligne]]:
    """Lit une page de la corbeille, les dernières supprimées d'abord.

    Args:
        session: Session de la base.
        table: Modèle de la table.
        taille: Nombre de lignes d'une page.
        page: Numéro de la page, à partir de 1.

    Returns:
        Le nombre de lignes qui peuvent revenir, et celles de la page.
    """
    voulues = (
        sa.select(table)
        .where(_recuperable(table))
        .order_by(table.supprime_le.desc(), table.id.desc())
    )
    async with ouvrir_la_corbeille(session):
        return await lire_page(session, voulues, taille, page)


def _recuperable(table: type[Jetable]) -> sa.ColumnElement[bool]:
    """Choisit les lignes de la corbeille qui peuvent encore revenir.

    Args:
        table: Modèle de la table.

    Returns:
        La condition. Une ligne trop ancienne n'y répond pas, même si le ménage n'est pas
        encore passé.
    """
    return table.supprime_le > sa.func.now() - DUREE


async def que_rien_ne_designe(
    session: AsyncSession, table: type[DuClient], *, sauf_elle_meme: bool = False
) -> list[sa.ColumnElement[bool]]:
    """Choisit les lignes qu'aucune autre ne désigne, d'après les clés étrangères de la base.

    La requête qui s'en sert doit voir toutes les lignes : elle se fait dans
    « ouvrir_la_corbeille » et « sans_limite ».

    Args:
        session: Session de la base.
        table: Modèle de la table.
        sauf_elle_meme: Vrai pour ne pas compter les lignes de cette même table.

    Returns:
        Les conditions, à donner toutes à « where ».
    """
    cible = cast("sa.Table", sa.inspect(table).local_table)
    libres: list[sa.ColumnElement[bool]] = []
    nom = f"public.{citer(cible.name)}"
    for lien in await session.execute(_LIENS, {"table": nom}):
        if sauf_elle_meme and (lien.schema, lien.nom) == ("public", cible.name):
            continue
        autre = sa.table(lien.nom, *map(sa.column, lien.de), schema=lien.schema).alias()
        paires: list[tuple[str, str]] = list(zip(lien.de, lien.vers, strict=True))
        meme: list[sa.ColumnElement[bool]] = [autre.c[de] == cible.c[vers] for de, vers in paires]
        libres.append(~sa.exists().where(*meme))
    return libres


async def _trouver_les_tours(session: AsyncSession, table: type[Jetable]) -> list[UUID]:
    """Trouve les lignes trop anciennes qui ne sont plus désignées que l'une par l'autre.

    Dans une table reliée à elle-même, Awa peut dépendre de Koffi, et Koffi d'Awa, une fois les deux
    dans la corbeille : la règle des boucles ne regarde que ce qui n'y est pas. Chacun garderait
    l'autre pour toujours.

    Args:
        session: Session de la base, où la corbeille est ouverte.
        table: Modèle de la table.

    Returns:
        Leurs identifiants, à effacer d'un seul ordre. Rien si la table n'est pas reliée à
        elle-même, ou si une autre ligne en désigne encore une, de près ou de loin.
    """
    cible = cast("sa.Table", sa.inspect(table).local_table)
    liens = await session.execute(_LIENS, {"table": f"public.{citer(cible.name)}"})
    siens = [lien for lien in liens if (lien.schema, lien.nom) == ("public", cible.name)]
    if not siens:
        return []
    dessous, dessus = cible.alias("dessous"), cible.alias("dessus")
    paires: list[list[tuple[str, str]]] = [
        list(zip(lien.de, lien.vers, strict=True)) for lien in siens
    ]

    def designe(haut: sa.FromClause) -> sa.ColumnElement[bool]:
        """Dit que « dessous » désigne une ligne.

        Args:
            haut: La table de cette ligne.

        Returns:
            La condition.
        """
        egales = (sa.and_(*(dessous.c[de] == haut.c[vers] for de, vers in lien)) for lien in paires)
        return sa.or_(*egales)

    limite = sa.func.now() - DUREE
    libres = await que_rien_ne_designe(session, table, sauf_elle_meme=True)
    recente = sa.or_(dessous.c.supprime_le.is_(None), dessous.c.supprime_le > limite)
    # Ceux qu'il faut garder, puis tous ceux dont ils dépendent.
    gardes = (
        sa.select(cible.c.id)
        .where(
            cible.c.supprime_le <= limite,
            sa.or_(*(~libre for libre in libres), sa.exists().where(designe(cible), recente)),
        )
        .cte("gardes", recursive=True)
    )
    gardes = gardes.union(
        sa.select(dessus.c.id)
        .join(dessous, designe(dessus))
        .join(gardes, gardes.c.id == dessous.c.id)
        .where(dessus.c.supprime_le <= limite)
    )
    tours = (
        sa.select(table.id)
        .where(table.supprime_le <= limite, table.id.not_in(sa.select(gardes.c.id)))
        .with_for_update(skip_locked=True)
    )
    return list(await session.scalars(tours))


async def _faire_le_menage(session: AsyncSession, table: type[Jetable]) -> None:
    """Efface pour de bon les lignes trop anciennes du client.

    Fait à chaque suppression : aucune tâche de nuit n'est à installer. Une ligne qu'une
    autre désigne encore reste, cachée.

    Args:
        session: Session de la base, où la corbeille est ouverte.
        table: Modèle de la table.
    """
    # Écartées tout de suite : essayées, elles prendraient à chaque fois la place des autres.
    libres = await que_rien_ne_designe(session, table)
    anciennes = (
        sa.select(table.id)
        .where(table.supprime_le <= sa.func.now() - DUREE, *libres)
        .order_by(table.supprime_le)
        .limit(MENAGE)
        # Une ligne que quelqu'un remet, ou qu'un autre ménage efface, est laissée.
        .with_for_update(skip_locked=True)
    )
    choisies = list(await session.scalars(anciennes)) or await _trouver_les_tours(session, table)
    if not choisies:
        return
    # Une ligne désignée à l'instant même fait tout remettre à la suppression suivante.
    with contextlib.suppress(IntegrityError):
        async with session.begin_nested():
            # Ce qui part avec elles, comme leurs fichiers, n'est le geste de personne : le journal
            # dirait sinon que Koffi a retiré le fichier d'Awa.
            personne = await session.scalar(sa.select(sa.func.current_setting(COMPTE, True)))
            await session.execute(_REGLER, {"reglage": COMPTE, "valeur": ""})
            await session.execute(sa.delete(table).where(table.id.in_(choisies)))
            await session.execute(_REGLER, {"reglage": COMPTE, "valeur": personne or ""})
