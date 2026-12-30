"""Recherche dans des textes, sans tenir compte des accents ni des majuscules.

« therese » trouve « Thérèse ». Tous les mots tapés doivent s'y trouver, dans n'importe quel ordre.
Un numéro de téléphone ou un code se trouve aussi sans ses espaces ni ses signes.
"""

import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Final
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.contacts import PAYS

RESERVES = "kora_reserves"
"""Où la session garde, dans son « info », le droit de chaque champ réservé, comme
« factures.avis »."""

_CHIFFRES_COLLES: Final = 6
"""Chiffres qu'il faut pour les chercher collés : « 12 03 » ne doit pas trouver « 1203 »."""

_SIGNES_COLLES: Final = 4
"""Même chose pour un code qui a des lettres et des chiffres, comme « BL-12 »."""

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
    conditions: list[sa.ColumnElement[bool]] = []
    for en_chiffres, suite in groupby(recherche.split(), key=_est_en_chiffres):
        mots = [*suite]
        trouves = sa.and_(*(_contient_un_mot(mot, texte) for mot in dict.fromkeys(mots)))
        # « 06 12 34 56 78 » : les groupes d'un numéro ne sont pas toujours ceux qui sont gardés.
        ecritures = _ecritures(" ".join(mots)) if en_chiffres and len(mots) > 1 else []
        conditions.append(sa.or_(trouves, *_contient_tel_quel(ecritures, texte)))
    return sa.and_(sa.true(), *conditions)


def _contient_un_mot(mot: str, texte: Texte) -> sa.ColumnElement[bool]:
    """Écrit la condition pour un seul mot.

    Args:
        mot: Le mot, sans espace.
        texte: Où chercher.

    Returns:
        Vrai si le texte contient le mot, ou le même sans ses signes.
    """
    # Chaque mot dans son « select » : sans lui, PostgreSQL retirerait ses accents à nouveau pour
    # chaque ligne, dès la sixième recherche d'une même connexion. Ce serait dix fois plus lent.
    prepare = sa.select(sa.func.public.kora_sans_accent(mot, type_=sa.Text)).scalar_subquery()
    ecritures = [ecriture for ecriture in _ecritures(mot) if ecriture != mot.lower()]
    return sa.or_(sa.func.strpos(texte, prepare) > 0, *_contient_tel_quel(ecritures, texte))


def _contient_tel_quel(ecritures: list[str], texte: Texte) -> list[sa.ColumnElement[bool]]:
    """Écrit une condition pour chaque écriture d'un numéro ou d'un code.

    Args:
        ecritures: Ce que rend « _ecritures ».
        texte: Où chercher.

    Returns:
        Les conditions : une seule vraie suffit.
    """
    return [sa.func.strpos(texte, ecriture) > 0 for ecriture in ecritures]


def _est_en_chiffres(mot: str) -> bool:
    """Dit si un mot peut être un morceau de numéro de téléphone.

    Args:
        mot: Le mot.

    Returns:
        Vrai pour « 07 », « +225 » ou « (0)6 », faux dès qu'il y a une lettre.
    """
    return any("0" <= signe <= "9" for signe in mot) and not any(map(str.isalpha, mot))


def _ecritures(texte: str) -> list[str]:
    """Écrit un numéro ou un code comme la base le garde, sans ses espaces ni ses signes.

    « sans_signes » de « app.base.tables.chercher_dans » garde la valeur de la même façon.

    Args:
        texte: Un ou plusieurs mots tapés.

    Returns:
        Les écritures à chercher : une seule suffit. « bl12 » pour « BL-12 ». Pour « 06 12 », ce que
        donnent les pays où le 0 disparaît après l'indicatif : « +33612 » et « +233612 ». Aucune si
        le texte est trop court, ou n'est pas fait de lettres sans accent et de chiffres.

    Example:
        ::

            _ecritures("AA-123-BB")  # ["aa123bb"]
            _ecritures("0033 6 12")  # ["+33612"]
    """
    texte = unicodedata.normalize("NFKD", texte)
    if any(not signe.isascii() and signe.isalnum() for signe in texte):
        return []
    if not _est_en_chiffres(texte):
        colle = "".join(filter(str.isalnum, texte)).lower()
        a_un_chiffre = any(map(str.isdigit, colle))
        return [colle] if a_un_chiffre and len(colle) >= _SIGNES_COLLES else []
    chiffres = "".join(filter(str.isdigit, texte.replace("(0)", "")))
    ecritures = [chiffres] if len(chiffres) >= _CHIFFRES_COLLES else []
    if chiffres.startswith("00"):
        debuts = ["+"]
        suite = chiffres[2:]
    elif chiffres.startswith("0"):
        debuts = [f"+{pays.indicatif}" for pays in PAYS.values() if pays.zero]
        suite = chiffres[1:]
    else:
        return ecritures
    # Avec le « + », le début est celui du numéro : deux chiffres suffisent, sans rien confondre.
    return [*ecritures, *(debut + suite for debut in debuts if suite)]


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
