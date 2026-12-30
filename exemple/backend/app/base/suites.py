"""Dates qui se suivent : à l'hôtel, un départ vient toujours après l'arrivée.

« metier.py » contrôle déjà la saisie, avec une phrase qui montre l'autre date. La base tient la
même règle pour ce qu'il ne voit pas : un script, ou une date réservée que la personne n'a pas pu
envoyer. Ce fichier transforme alors son refus en une phrase, qui ne montre pas l'autre date.

Example:
    La migration crée la règle, et le modèle nomme le champ. « suit » s'importe sous le nom
    « _suit » : une colonne « suit » cacherait sinon la fonction::

        sa.CheckConstraint('"depart" > "arrivee"', name="depart_apres")

        depart: Mapped[datetime.date] = mapped_column(info=_suit("arrivee"))
"""

from sqlalchemy.exc import SQLAlchemyError

from app.base.modeles import Modele
from app.saisie import SaisieRefuseeError

_SUIVIE = "kora.suivie"
"""Clé où une colonne garde le nom de celle qu'elle suit."""

_MONTREE = "kora.montree"
"""Clé où une colonne dit que le refus se montre sous l'autre champ."""

_CONTROLE = "23514"
"""Code de PostgreSQL pour une ligne qu'une règle « check » refuse."""

TROP_TOT = "Cette date vient trop tôt : elle suit une autre date, que vous ne voyez peut-être pas."
"""Phrase montrée sous le champ. Elle ne dit pas l'autre date : elle peut être réservée."""

TROP_TARD = "Cette date vient trop tard : une autre la suit, que vous ne voyez peut-être pas."
"""La même chose, sous le champ suivi."""


def suit(autre: str, *, sous_l_autre: bool = False) -> dict[str, object]:
    """Dit qu'une colonne garde une date qui en suit une autre, pour « info ».

    Ne crée pas la règle : c'est une contrainte « <champ>_apres », dans une migration.

    Args:
        autre: Nom de la colonne suivie.
        sous_l_autre: Vrai si le refus se montre sous l'autre champ. C'est le cas quand celui-ci
            est réservé, et pas l'autre : la page n'a sinon rien sous quoi l'écrire.

    Returns:
        Ce que « mapped_column » garde avec la colonne.
    """
    return {_SUIVIE: autre, _MONTREE: sous_l_autre}


def refus_de_la_suite(erreur: SQLAlchemyError) -> SaisieRefuseeError | None:
    """Reconnaît le refus d'une contrainte « <champ>_apres ».

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, sous un champ que la personne remplit, ou None si l'erreur dit autre chose : une
        règle écrite sans « suit » dans le modèle reste une erreur du code.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != _CONTROLE:
        return None
    table = Modele.metadata.tables.get(str(getattr(origine, "table_name", "")))
    regle = getattr(origine, "constraint_name", None)
    for colonne in table.columns if table is not None else ():
        if _SUIVIE in colonne.info and f"{colonne.name}_apres" == regle:
            if colonne.info[_MONTREE]:
                return SaisieRefuseeError({colonne.info[_SUIVIE]: TROP_TARD})
            return SaisieRefuseeError({colonne.name: TROP_TOT})
    return None
