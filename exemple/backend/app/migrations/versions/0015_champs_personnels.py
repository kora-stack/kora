"""Champs personnels : le journal ne garde pas leur valeur, ni le nom recopié ailleurs."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import (
    cacher_le_nom_selon,
    ne_plus_cacher_le_nom_selon,
    refaire_la_fonction_du_journal,
)
from app.circuits.tables import refaire_les_gardes
from app.fichiers.tables import PREFIXE

revision = "0015"
down_revision = "0014"

COPIES = {"fichiers_joints": "champ", "demandes_de_validation": "module"}
"""Tables du socle qui recopient des noms, et la colonne qui dit d'où ils viennent."""

_TABLES_DE_FICHIERS = sa.text("""
    select c.relname::text from pg_trigger t join pg_class c on c.oid = t.tgrelid
    where t.tgname = 'kora_journaliser' and c.relnamespace = 'public'::regnamespace
        and starts_with(c.relname, :debut) and 3 = (
            select count(*) from pg_attribute a where a.attrelid = c.oid and not a.attisdropped
                and a.attname in ('element_id', 'champ', 'fichier_id')
        )
    order by 1
""")


def upgrade() -> None:
    """Refait la fonction du journal, et règle les tables qui recopient des noms."""
    refaire_la_fonction_du_journal()
    refaire_les_gardes()
    for table, colonne in COPIES.items():
        cacher_le_nom_selon(table, colonne)
    # Celles des modules créés avant cette version.
    for table in _tables_de_fichiers():
        cacher_le_nom_selon(table, "champ", de=table.removeprefix(PREFIXE))


def downgrade() -> None:
    """Rend au journal tous les noms. Les fonctions restent : elles savent aussi faire sans."""
    for table in (*COPIES, *_tables_de_fichiers()):
        ne_plus_cacher_le_nom_selon(table)


def _tables_de_fichiers() -> list[str]:
    """Trouve les tables de fichiers des modules.

    Leur nom ne suffit pas : un module d'avant les fichiers joints peut s'appeler
    « fichiers-de-paie », et tenir son journal autrement.

    Returns:
        Leurs noms.
    """
    return [*op.get_bind().scalars(_TABLES_DE_FICHIERS, {"debut": PREFIXE})]
