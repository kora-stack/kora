"""Valeurs uniques : deux livres d'une même bibliothèque n'ont jamais le même code.

C'est PostgreSQL qui refuse, et non une lecture faite avant d'enregistrer : deux personnes qui
enregistrent à la même seconde ne passent pas toutes les deux. Ce fichier transforme son refus en
une phrase, que la page montre sous le champ.

Un élément supprimé libère sa valeur. Majuscules et minuscules ne comptent pas : « BL-12 » et
« bl-12 » sont le même code. D'un téléphone, seuls les chiffres comptent. Deux clients de
l'application peuvent avoir le même, chacun chez soi.

Example:
    La migration crée la règle, et le modèle nomme le champ::

        rendre_unique("livres", "code")

        code: Mapped[str] = mapped_column(info=unique("Code"))

    À plusieurs colonnes, c'est la table qui le dit : une salle peut revenir, une heure aussi, mais
    pas les deux ensemble::

        rendre_unique("seances", "salle", "debut")

        __table_args__ = ensembles(Ensemble(("salle", "debut"), "Cette salle est déjà prise."))
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.modeles import Modele
from app.base.portees import sans_limite
from app.base.tables import index_unique

_LIBELLE = "kora.unique"
"""Clé où une colonne garde le nom de son champ."""

_CHIFFRES = "kora.chiffres"
"""Clé où une colonne dit que seuls ses chiffres comptent."""

_ENSEMBLES = "kora.ensembles"
"""Clé où une table garde ses « Ensemble »."""

_DOUBLON = "23505"
"""Code de PostgreSQL pour une valeur déjà prise."""

PRIS = "Un autre élément a déjà cette valeur."
"""Phrase montrée sous le champ. Elle ne dit pas lequel : la personne n'a peut-être pas le droit de
le voir."""


class DejaPrisError(Exception):
    """Une valeur unique appartient déjà à un autre élément du client.

    « app.erreurs » en fait une réponse 409. Levée par la session elle-même, une fois la demande
    défaite : le code d'un module n'a rien à écrire.

    Attributes:
        table: Table du champ.
        champ: Nom du champ dans le contrat.
        phrase: Ce que la page montre sous le champ.
    """

    def __init__(self, table: str, champ: str, detail: str, phrase: str) -> None:
        """Prépare le refus.

        Args:
            table: Table du champ.
            champ: Nom du champ dans le contrat.
            detail: Ce que dit l'erreur hors de la page du champ : elle le nomme.
            phrase: Ce que la page montre sous le champ.
        """
        super().__init__(detail)
        self.table = table
        self.champ = champ
        self.phrase = phrase


@dataclass(frozen=True, slots=True)
class Ensemble:
    """Des champs dont les valeurs ne reviennent jamais toutes ensemble.

    Ne crée pas la règle : c'est « rendre_unique », dans une migration (app/base/tables.py).

    Attributes:
        champs: Leurs noms. La phrase se montre sous le dernier.
        phrase: Ce qu'elle dit. Pas quel élément les a déjà : la personne n'a peut-être pas le droit
            de le voir.
        chiffres: Parmi eux, les téléphones, comme dans « rendre_unique ».
    """

    champs: tuple[str, ...]
    phrase: str
    chiffres: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Occupation:
    """Ce qu'une valeur vaut aux yeux de la règle.

    Attributes:
        cle: Ce que la base compare. Deux valeurs de même clé ne vont pas ensemble.
        prise: Vrai si un élément enregistré l'a déjà.
    """

    cle: str
    prise: bool


def unique(libelle: str, *, chiffres: bool = False) -> dict[str, object]:
    """Dit qu'une colonne ne reçoit jamais deux fois la même valeur, pour « info ».

    Ne crée pas la règle : c'est « rendre_unique », dans une migration (app/base/tables.py).

    Args:
        libelle: Nom du champ à l'écran, pour le dire à la personne.
        chiffres: Vrai pour un téléphone, comme dans « rendre_unique » : seuls ses chiffres
            comptent.

    Returns:
        Ce que « mapped_column » garde avec la colonne.

    Example:
        ::

            code: Mapped[str] = mapped_column(info=unique("Code"))
    """
    return {_LIBELLE: libelle, _CHIFFRES: chiffres}


def ensembles(*voulus: Ensemble) -> dict[str, Any]:
    """Donne à un modèle les champs qui ne reviennent jamais tous ensemble, pour « __table_args__ ».

    Args:
        *voulus: Ces champs, un « Ensemble » par règle.

    Returns:
        Ce que SQLAlchemy garde avec la table.

    Example:
        ::

            class LigneSeance(Jetable, Modele):
                __tablename__ = "seances"
                __table_args__ = ensembles(
                    Ensemble(("salle", "debut"), "Cette salle a déjà une séance à cette heure.")
                )
    """
    return {"info": {_ENSEMBLES: voulus}}


def lire_les_ensembles(modele: type[Modele]) -> tuple[Ensemble, ...]:
    """Donne les champs d'une table qui ne reviennent jamais tous ensemble.

    Args:
        modele: Modèle de la table.

    Returns:
        Un « Ensemble » par règle, dans l'ordre où le modèle les donne.
    """
    return _ensembles_de(cast("sa.Table", modele.__table__))


def _ensembles_de(table: sa.Table) -> tuple[Ensemble, ...]:
    """Lit ce que « ensembles » a laissé dans une table.

    Args:
        table: La table.

    Returns:
        Un « Ensemble » par règle. Aucun pour une table qui n'en a pas.
    """
    return table.info.get(_ENSEMBLES, ())


def champs_uniques(modele: type[Modele]) -> list[str]:
    """Donne les champs d'une table qui ne reçoivent jamais deux fois la même valeur.

    Args:
        modele: Modèle de la table.

    Returns:
        Leurs noms, dans l'ordre de la table.
    """
    return [colonne.name for colonne in modele.__table__.columns if _LIBELLE in colonne.info]


def refus_de_l_unicite(erreur: SQLAlchemyError) -> DejaPrisError | None:
    """Reconnaît le refus d'une règle créée par « rendre_unique ».

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, qui nomme le champ, ou None si l'erreur dit autre chose : une règle écrite sans
        « unique » dans le modèle reste une erreur du code.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != _DOUBLON:
        return None
    table = Modele.metadata.tables.get(str(getattr(origine, "table_name", "")))
    regle = getattr(origine, "constraint_name", None)
    for colonne in table.columns if table is not None else ():
        if _LIBELLE in colonne.info and index_unique(colonne.table.name, colonne.name) == regle:
            detail = f"« {colonne.info[_LIBELLE]} » : un autre élément a déjà cette valeur."
            return DejaPrisError(colonne.table.name, colonne.name, detail, PRIS)
    for ensemble in _ensembles_de(table) if table is not None else ():
        if table is not None and index_unique(table.name, *ensemble.champs) == regle:
            return DejaPrisError(table.name, ensemble.champs[-1], ensemble.phrase, ensemble.phrase)
    return None


async def lire_les_prises(
    session: AsyncSession, modele: type[Modele], champ: str, valeurs: Collection[Any]
) -> dict[Any, Occupation]:
    """Dit quelles valeurs un champ unique ne peut plus recevoir.

    Pour prévenir avant d'enregistrer, comme au contrôle d'un fichier Excel. La base reste seule
    juge : quelqu'un peut prendre la valeur juste après. Tous les éléments du client comptent, même
    ceux que la personne ne voit pas.

    Args:
        session: Session de la base.
        modele: Modèle de la table.
        champ: Nom du champ, marqué « unique ».
        valeurs: Les valeurs à essayer.

    Returns:
        Une réponse par valeur.
    """
    telephone = modele.__table__.columns[champ].info.get(_CHIFFRES, False)
    seul = Ensemble((champ,), PRIS, frozenset({champ} if telephone else ()))
    essais = await lire_les_ensembles_pris(session, modele, seul, [(v,) for v in valeurs])
    return {valeur: prise for (valeur,), prise in essais.items()}


async def lire_les_ensembles_pris(
    session: AsyncSession,
    modele: type[Modele],
    ensemble: Ensemble,
    valeurs: Collection[tuple[Any, ...]],
) -> dict[tuple[Any, ...], Occupation]:
    """Fait comme « lire_les_prises », pour des champs qui ne reviennent pas tous ensemble.

    Args:
        session: Session de la base.
        modele: Modèle de la table.
        ensemble: Ces champs.
        valeurs: Leurs valeurs à essayer, dans l'ordre de « ensemble.champs ». Aucune n'est vide.

    Returns:
        Une réponse par groupe de valeurs.
    """
    if not valeurs:
        return {}
    ecrites = [*dict.fromkeys(valeurs)]
    colonnes = [modele.__table__.columns[champ] for champ in ensemble.champs]
    donnees = sa.func.unnest(
        *(
            sa.bindparam(f"valeurs_{n}", [e[n] for e in ecrites], sa.ARRAY(colonne.type))
            for n, colonne in enumerate(colonnes)
        )
    )
    # Le rang, et non la valeur : PostgreSQL rend « 12.50 » pour « 12.5 ».
    recues = [sa.column(f"valeur_{n}", colonne.type) for n, colonne in enumerate(colonnes)]
    essai = donnees.table_valued(*recues, with_ordinality="rang").render_derived()
    cles = [
        (_comparer(lue, chiffres=chiffres), _comparer(colonne, chiffres=chiffres))
        for n, colonne in enumerate(colonnes)
        for lue, chiffres in [(essai.c[f"valeur_{n}"], colonne.name in ensemble.chiffres)]
    ]
    prise = sa.exists().where(*(gardee == lue for lue, gardee in cles))
    cle = _reunir([lue for lue, _ in cles])
    async with sans_limite(session):
        lues = await session.execute(
            sa.select(essai.c.rang, cle.label("cle"), prise.label("prise"))
        )
        return {ecrites[rang - 1]: Occupation(lue, deja) for rang, lue, deja in lues}


def _reunir(cles: Sequence[sa.ColumnElement[Any]]) -> sa.ColumnElement[str]:
    """Écrit en un seul texte ce que la base compare de plusieurs champs.

    Args:
        cles: Ce qu'elle compare de chacun.

    Returns:
        Un texte : celui de la valeur s'il n'y en a qu'une. Sinon un tableau JSON, où les valeurs
        restent séparées : « a, b » n'y vaut pas « a », puis « b ».
    """
    if len(cles) == 1:
        return sa.cast(cles[0], sa.Text)
    return sa.cast(sa.func.jsonb_build_array(*(sa.cast(cle, sa.Text) for cle in cles)), sa.Text)


def _comparer(valeur: sa.ColumnElement[Any], *, chiffres: bool) -> sa.ColumnElement[Any]:
    """Écrit ce que la règle compare, comme « rendre_unique » dans l'index.

    Args:
        valeur: Une colonne, ou une valeur de son type.
        chiffres: Vrai si seuls ses chiffres comptent.

    Returns:
        Ses chiffres, son texte en minuscules, ou la valeur elle-même si ce n'est pas un texte.
    """
    if chiffres:
        # Écrits dans la requête, comme dans l'index : PostgreSQL ne le reconnaîtrait pas autrement.
        # Seuls les signes d'un numéro partent : « Effacé 0a1b… » reste différent d'un autre.
        return sa.func.regexp_replace(valeur, *map(sa.literal_column, ("'[ .()+-]'", "''", "'g'")))
    return sa.func.lower(valeur) if isinstance(valeur.type, sa.String) else valeur
