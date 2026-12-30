"""Liens entre modules : une facture désigne son client.

La base garde l'identifiant du client, avec une clé étrangère qui contient « tenant_id » : une
facture ne peut pas désigner celui d'une autre entreprise. La page, elle, montre un nom.

Un module ne lit jamais la table d'un autre. Il passe par les deux fonctions de son
« public.py » : « trouver », qui dit si l'élément existe, et « nommer », qui donne les noms de
toute une page en une requête.

Example:
    Le « depot.py » des factures::

        LIENS = {"client": Lien(public_clients.trouver, public_clients.nommer, "clients.lire")}

        await verifier(session, peut, LIENS, saisie)
        noms = await lire_les_noms(session, LIENS, lignes)
"""

from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.base.corbeille import ouvrir_la_corbeille
from app.base.modeles import DuClient, Jetable
from app.base.recherche import sans_accent
from app.base.tables import NOMMER
from app.saisie import SaisieRefuseeError

type Trouver = Callable[[AsyncSession, UUID], Awaitable[object | None]]
"""« trouver » d'un module : un de ses éléments, ou None."""

type Nommer = Callable[[AsyncSession, Collection[UUID]], Awaitable[Mapping[UUID, str]]]
"""« nommer » d'un module : les noms de ses éléments, par identifiant."""

type Designer = Callable[[AsyncSession, Collection[str]], Awaitable[Mapping[str, Sequence[UUID]]]]
"""« designer » d'un module : les éléments qui portent chaque nom. C'est l'inverse de « nommer »."""

ABSENT = "Cet élément n'existe pas, ou plus. Choisissez-en un autre."
HOMONYMES = (
    "{nombre} éléments s'appellent « {nom} », et rien ne dit lequel. "
    "Donnez-leur des noms différents, ou ajoutez cette ligne à la page."
)
NON_VISIBLE = "(non visible)"
"""Montré à la place du nom d'un élément hors de la portée de la personne (app/base/portees.py)."""
_NOMMER = sa.text("select set_config(:reglage, :valeur, true)").bindparams(reglage=NOMMER)

INTERDIT = "Vous n'avez pas le droit de voir ces éléments : vous ne pouvez pas en choisir un."


@dataclass(frozen=True, slots=True)
class Lien:
    """Un champ qui désigne un élément d'un autre module, ou du même.

    Attributes:
        trouver: « trouver » du « public.py » de l'autre module. Rend None si l'élément n'existe
            pas chez ce client, ou s'il est dans la corbeille.
        nommer: « nommer » du même fichier.
        droit: Droit qu'il faut avoir pour en choisir un, comme « clients.lire ».
        designer: « designer » du même fichier, pour importer un fichier Excel qui écrit des noms.
            None si l'autre module n'en a pas.
        absent: Phrase d'un élément qui ne peut pas être choisi.
        homonymes: Phrase d'un import qui écrit un nom porté par plusieurs éléments. « {nombre} » et
            « {nom} » y sont remplacés.
        soi: Vrai s'il désigne un élément du même module, comme le responsable d'un salarié : un
            fichier Excel peut alors donner les deux (app/base/boucles.py).
    """

    trouver: Trouver
    nommer: Nommer
    droit: str
    designer: Designer | None = None
    absent: str = ABSENT
    homonymes: str = HOMONYMES
    soi: bool = False


async def nommer(
    session: AsyncSession,
    table: type[Jetable],
    nom: InstrumentedAttribute[str],
    ids: Collection[UUID],
    marque: str,
) -> dict[UUID, str]:
    """Donne le nom d'éléments d'une table, y compris ceux de la corbeille.

    La facture d'un client supprimé garde ainsi son client : la page montre « Kouassi
    (supprimé) ».

    Args:
        session: Session de la base.
        table: Modèle de la table.
        nom: Colonne qui nomme un élément.
        ids: Identifiants des éléments.
        marque: Ajoutée au nom d'un élément de la corbeille, comme « supprimé ».

    Returns:
        Les noms, par identifiant. Un élément qui n'existe pas chez ce client n'y est pas.
    """
    voulus = set(ids)
    if not voulus:
        return {}
    lecture = sa.select(table.id, nom.label("nom"))
    lus = await session.execute(lecture.where(table.id.in_(voulus)))
    noms: dict[UUID, str] = {ligne.id: ligne.nom for ligne in lus}
    # La corbeille s'ouvre seulement s'il en manque : le cas ordinaire tient en une requête.
    if perdus := voulus - noms.keys():
        async with ouvrir_la_corbeille(session):
            # Un nom, et rien d'autre : la portée du droit de supprimer n'y change rien.
            await session.execute(_NOMMER, {"valeur": "oui"})
            lus = await session.execute(lecture.where(table.id.in_(perdus)))
            noms |= {ligne.id: f"{ligne.nom} ({marque})" for ligne in lus}
            await session.execute(_NOMMER, {"valeur": ""})
    return noms


async def designer(
    session: AsyncSession,
    table: type[DuClient],
    nom: InstrumentedAttribute[str],
    noms: Collection[str],
    parmi: sa.ColumnElement[bool] | None = None,
) -> dict[str, list[UUID]]:
    """Trouve les éléments qui portent des noms écrits par une personne.

    Accents et majuscules ne comptent pas, sauf si un seul élément porte le nom exact. Rien n'est
    choisi à la place de la personne : deux éléments de même nom sont rendus tous les deux.

    Args:
        session: Session de la base.
        table: Modèle de la table.
        nom: Colonne qui nomme un élément.
        noms: Les noms écrits.
        parmi: Condition que les éléments remplissent aussi. None : aucune.

    Returns:
        Les éléments de chaque nom. Un nom que personne ne porte, ou dont l'élément est dans la
        corbeille ou hors de la portée de la personne, n'y est pas.
    """
    if not noms:
        return {}
    ecrits = sa.func.unnest(sa.bindparam("noms", sorted(set(noms)), sa.ARRAY(sa.Text)))
    mots = sa.select(ecrits.column_valued("mot")).subquery()
    cherches = sa.select(mots.c.mot, sans_accent(mots.c.mot).label("cle")).cte("cherches")
    # Calculée une fois par ligne, et non une fois par ligne et par nom.
    portes = (
        sa.select(table.id, nom.label("nom"), sans_accent(nom).label("cle"))
        .where(sa.true() if parmi is None else parmi)
        .cte("portes")
    )
    lus = await session.execute(
        sa.select(cherches.c.mot, portes.c.id, portes.c.nom)
        .join(portes, portes.c.cle == cherches.c.cle)
        .order_by(portes.c.id)
    )
    trouves: dict[str, list[tuple[UUID, bool]]] = {}
    for ligne in lus:
        trouves.setdefault(ligne.mot, []).append((ligne.id, ligne.nom == ligne.mot))
    return {
        mot: exacts
        if len(exacts := [id for id, exact in portees if exact]) == 1
        else [id for id, _ in portees]
        for mot, portees in trouves.items()
    }


async def verifier(
    session: AsyncSession,
    peut: Callable[[str], bool],
    liens: Mapping[str, Lien],
    saisie: BaseModel,
    avant: Mapping[Any, UUID | None] | None = None,
) -> None:
    """Refuse une saisie qui désigne un élément absent, supprimé, ou que la personne ne peut voir.

    La base refuserait elle-même l'élément d'un autre client, mais par une panne que rien
    n'explique. Un lien qui ne change pas est toujours permis : la facture d'un client supprimé
    depuis doit pouvoir être corrigée.

    Args:
        session: Session de la base.
        peut: Dit si la personne a un droit (app.comptes.acces.Peut).
        liens: Les champs qui sont des liens, par nom.
        saisie: Ce que la personne envoie.
        avant: Valeur enregistrée de ces champs, par nom. None pour un ajout.

    Raises:
        SaisieRefuseeError: Un lien au moins ne convient pas. Elle nomme chaque champ.
    """
    refus: dict[str, str] = {}
    for champ, lien in liens.items():
        id: UUID | None = getattr(saisie, champ)
        if id is None or (avant is not None and avant[champ] == id):
            continue
        if not peut(lien.droit):
            refus[champ] = INTERDIT
        elif await lien.trouver(session, id) is None:
            refus[champ] = lien.absent
    if refus:
        raise SaisieRefuseeError(refus)


async def lire_les_noms(
    session: AsyncSession, liens: Mapping[str, Lien], lignes: Sequence[object]
) -> list[dict[str, str | None]]:
    """Donne le nom de ce que chaque ligne désigne.

    À appeler une fois pour toute une page : il y a une requête par module désigné, quel que
    soit le nombre de lignes.

    Args:
        session: Session de la base.
        liens: Les champs qui sont des liens, par nom.
        lignes: Les lignes, qui ont toutes ces champs.

    Returns:
        Pour chaque ligne, dans le même ordre, le nom par champ, ou None si le champ est vide. Un
        élément hors de la portée de la personne est dit, sans son nom. Le droit de voir l'autre
        module, lui, n'est pas demandé : qui voit une facture voit le nom de son client.
    """
    ids: dict[Nommer, set[UUID]] = {}
    for champ, lien in liens.items():
        valeurs: set[UUID | None] = {getattr(ligne, champ) for ligne in lignes}
        ids.setdefault(lien.nommer, set()).update(id for id in valeurs if id is not None)
    noms = {nommer: await nommer(session, voulus) for nommer, voulus in ids.items()}
    return [
        {
            champ: None
            if (id := getattr(ligne, champ)) is None
            else noms[lien.nommer].get(id, NON_VISIBLE)
            for champ, lien in liens.items()
        }
        for ligne in lignes
    ]
