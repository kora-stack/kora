"""Renommer la colonne d'un module, avec tout ce que la base sait d'elle.

« alter table … rename » suffit à PostgreSQL, mais pas à Kora : la contrainte d'une liste de choix,
le minimum et le maximum, le champ réservé, la valeur unique, le numéro donné tout seul, le journal
d'audit et le circuit de validation gardent son nom, écrit en toutes lettres. Un champ personnel
renommé seul entrerait en clair dans le journal.

« kora schema appliquer » écrit la migration qui appelle cette fonction.
"""

from typing import Final

import sqlalchemy as sa
from alembic import op

from app.base.audit import renommer_au_journal
from app.base.boucles import renommer_dans_les_boucles
from app.base.numeros import renommer_le_numero
from app.base.periodes import renommer_dans_les_periodes
from app.base.tables import (
    RECHERCHE,
    citer,
    index_unique,
    ne_plus_reserver,
    reserver,
    texte_sql,
)

DU_SOCLE: Final = frozenset(
    {
        "id",
        "tenant_id",
        "ajoute_le",
        "ajoute_par",
        "modifie_le",
        "modifie_par",
        "supprime_le",
        "supprime_par",
        "version",
        "rang",
        "element_id",
        RECHERCHE,
    }
)
"""Colonnes que Kora crée lui-même : son code les nomme."""

_ARGUMENTS = sa.text("""
    select tgargs from pg_trigger where tgrelid = to_regclass(:table) and tgname = :nom
""")

_CONTRAINTE = sa.text("""
    select exists (
        select from pg_constraint
        where conrelid = to_regclass(:table) and conname = :nom and contype = 'c'
    )
""")

_UNIQUES = sa.text("""
    select c.relname::text as regle, colonnes.noms
    from pg_index i
    join pg_class c on c.oid = i.indexrelid
    cross join lateral (
        select array_agg(distinct a.attname::text) as noms
        from pg_depend d
        join pg_attribute a on a.attrelid = d.refobjid and a.attnum = d.refobjsubid
        where d.classid = 'pg_class'::regclass and d.objid = i.indexrelid
            and d.refclassid = 'pg_class'::regclass and d.refobjid = i.indrelid
            and a.attname not in ('tenant_id', 'supprime_le')
    ) colonnes
    where i.indrelid = to_regclass(:table) and i.indisunique and :colonne = any(colonnes.noms)
""")
"""Règles d'unicité où entre une colonne, et leurs colonnes. PostgreSQL sait de quoi dépend un
index, même par un calcul comme « lower(code) »."""


def renommer_une_colonne(table: str, ancien: str, nouveau: str) -> None:
    """Renomme une colonne, et la suit partout où la base garde son nom.

    À appeler dans une migration. Les données ne bougent pas : c'est immédiat, même sur une grande
    table. Suivent aussi la liste de ses valeurs permises, son minimum et son maximum, la règle qui
    la rend unique, celle de ses périodes, sa suite de numéros, sa place dans la recherche, le droit
    qui la réserve, ce que le journal d'audit en cache, et sa place dans un circuit de validation.
    Un lien et son index n'ont besoin de rien.

    Deux choses gardent l'ancien nom. Le droit d'un champ réservé, comme « factures.marge », car
    les rôles des clients le désignent. Et ce que le journal d'audit a déjà écrit : il ne se
    réécrit jamais.

    Un champ de fichiers n'est pas une colonne : son nom est rangé avec chaque fichier. Il ne se
    renomme pas ainsi.

    Args:
        table: Nom de la table.
        ancien: Nom de la colonne.
        nouveau: Celui qu'elle reçoit.

    Raises:
        ValueError: La table n'a pas cette colonne, ou en a déjà une du nouveau nom. Ou l'un des
            deux est le nom d'une colonne tenue par Kora.

    Example:
        ::

            def upgrade() -> None:
                renommer_une_colonne("consultations", "motif", "raison")


            def downgrade() -> None:
                renommer_une_colonne("consultations", "raison", "motif")
    """
    for nom in (ancien, nouveau):
        if nom in DU_SOCLE:
            raise ValueError(f"« {nom} » est une colonne tenue par Kora : elle garde son nom")
    connexion = op.get_bind()
    colonnes = {colonne["name"] for colonne in sa.inspect(connexion).get_columns(table)}
    if ancien not in colonnes:
        raise ValueError(f"la table « {table} » n'a pas de colonne « {ancien} »")
    if nouveau in colonnes:
        raise ValueError(f"la table « {table} » a déjà une colonne « {nouveau} »")

    op.alter_column(table, ancien, new_column_name=nouveau)
    # Celle d'une liste de choix, celle d'un minimum et d'un maximum, puis celle d'une date qui en
    # suit une autre. Celle-ci nomme aussi l'autre colonne : PostgreSQL y suit seul son nouveau nom.
    for regle in ("connu", "bornes", "apres"):
        if connexion.scalar(_CONTRAINTE, {"table": citer(table), "nom": f"{ancien}_{regle}"}):
            op.execute(
                f"alter table {citer(table)} rename constraint {citer(f'{ancien}_{regle}')}"
                f" to {citer(f'{nouveau}_{regle}')}"
            )
    _suivre_les_uniques(table, ancien, nouveau)
    renommer_dans_les_periodes(table, ancien, nouveau)
    renommer_dans_les_boucles(table, ancien, nouveau)
    if reserve := _arguments(table, f"kora_reserver_{ancien}"):
        ne_plus_reserver(table, ancien)
        reserver(table, nouveau, droit=reserve[0])
    if numero := _arguments(table, f"kora_numeroter_{ancien}"):
        renommer_le_numero(table, ancien, nouveau, numero[1])
    renommer_au_journal(table, ancien, nouveau)
    _suivre_dans_le_circuit(table, ancien, nouveau)


def _suivre_les_uniques(table: str, ancien: str, nouveau: str) -> None:
    """Garde leur nom aux règles qui la rendent unique, seule ou avec d'autres colonnes.

    Le refus de la base les nomme : l'application y retrouve le champ (app/base/unicite.py).

    Args:
        table: Nom de la table, où la colonne a déjà son nouveau nom.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
    """
    regles = op.get_bind().execute(_UNIQUES, {"table": citer(table), "colonne": nouveau})
    for regle, colonnes in regles.all():
        avant = index_unique(table, *(ancien if c == nouveau else c for c in colonnes))
        # Une règle écrite à la main garde le nom qu'on lui a donné.
        if regle == avant:
            apres = index_unique(table, *colonnes)
            op.execute(f"alter index {citer(avant)} rename to {citer(apres)}")


def _arguments(table: str, declencheur: str) -> list[str]:
    """Lit ce qu'une migration a donné à un déclencheur.

    Args:
        table: Nom de la table.
        declencheur: Nom du déclencheur.

    Returns:
        Ses arguments, ou une liste vide si la table ne l'a pas.
    """
    brut = op.get_bind().scalar(_ARGUMENTS, {"table": citer(table), "nom": declencheur})
    # PostgreSQL finit chaque argument par un octet nul.
    return [] if brut is None else bytes(brut).decode().split("\0")[:-1]


def _suivre_dans_le_circuit(table: str, ancien: str, nouveau: str) -> None:
    """Garde au circuit de validation les colonnes qu'il connaît par leur nom.

    Un module qui suit un circuit nomme celles qui changent encore une fois l'élément validé. Une
    table de détail nomme celle qui désigne l'élément.

    Le déclencheur est refait tel quel, sans passer par « app.circuits » : ce dossier n'en dépend
    pas.

    Args:
        table: Nom de la table.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
    """
    arguments = _arguments(table, "kora_circuit")
    if not arguments:
        return
    connexion = op.get_bind()
    source, noms = arguments
    # Le nom d'une colonne ne commence pas par une accolade, une liste de PostgreSQL si.
    if noms.startswith("{"):
        libres = connexion.scalars(
            sa.text("select unnest(cast(cast(:noms as text) as text[]))"), {"noms": noms}
        )
        refaits = [nouveau if nom == ancien else nom for nom in libres]
        moments, fonction = "update or delete", "kora_circuit"
        noms = "{" + ",".join(citer(nom) for nom in refaits) + "}"
    elif noms == ancien:
        moments, fonction = "insert or update or delete", "kora_circuit_du_detail"
        noms = nouveau
    else:
        return
    op.execute(
        f"create or replace trigger kora_circuit before {moments} on {citer(table)} "
        f"for each row execute function public.{fonction}({texte_sql(source)}, {texte_sql(noms)})"
    )
