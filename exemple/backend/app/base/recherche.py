"""Recherche dans des textes, sans tenir compte des accents ni des majuscules.

« therese » trouve « Thérèse ». Tous les mots tapés doivent s'y trouver, dans n'importe quel ordre.
"""

import sqlalchemy as sa
from sqlalchemy.orm import InstrumentedAttribute

type Texte = sa.ColumnElement[str] | InstrumentedAttribute[str] | InstrumentedAttribute[str | None]
"""Un champ de texte d'un modèle, ou ce que rend « sans_accent »."""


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
