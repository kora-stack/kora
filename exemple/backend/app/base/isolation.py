"""Contrôle de la séparation des clients dans la base.

Un oubli ici ne se voit pas à l'usage : l'application marche, et montre à un
client les données d'un autre. Le contrôle est donc fait à chaque démarrage et à
la fin de chaque migration, et il refuse au moindre doute.
"""

from collections.abc import Collection, Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection

from app.base.tables import REGLE

# Tables et vues matérialisées de l'application, avec ce qui les protège. Le
# schéma « kora » n'y est pas : l'application n'y a aucun droit. Une vue simple
# n'y est pas non plus : FORCE l'oblige à suivre la règle des tables qu'elle lit.
_TABLES = sa.text("""
    select n.nspname || '.' || c.relname as nom, c.relkind::text as genre,
           c.relrowsecurity as active, c.relforcerowsecurity as forcee,
           exists (select from pg_attribute a where a.attrelid = c.oid and a.attname = 'tenant_id'
                   and a.attnotnull and not a.attisdropped) as du_client,
           array(select coalesce(pg_get_expr(p.polqual, p.polrelid), 'aucune')
                 from pg_policy p where p.polrelid = c.oid and p.polpermissive) as lues,
           array(select pg_get_expr(p.polwithcheck, p.polrelid) from pg_policy p
                 where p.polrelid = c.oid and p.polpermissive
                 and p.polwithcheck is not null) as ecrites
    from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where c.relkind in ('r', 'p', 'm', 'f') and n.nspname not in ('kora', 'information_schema')
      and n.nspname not like 'pg\\_%'
    order by 1
""")

# Pouvoirs du compte connecté, y compris ceux d'un compte dont il est membre.
_COMPTE = sa.text("""
    select current_user as nom,
           exists (select from pg_roles r where (r.rolsuper or r.rolbypassrls)
                   and pg_has_role(current_user, r.oid, 'member')) as puissant,
           exists (select from pg_class c join pg_namespace n on n.oid = c.relnamespace
                   where n.nspname in ('public', 'kora')
                   and pg_has_role(current_user, c.relowner, 'member')) as proprietaire,
           has_schema_privilege('public', 'create') as createur,
           has_database_privilege(current_database(), 'temporary') as temporaire
""")


# Les droits que « app.base.tables.limiter » a posés sur une table : celui de lire dans sa règle,
# les deux autres dans son déclencheur, séparés par un octet nul.
_PORTEES = sa.text(r"""
    select (regexp_match(pg_get_expr(polqual, polrelid), 'kora_auteurs\(''([^'']+)'''))[1]
    from pg_policy where polname = 'portee'
    union
    select unnest(string_to_array(encode(tgargs, 'escape'), '\000'))
    from pg_trigger where tgname = 'kora_limiter'
""")

# Ce que « app.base.tables.reserver » a posé : la table, puis le droit et la colonne. Et
# ce qu'a posé « app.fichiers.tables.reserver_les_fichiers », sur la table des fichiers de celle-ci.
_RESERVES = sa.text(r"""
    select case when tgfoid = to_regproc('public.kora_reserver_les_fichiers')
        then substr(relname, length('fichiers_de_') + 1) else relname end,
        string_to_array(encode(tgargs, 'escape'), '\000')
    from pg_trigger join pg_class on pg_class.oid = tgrelid
    where tgfoid in (
        to_regproc('public.kora_reserver'), to_regproc('public.kora_reserver_les_fichiers')
    )
""")


# Les tables sans le déclencheur d'« app.circuits.tables ». Un nom de table absent y est aussi. Le
# premier argument compte autant que la fonction : c'est la table où le verrou cherche les demandes,
# et il ne suit pas une table qui change de nom. Un détail qui en nomme une disparue n'est donc
# verrouillé par rien.
_SANS_VERROU = sa.text(r"""
    with verrous as (
        select tgrelid as posee_sur, tgfoid as fonction, convert_from(
            substring(tgargs for position('\x00'::bytea in tgargs) - 1), 'UTF8'
        ) as cherche
        from pg_trigger where tgenabled in ('O', 'A') and tgfoid in (
            to_regproc('public.kora_circuit'), to_regproc('public.kora_circuit_du_detail')
        )
    )
    select nom from (
        select t as nom, t as cherche, 'public.kora_circuit' as fonction
        from unnest(cast(:tables as text[])) t
        union
        select 'fichiers_de_' || t, t, 'public.kora_circuit_du_detail'
        from unnest(cast(:tables as text[])) t
        where to_regclass(format('public.%I', 'fichiers_de_' || t)) is not null
    ) voulus
    where not exists (
        select from verrous where posee_sur = to_regclass(format('public.%I', voulus.nom))
            and verrous.fonction = to_regproc(voulus.fonction)
            and verrous.cherche = voulus.cherche
    )
    union
    select relname from verrous join pg_class on pg_class.oid = posee_sur
    where to_regclass(format('public.%I', cherche)) is null
    order by nom
""")


# Ce que « tenir_le_journal » et « cacher_au_journal » disent être personnel. « affiche » est la
# colonne qui nomme l'élément, quand elle l'est.
_PERSONNELS = sa.text("""
    select c.relname::text, r.reglages -> 'personnels', r.reglages ->> 'affiche'
    from pg_trigger t join pg_class c on c.oid = t.tgrelid
        -- « case » : les arguments d'un autre déclencheur ne se liraient pas.
        cross join lateral (select case when t.tgname = 'kora_journaliser' then convert_from(
            substring(t.tgargs for octet_length(t.tgargs) - 1), getdatabaseencoding()
        )::jsonb end) r (reglages)
    where t.tgname = 'kora_journaliser' and c.relnamespace = 'public'::regnamespace
        and c.relname = any(cast(:tables as text[]))
""")


class IsolationIncompleteError(Exception):
    """La base ne sépare pas les clients comme il faut.

    Le message nomme ce qui manque et dit quoi faire ; il peut être montré tel
    quel.
    """


def manques_des_tables(connexion: Connection) -> list[str]:
    """Cherche les tables qui ne séparent pas les clients.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.

    Returns:
        Une phrase par défaut trouvé. Une liste vide si tout est en place.
    """
    return [manque for manque in etat_des_tables(connexion).values() if manque]


def etat_des_tables(connexion: Connection) -> dict[str, str]:
    """Dit de chaque table de la base si elle sépare les clients.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.

    Returns:
        Pour chaque table, ce qui lui manque, ou un texte vide si tout est en place.
    """
    return {table.nom: _manque(table) for table in connexion.execute(_TABLES)}


def _manque(table: sa.Row[Any]) -> str:
    """Cherche ce qui empêche une table de séparer les clients.

    Args:
        table: Ce que _TABLES en dit.

    Returns:
        La phrase qui le dit, ou un texte vide.
    """
    if table.genre == "m":
        return f"la vue matérialisée {table.nom} garde les lignes de tous les clients ensemble"
    if table.genre == "f":
        return f"la table distante {table.nom} échappe à la séparation"
    if not table.du_client:
        return f"la table {table.nom} n'a pas de colonne « tenant_id » obligatoire"
    if not table.active:
        return f"la table {table.nom} n'a pas de sécurité par ligne (RLS)"
    if not table.forcee:
        return f"la table {table.nom} n'impose pas la règle à son propriétaire (FORCE)"
    if not table.lues:
        return f"la table {table.nom} n'a aucune règle de séparation"
    # PostgreSQL réécrit une condition à sa façon : la nôtre l'est aussi, puis
    # les deux textes se comparent.
    if any(_simplifier(regle) != _simplifier(REGLE) for regle in table.lues + table.ecrites):
        return f"la table {table.nom} a une règle qui n'est pas celle de Kora"
    return ""


def manques_du_compte(connexion: Connection) -> list[str]:
    """Cherche ce que le compte de l'application peut faire de trop.

    Args:
        connexion: Connexion ouverte avec le compte de l'application.

    Returns:
        Une phrase par défaut trouvé. Une liste vide si le compte convient.
    """
    compte = connexion.execute(_COMPTE).one()
    manques: list[str] = []
    if compte.puissant:
        manques.append(
            f"le compte « {compte.nom} » peut ignorer la séparation (SUPERUSER, BYPASSRLS)"
        )
    elif compte.proprietaire:
        manques.append(
            f"le compte « {compte.nom} » possède des tables, et peut en retirer la séparation"
        )
    elif compte.createur:
        manques.append(f"le compte « {compte.nom} » peut créer des tables")
    elif compte.temporaire:
        # Une table temporaire peut porter le nom d'une autre, et tromper une fonction de la base.
        manques.append(f"le compte « {compte.nom} » peut créer des tables temporaires")
    return manques


def portees_manquantes(connexion: Connection, droits: Collection[str]) -> list[str]:
    """Cherche les droits à portée qu'aucune table n'applique.

    La page des rôles proposerait « les siennes », et la personne verrait tout.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.
        droits: Droits déclarés avec « portee=True ».

    Returns:
        Leurs noms, par ordre alphabétique.
    """
    if not droits:
        return []
    return sorted(set(droits) - set(connexion.scalars(_PORTEES)))


def exiger_les_portees(manquantes: list[str]) -> None:
    """Refuse de continuer si un droit à portée ne limite rien.

    Args:
        manquantes: Ce que « portees_manquantes » a trouvé.

    Raises:
        IsolationIncompleteError: La liste n'est pas vide.
    """
    if manquantes:
        raise IsolationIncompleteError(
            "Un rôle peut limiter ces droits aux éléments d'une personne, mais la base montrerait "
            "tout quand même :\n"
            + "\n".join(f"  - {droit}" for droit in manquantes)
            + "\nAppelez « limiter » pour leur table, dans une migration (app/base/tables.py), ou "
            "retirez « portee=True » de ces droits."
        )


def reserves_manquantes(connexion: Connection, reserves: Mapping[str, str]) -> list[str]:
    """Cherche les champs réservés que la base laisserait remplir par tous.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.
        reserves: Champ de chaque droit qui en réserve un, comme « factures.marge ».

    Returns:
        Les noms de ces droits, par ordre alphabétique.
    """
    if not reserves:
        return []
    poses = champs_reserves(connexion)
    return sorted(droit for droit, champ in reserves.items() if (droit, champ) not in poses)


def champs_reserves(connexion: Connection) -> set[tuple[str, str]]:
    """Lit les champs que la base garde pour un droit.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.

    Returns:
        Le droit et le champ de chacun, comme « factures.marge ».
    """
    return {(droit, f"{table}.{colonne}") for table, (droit, colonne, *_) in _lire(connexion)}


def verrous_manquants(connexion: Connection, tables: Collection[str]) -> list[str]:
    """Cherche les circuits de validation que la base laisserait contourner.

    La page dirait « validée », et le montant changerait encore.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.
        tables: Tables des modules qui suivent un circuit.

    Returns:
        Les tables sans verrou qui serve, par ordre alphabétique. Celle des fichiers joints d'un
        module en est une, si elle existe.
    """
    if not tables:
        return []
    return [*connexion.scalars(_SANS_VERROU, {"tables": [*tables]})]


def exiger_les_verrous(manquants: list[str]) -> None:
    """Refuse de continuer si un élément validé peut encore changer.

    Args:
        manquants: Ce que « verrous_manquants » a trouvé.

    Raises:
        IsolationIncompleteError: La liste n'est pas vide.
    """
    if manquants:
        raise IsolationIncompleteError(
            "Ces tables suivent un circuit de validation, mais la base laisserait changer un "
            "élément validé :\n"
            + "\n".join(f"  - {table}" for table in manquants)
            + "\nDans une migration, appelez « suivre_un_circuit » pour la table du module, et "
            "« verrouiller_avec » pour celles de ses lignes et de ses fichiers "
            "(app/circuits/tables.py). Si l'une d'elles a changé de nom, retirez d'abord son "
            "déclencheur « kora_circuit »."
        )


def personnels_recopies(
    connexion: Connection, circuits: Mapping[str, tuple[str, str]]
) -> list[str]:
    """Cherche les champs personnels qu'un circuit de validation écrirait dans le journal.

    Une demande recopie le nom de l'élément et le champ qui choisit les étapes. Le journal ne cache
    ce nom que s'il est aussi celui qu'il donne à l'élément, et ne cache jamais l'autre champ.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.
        circuits: Ces deux champs, par table de module qui suit un circuit.

    Returns:
        Les champs, comme « patients.genre », par ordre alphabétique.
    """
    if not circuits:
        return []
    return sorted(
        f"{table}.{champ}"
        for table, personnels, affiche in connexion.execute(_PERSONNELS, {"tables": [*circuits]})
        for champ in {circuits[table][1], *({circuits[table][0]} - {affiche})}
        if champ in (personnels or ())
    )


def exiger_les_secrets(recopies: list[str]) -> None:
    """Refuse de continuer si un champ personnel entrerait dans le journal, d'où rien ne sort.

    Args:
        recopies: Ce que « personnels_recopies » a trouvé.

    Raises:
        IsolationIncompleteError: La liste n'est pas vide.
    """
    if recopies:
        raise IsolationIncompleteError(
            "Ces champs parlent d'une personne, mais le circuit de validation de leur module les "
            "écrirait dans le journal d'audit :\n"
            + "\n".join(f"  - {champ}" for champ in recopies)
            + "\nDans « Circuit », donnez pour « nom » le même champ qu'à « tenir_le_journal », et "
            "pour « champ » un champ qui n'est pas personnel (app/circuits/circuit.py)."
        )


def exiger_les_reserves(manquants: list[str]) -> None:
    """Refuse de continuer si un champ réservé ne l'est pas dans la base.

    Args:
        manquants: Ce que « reserves_manquantes » a trouvé.

    Raises:
        IsolationIncompleteError: La liste n'est pas vide.
    """
    if manquants:
        raise IsolationIncompleteError(
            "Ces droits réservent un champ, mais la base laisserait n'importe qui le remplir :\n"
            + "\n".join(f"  - {droit}" for droit in manquants)
            + "\nAppelez « reserver » pour ce champ, dans une migration (app/base/tables.py), ou "
            "« reserver_les_fichiers » s'il reçoit des fichiers (app/fichiers/tables.py), ou "
            "retirez « champ » de ces droits."
        )


def _lire(connexion: Connection) -> list[tuple[str, list[str]]]:
    """Lit les champs que « reserver » a réservés.

    Args:
        connexion: Connexion ouverte.

    Returns:
        Pour chacun, sa table, puis son droit et sa colonne.
    """
    return [(table, valeurs) for table, valeurs in connexion.execute(_RESERVES)]


def exiger(manques: list[str]) -> None:
    """Refuse de continuer si la séparation n'est pas complète.

    Args:
        manques: Défauts trouvés par les deux fonctions précédentes.

    Raises:
        IsolationIncompleteError: La liste n'est pas vide.
    """
    if manques:
        raise IsolationIncompleteError(
            "La séparation des clients n'est pas en place dans la base :\n"
            + "\n".join(f"  - {manque}" for manque in manques)
            + "\nUne table se crée avec « creer_table_du_client », dans une migration, et "
            "l'application se connecte avec le compte que Kora a préparé."
        )


def _simplifier(regle: str) -> str:
    """Ramène une condition SQL à une forme qui se compare.

    PostgreSQL garde le sens d'une condition mais en change l'écriture : il ajoute
    des parenthèses et le type de chaque texte.

    Args:
        regle: Condition, écrite par nous ou rendue par PostgreSQL.

    Returns:
        La condition sans espace, sans parenthèse et sans « ::text ».
    """
    simple = regle.lower().replace("::text", "")
    return "".join(c for c in simple if c not in " ()\n")
