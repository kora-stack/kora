"""Recherche dans des textes, sans tenir compte des accents ni des majuscules.

« therese » trouve « Thérèse ». Tous les mots tapés doivent s'y trouver, dans n'importe quel ordre.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

RESERVES = "kora_reserves"
"""Où la session garde, dans son « info », le droit de chaque champ réservé, comme
« factures.avis »."""

type Texte = sa.ColumnElement[str] | InstrumentedAttribute[str] | InstrumentedAttribute[str | None]
"""Un champ de texte d'un modèle, ou ce que rend « sans_accent »."""


@dataclass(frozen=True, slots=True)
class Trouve:
    """Un élément trouvé par la recherche rapide, celle de Ctrl+K.

    Attributes:
        id: Son identifiant.
        nom: Ce qui le nomme, sur une ligne.
        detail: De quoi distinguer deux éléments de même nom, comme une ville.
    """

    id: UUID
    nom: str
    detail: str | None = None


type Chercher = Callable[[AsyncSession, str, int], Awaitable[Sequence[Trouve]]]
"""« chercher » d'un module : reçoit la session, les mots tapés et le nombre d'éléments voulus."""


def contient(recherche: str, texte: Texte) -> sa.ColumnElement[bool]:
    """Écrit la condition qui ne garde que les lignes trouvées.

    Args:
        recherche: Ce que la personne a tapé. Vide, toutes les lignes sont gardées. Aucun de ses
            signes n'a de sens à part, comme « % ».
        texte: Où chercher : « kora_recherche » d'un modèle qui hérite de « Cherchable », ou ce que
            rend « sans_accent ».

    Returns:
        La condition, à donner à « where ».

    Example:
        ::

            sa.select(Facture).where(contient(recherche, Facture.kora_recherche))
    """
    # Chaque mot dans son « select » : sans lui, PostgreSQL retirerait ses accents à nouveau pour
    # chaque ligne, dès la sixième recherche d'une même connexion. Ce serait dix fois plus lent.
    mots = (
        sa.select(sa.func.public.kora_sans_accent(mot, type_=sa.Text)).scalar_subquery()
        for mot in dict.fromkeys(recherche.split())
    )
    return sa.and_(sa.true(), *(sa.func.strpos(texte, mot) > 0 for mot in mots))


def sans_accent(*textes: Texte) -> sa.ColumnElement[str]:
    """Retire accents et majuscules pendant la recherche, pour une petite table sans colonne à part.

    Sur 100 000 lignes, cela prend des secondes : préférez « app.base.tables.chercher_dans ».

    Args:
        *textes: Champs où chercher.

    Returns:
        Leur texte, à donner à « contient ».

    Example:
        ::

            sa.select(Compte).where(contient("kone", sans_accent(Compte.nom, Compte.email)))
    """
    # Un retour à la ligne entre deux champs : un mot ne peut pas être à cheval sur les deux.
    return sa.func.public.kora_sans_accent(sa.func.concat_ws("\n", *textes), type_=sa.Text)


async def trouver(
    session: AsyncSession,
    recherche: str,
    nombre: int,
    *,
    nom: InstrumentedAttribute[str],
    detail: InstrumentedAttribute[str] | InstrumentedAttribute[str | None] | None = None,
) -> list[Trouve]:
    """Trouve les premiers éléments d'une table, pour la recherche rapide.

    Ceux dont le nom contient les mots viennent d'abord, puis ceux où les mots sont ailleurs. Dans
    chaque groupe, le dernier ajouté est le premier.

    Args:
        session: Session de la base.
        recherche: Mots à trouver.
        nombre: Nombre d'éléments, au plus.
        nom: Champ qui nomme un élément. Son modèle hérite de « Cherchable », et sa migration le
            donne en premier à « chercher_dans ».
        detail: Champ qui distingue deux éléments de même nom. Réservé à un droit, il n'est montré à
            personne.

    Returns:
        Les éléments.

    Example:
        ::

            await trouver(session, "kone", 3, nom=Client.nom, detail=Client.ville)
    """
    table = nom.class_
    # La colonne garde un champ par ligne. La première est le nom, déjà sans accents : les retirer
    # à nouveau, pour chaque élément trouvé, prendrait des secondes sur une grande table.
    nom_cherche = sa.func.split_part(table.kora_recherche, "\n", 1, type_=sa.Text)
    if detail is not None and f"{table.__tablename__}.{detail.key}" in session.info[RESERVES]:
        # Réservé après coup, il est peut-être encore donné ici : cet oubli ne se verrait pas.
        detail = None
    voulus = (
        sa.select(table.id, nom, detail if detail is not None else sa.null())
        .where(contient(recherche, table.kora_recherche))
        .order_by(contient(recherche, nom_cherche).desc(), table.id.desc())
        .limit(nombre)
    )
    return [Trouve(*ligne) for ligne in await session.execute(voulus)]
