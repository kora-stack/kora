"""Lecture du journal d'audit, prête à montrer.

La base garde des identifiants ; une personne lit des noms. Une page du journal demande quelques
requêtes, quel que soit son nombre de lignes.
"""

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import TableSuivie, Trace, tables_suivies
from app.base.corbeille import ouvrir_la_corbeille
from app.base.listes import PAR_PAGE, compter_les_pages, lire_page
from app.base.portees import sans_limite
from app.base.recherche import contient, sans_accent
from app.base.tables import citer
from app.circuits.modeles import Decision, Demande, Remplacement
from app.comptes.modeles import Compte, RoleDuCompte
from app.contrats.journal import (
    GesteDuJournal,
    LigneDuJournal,
    PageDuJournal,
    PersonneDuJournal,
    PersonnesDuJournal,
)
from app.droits.modeles import DroitDuRole, Equipe, MembreDeLEquipe, Role
from app.fichiers.champ import DECLARES
from app.fichiers.modeles import LigneFichier
from app.fichiers.tables import PREFIXE

COMPTES = Compte.__tablename__

type Designe = tuple[str, UUID]
"""Un élément : sa table et son identifiant."""

# Le dernier nom connu. L'index « audit_par_element » le donne sans lire toute l'histoire.
_NOMS_DU_JOURNAL = sa.text("""
    select i.id, (
        select a.nom from audit a
        where a.element = i.id and a.source = :source and a.nom <> ''
        order by a.le desc limit 1
    ) from unnest(cast(:ids as uuid[])) i (id)
""")

# « <= » : le nom du rôle ou de l'équipe ce jour-là. Renommé « Directeur » depuis, il ne l'était
# pas encore.
_NOMS_DU_JOUR = sa.text("""
    select t.id, (
        select a.nom from audit a
        where a.element = cast(t.nom as uuid) and a.nom <> ''
            and a.source = case t.source
                when 'membres_des_equipes' then 'equipes'
                when 'remplacements' then 'comptes' else 'roles' end
            and a.le <= t.le
        order by a.le desc limit 1
    ) from audit t where t.id = any(cast(:ids as uuid[]))
""")

_GROUPES = {
    RoleDuCompte.__tablename__: Role.__tablename__,
    MembreDeLEquipe.__tablename__: Equipe.__tablename__,
    Remplacement.__tablename__: COMPTES,
}
"""Tables dont une ligne relie une personne à un groupe ou à une autre, et la table qui nomme
l'autre bout."""

_NOMMEES_AILLEURS = {Decision.__tablename__: Demande.__tablename__}
"""Tables dont une ligne garde, à la place d'un nom personnel, l'identifiant d'une autre table."""

_LIENS_RETIRES = {COMPTES: {"role_id": Role.__tablename__}}
"""Colonnes qui n'existent plus, et la table que désignent leurs valeurs dans d'anciennes lignes.

Un compte n'avait qu'un rôle, dans la ligne du compte, avant la migration 0006.
"""


@dataclass(frozen=True, slots=True)
class Filtre:
    """Ce que la personne veut voir. Sans rien, tout le journal.

    Attributes:
        personne: Compte de qui a agi.
        sources: Tables à montrer. Aucune : toutes.
        geste: Geste à montrer.
        depuis: Premier moment montré.
        jusqu_a: Moment où s'arrêter, exclu.
        element: Élément dont on veut l'histoire.
    """

    personne: UUID | None = None
    sources: Sequence[str] = ()
    geste: GesteDuJournal | None = None
    depuis: datetime | None = None
    jusqu_a: datetime | None = None
    element: UUID | None = None


async def lire(
    session: AsyncSession,
    filtre: Filtre,
    apres: UUID | None,
    phrases: Mapping[str, str],
    nombre: int = PAR_PAGE,
    *,
    reserves: Collection[str] = (),
) -> PageDuJournal:
    """Lit une page du journal, les lignes les plus récentes d'abord.

    La page suivante part de la dernière ligne lue. Une ligne écrite entre-temps ne décale donc
    rien, et la base ne relit pas ce qui est déjà à l'écran.

    Args:
        session: Session de la base.
        filtre: Ce que la personne veut voir.
        apres: Dernière ligne déjà lue, ou None pour la première page.
        phrases: Ce que chaque droit permet, par nom de droit.
        nombre: Combien de lignes, au plus.
        reserves: Champs que la personne n'a pas le droit de voir, comme « factures.marge ». Le
            journal dit qu'ils ont changé, sans dire leurs valeurs.

    Returns:
        La page. Vide si « apres » n'est pas une ligne de ce client.
    """
    voulues = _choisir(filtre).order_by(Trace.le.desc(), Trace.id.desc()).limit(nombre + 1)
    if apres is not None:
        borne = (await session.execute(sa.select(Trace.le).where(Trace.id == apres))).one_or_none()
        if borne is None:
            return PageDuJournal(elements=[], suite=None)
        voulues = voulues.where(sa.tuple_(Trace.le, Trace.id) < sa.tuple_(borne.le, apres))
    traces = list(await session.scalars(voulues))
    lues = traces[:nombre]
    return PageDuJournal(
        elements=[_cacher(ligne, reserves) for ligne in await _decrire(session, lues, phrases)],
        suite=lues[-1].id if len(traces) > nombre else None,
    )


async def lister_les_personnes(
    session: AsyncSession, recherche: str, page: int
) -> PersonnesDuJournal:
    """Liste les personnes à choisir dans le filtre, même celles qui ne peuvent plus entrer.

    Args:
        session: Session de la base.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents. Vide : toutes.
        page: Numéro de la page, à partir de 1.

    Returns:
        La page, par ordre alphabétique.
    """
    voulus = sa.select(Compte).where(contient(recherche, sans_accent(Compte.nom, Compte.email)))
    voulus = voulus.order_by(sa.func.lower(Compte.nom), Compte.email)
    total, comptes = await lire_page(session, voulus, PAR_PAGE, page)
    return PersonnesDuJournal(
        total=total,
        pages=compter_les_pages(total, PAR_PAGE),
        elements=[
            PersonneDuJournal(id=compte.id, nom=compte.nom or compte.email, email=compte.email)
            for compte in comptes
        ],
    )


def _choisir(filtre: Filtre) -> sa.Select[Trace]:
    """Traduit un filtre en requête.

    Args:
        filtre: Ce que la personne veut voir.

    Returns:
        La requête, sans ordre ni limite.
    """
    voulues = sa.select(Trace)
    if filtre.personne is not None:
        voulues = voulues.where(Trace.auteur == filtre.personne)
    if filtre.sources:
        voulues = voulues.where(Trace.source.in_(filtre.sources))
    if filtre.geste is not None:
        voulues = voulues.where(Trace.geste == filtre.geste.value)
    if filtre.depuis is not None:
        voulues = voulues.where(Trace.le >= filtre.depuis)
    if filtre.jusqu_a is not None:
        voulues = voulues.where(Trace.le < filtre.jusqu_a)
    if filtre.element is not None:
        voulues = voulues.where(Trace.element == filtre.element)
    return voulues


async def _decrire(
    session: AsyncSession, traces: Sequence[Trace], phrases: Mapping[str, str]
) -> list[LigneDuJournal]:
    """Met des lignes dans la forme du contrat, avec les noms de ce qu'elles désignent.

    Args:
        session: Session de la base.
        traces: Les lignes. Toute une page à la fois : les noms viennent de quelques requêtes.
        phrases: Ce que chaque droit permet, par nom de droit.

    Returns:
        Les lignes, dans le même ordre.
    """
    if not traces:
        return []
    suivies = await tables_suivies(session)
    qui = await _nommer_des_comptes(
        session,
        {
            id
            for trace in traces
            for id in (trace.auteur, trace.element if trace.source == COMPTES else None)
            if id is not None
        },
    )
    designes = {trace.id: _designer(trace, suivies.get(trace.source)) for trace in traces}
    fiches = {trace.id: _fiche(trace, suivies.get(trace.source)) for trace in traces}
    groupes = {trace.id: groupe for trace in traces if (groupe := _groupe_nomme(trace)) is not None}
    vivants = {
        trace.id: vivant
        for trace in traces
        if (vivant := _nom_a_relire(trace, suivies.get(trace.source))) is not None
    }
    noms = await _nommer(
        session,
        {
            *vivants.values(),
            *(d for groupe in designes.values() for d in groupe),
            *(f for f in fiches.values() if f),
            *groupes.values(),
        },
        suivies,
    )
    du_jour: dict[UUID, str] = {}
    if groupes:
        lus = await session.execute(_NOMS_DU_JOUR, {"ids": [*groupes]})
        # Un rôle créé avant que sa table tienne son journal n'a que son nom d'aujourd'hui.
        du_jour = {id: nom or noms.get(groupes[id], "") for id, nom in lus}
    return [
        LigneDuJournal(
            id=trace.id,
            le=trace.le,
            auteur=None if trace.auteur is None else qui.get(trace.auteur, "Un compte disparu"),
            soi=trace.source == COMPTES
            and trace.auteur is not None
            and trace.auteur == trace.element,
            source=trace.source,
            element=trace.element,
            nom=du_jour.get(trace.id) or None
            if trace.id in groupes
            else noms.get(vivants[trace.id])
            if trace.id in vivants
            else _nom(trace, qui, phrases),
            fiche=noms.get(fiche) if (fiche := fiches[trace.id]) else None,
            source_de_la_fiche=fiche[0] if fiche else None,
            geste=GesteDuJournal(trace.geste),
            fait=trace.fait,
            avant=_en_textes(trace.avant),
            apres={
                colonne: valeur
                for colonne, valeur in _en_textes(trace.apres).items()
                # Le nom relu est déjà dit : sa clé, elle, ne dirait rien.
                if colonne != "nom" or trace.id not in vivants
            },
            caches=trace.caches or [],
            noms={
                str(d[1]): du_jour[trace.id] if d == groupes.get(trace.id) else noms[d]
                for d in designes[trace.id]
                if d in noms
            },
        )
        for trace in traces
    ]


def _cacher(ligne: LigneDuJournal, reserves: Collection[str]) -> LigneDuJournal:
    """Retire d'une ligne les valeurs que la personne ne peut pas voir.

    Args:
        ligne: La ligne, avec toutes ses valeurs.
        reserves: Champs à cacher, comme « factures.marge ».

    Returns:
        La même ligne, où ces champs sont rangés avec ceux dont la valeur est cachée. Le nom d'un
        fichier réservé n'y est pas non plus.
    """
    if _est_un_fichier_reserve(ligne, reserves):
        dits = {
            cote: {c: v for c, v in valeurs.items() if c == "champ"}
            for cote, valeurs in (("avant", ligne.avant), ("apres", ligne.apres))
        }
        return ligne.model_copy(
            # « noms » dirait celui du fichier que la ligne désigne.
            update={**dits, "nom": "fichier réservé", "caches": [], "noms": {}}
        )
    caches = {
        colonne
        for colonne in (*ligne.avant, *ligne.apres)
        if f"{ligne.source}.{colonne}" in reserves
    }
    if not caches:
        return ligne
    return ligne.model_copy(
        update={
            "avant": {c: valeur for c, valeur in ligne.avant.items() if c not in caches},
            "apres": {c: valeur for c, valeur in ligne.apres.items() if c not in caches},
            "caches": sorted({*ligne.caches, *caches}),
        }
    )


def _est_un_fichier_reserve(ligne: LigneDuJournal, reserves: Collection[str]) -> bool:
    """Dit si une ligne nomme un fichier que la personne ne peut pas voir.

    Args:
        ligne: La ligne.
        reserves: Champs à cacher.

    Returns:
        Vrai si c'est le cas, ou si on ne peut pas en être sûr : une ligne qui dit qu'un fichier est
        parti ne dit pas de quel champ.
    """
    caches = DECLARES & set(reserves)
    champ = ligne.apres.get("champ") or ligne.avant.get("champ")
    if ligne.source == LigneFichier.__tablename__:
        return champ in caches if champ else bool(caches)
    if not ligne.source.startswith(PREFIXE):
        return False
    table = ligne.source.removeprefix(PREFIXE)
    if champ:
        return f"{table}.{champ}" in caches
    return any(cache.startswith(f"{table}.") for cache in caches)


def _nom(trace: Trace, qui: Mapping[UUID, str], phrases: Mapping[str, str]) -> str | None:
    """Donne le nom de l'élément d'une ligne, tel qu'il se lit.

    Args:
        trace: La ligne.
        qui: Nom des comptes, par identifiant.
        phrases: Ce que chaque droit permet, par nom de droit.

    Returns:
        Le nom de ce jour-là. Pour une personne invitée qui n'est pas encore entrée, son nom
        d'aujourd'hui ou son adresse. None si rien ne nomme l'élément.
    """
    if trace.source == COMPTES and not trace.nom and trace.element is not None:
        return qui.get(trace.element)
    # « factures.lire » ne dit rien à personne : son droit a une phrase.
    if trace.source == DroitDuRole.__tablename__ and trace.nom is not None:
        return phrases.get(trace.nom, trace.nom)
    return trace.nom or None


def _groupe_nomme(trace: Trace) -> Designe | None:
    """Trouve le rôle ou l'équipe qu'une ligne donne à une personne, ou lui retire.

    Ou la personne qui en remplace une autre. Le journal en garde la clé : « membre » se lit, un
    identifiant non.

    Args:
        trace: La ligne.

    Returns:
        Le rôle créé par le client, ou l'équipe. None pour un rôle fourni et pour toute autre ligne.
    """
    table = _GROUPES.get(trace.source)
    id = None if table is None else identifiant(trace.nom)
    return None if table is None or id is None else (table, id)


def _nom_a_relire(trace: Trace, suivie: TableSuivie | None) -> Designe | None:
    """Trouve où lire le nom d'une ligne, quand le journal n'a gardé qu'un identifiant.

    Args:
        trace: La ligne.
        suivie: Sa table, ou None si elle n'existe plus.

    Returns:
        La ligne qui porte encore ce nom, s'il n'a pas été effacé. None si le journal a le nom.
    """
    id = identifiant(trace.nom)
    if id is None or suivie is None:
        return None
    if ailleurs := _NOMMEES_AILLEURS.get(trace.source):
        return ailleurs, id
    return (trace.source, id) if suivie.nom_personnel or suivie.selon else None


async def _nommer_des_comptes(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, str]:
    """Donne le nom de comptes, ou l'adresse de qui n'est jamais entré.

    Args:
        session: Session de la base.
        ids: Les comptes.

    Returns:
        Les noms, par identifiant. Un compte disparu n'y est pas.
    """
    lus = await session.execute(
        sa.select(Compte.id, Compte.nom, Compte.email).where(Compte.id.in_(ids))
    )
    return {id: nom or email for id, nom, email in lus}


def identifiant(valeur: object) -> UUID | None:
    """Lit un identifiant dans une valeur du journal.

    Args:
        valeur: La valeur. Une colonne a pu être un texte avant de devenir un lien, et le journal
            garde ce qu'elle contenait.

    Returns:
        L'identifiant, ou None si ce n'en est pas un.
    """
    try:
        return UUID(valeur) if isinstance(valeur, str) else None
    except ValueError:
        return None


def _designer(trace: Trace, suivie: TableSuivie | None) -> set[Designe]:
    """Trouve les éléments que les valeurs d'une ligne désignent.

    D'après les clés étrangères, et non d'après la forme des valeurs : une personne pourrait taper
    l'identifiant d'un autre élément dans un texte.

    Args:
        trace: La ligne.
        suivie: Sa table, ou None si elle n'existe plus.

    Returns:
        Les éléments.
    """
    if suivie is None:
        return set()
    liens = {**_LIENS_RETIRES.get(trace.source, {}), **suivie.liens}
    return {
        (cible, id)
        for valeurs in (trace.avant, trace.apres)
        for colonne, cible in liens.items()
        if (id := identifiant((valeurs or {}).get(colonne))) is not None
    }


def _fiche(trace: Trace, suivie: TableSuivie | None) -> Designe | None:
    """Trouve l'élément dont une ligne de détail fait partie.

    Args:
        trace: La ligne.
        suivie: Sa table, ou None si elle n'existe plus.

    Returns:
        L'élément, ou None si la ligne est l'élément lui-même.
    """
    if suivie is None or trace.element is None or suivie.element == "id":
        return None
    cible = suivie.liens.get(suivie.element)
    return None if cible is None else (cible, trace.element)


async def _nommer(
    session: AsyncSession, designes: Iterable[Designe], suivies: Mapping[str, TableSuivie]
) -> dict[Designe, str]:
    """Donne le nom d'éléments, même effacés depuis.

    Args:
        session: Session de la base.
        designes: Les éléments.
        suivies: Les tables qui tiennent leur journal, par nom.

    Returns:
        Les noms. Un élément dont on ne sait rien n'y est pas.
    """
    par_table: dict[str, set[UUID]] = {}
    for table, id in designes:
        par_table.setdefault(table, set()).add(id)
    noms: dict[Designe, str] = {}
    for table, ids in par_table.items():
        lus = await session.execute(_NOMS_DU_JOURNAL, {"source": table, "ids": [*ids]})
        # Un nom personnel n'est pas dans le journal : l'identifiant y est à sa place.
        noms |= {(table, id): nom for id, nom in lus if nom and nom != str(id)}
        inconnus = [id for id in ids if (table, id) not in noms]
        suivie = suivies.get(table)
        if not inconnus or suivie is None:
            continue
        if table == COMPTES:
            lus = await _nommer_des_comptes(session, inconnus)
            noms |= {(table, id): nom for id, nom in lus.items()}
            continue
        # Ajoutés avant que la table tienne son journal, et jamais changés depuis. Ou leur nom est
        # personnel, et seule leur fiche le dit.
        colonne, source = citer(suivie.nom), citer(table)
        requete = sa.text(
            f"select id, {colonne}::text from {source} where id = any(cast(:ids as uuid[]))"  # noqa: S608
        )
        # Le journal montre à qui le lit ce que chacun a fait, sans limite : un nom qu'il ne garde
        # pas se lit donc de même.
        async with ouvrir_la_corbeille(session), sans_limite(session):
            lus = (await session.execute(requete, {"ids": inconnus})).all()
        noms |= {(table, id): nom for id, nom in lus if nom}
    return noms


def _en_textes(valeurs: Mapping[str, Any] | None) -> dict[str, str]:
    """Écrit des valeurs du journal en textes, sans rien perdre d'un nombre.

    Args:
        valeurs: Les valeurs, par colonne.

    Returns:
        Les textes, par colonne.
    """
    return {colonne: _en_texte(valeur) for colonne, valeur in (valeurs or {}).items()}


def _en_texte(valeur: object) -> str:
    """Écrit une valeur du journal en texte.

    Args:
        valeur: La valeur.

    Returns:
        Le texte. « true » ou « false » pour un oui ou un non.
    """
    if isinstance(valeur, str):
        return valeur
    if isinstance(valeur, Decimal):
        return format(valeur, "f")
    return json.dumps(valeur, ensure_ascii=False, default=str)
