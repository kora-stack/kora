"""Tables séparées par client, à créer dans une migration.

Example:
    Le corps d'une migration qui ajoute les factures::

        def upgrade() -> None:
            creer_table_du_client(
                "factures",
                sa.Column("numero", sa.Text, nullable=False),
                sa.Column("montant", sa.Numeric(14, 2), nullable=False),
                sa.UniqueConstraint("tenant_id", "numero"),
            )


        def downgrade() -> None:
            op.drop_table("factures")
"""

import hashlib
import re
from collections.abc import Collection, Sequence

import sqlalchemy as sa
from alembic import op

REGLAGE = "kora.tenant"
"""Réglage PostgreSQL qui porte le client de la transaction en cours."""

CLIENT_COURANT = f"nullif(current_setting('{REGLAGE}', true), '')::uuid"
"""Client de la transaction, en SQL. Vaut NULL si aucun n'est choisi."""

REGLE = f"tenant_id = {CLIENT_COURANT}"
"""Condition que toute ligne lue ou écrite doit remplir. Sans client choisi,
elle n'est jamais vraie : rien ne se lit, rien ne s'écrit."""

COMPTE = "kora.compte"
"""Réglage PostgreSQL qui porte la personne pour qui la transaction agit. Voir
« app.base.connexion.agir_pour »."""

COMPTE_COURANT = f"nullif(current_setting('{COMPTE}', true), '')::uuid"
"""Compte de cette personne, en SQL. Vaut NULL quand l'application agit seule."""

JOUR = "kora.jour"
"""Réglage PostgreSQL qui porte le jour, là où l'application sert. Le serveur de la base peut être
dans un autre pays : le 31 décembre au soir, il donnerait déjà l'année suivante."""

MIGRATION = "kora.migration"
"""Réglage PostgreSQL qui dit que la transaction est une migration. app/migrations/env.py le
pose."""

EN_MIGRATION = """pg_has_role(session_user,
            (select relowner from pg_class where oid = tg_relid), 'member')"""
"""Dans un déclencheur, vrai si le compte connecté possède la table. Le réglage seul ne suffit pas :
l'application pourrait le poser. « session_user » et non « current_user » : PostgreSQL fait une
suppression en cascade au nom du propriétaire, même quand l'application la demande."""

CHEMIN = "set search_path = pg_catalog, pg_temp"
"""Où une fonction de la base cherche les noms. « pg_temp » en dernier : même absent, PostgreSQL le
lirait d'abord, et une table temporaire se ferait passer pour une des siennes."""

# La base ne croit pas la requête : ce qu'elle dit de l'auteur ou de la date est remplacé.
#
# Une migration qui corrige des données n'est pas le geste d'une personne : la fiche garde
# l'auteur et la date qu'elle avait.
#
# « clock_timestamp » et non « now » : l'heure du geste. « now » est celle du début de la
# transaction, qui peut avoir commencé avant l'ajout de ce qu'elle modifie.
_SUIVRE = f"""
create or replace function public.kora_suivre() returns trigger
language plpgsql {CHEMIN}
as $$
begin
    if current_setting('{MIGRATION}', true) = 'oui' then
        if {EN_MIGRATION} then
            return new;
        end if;
    end if;
    if tg_op = 'INSERT' then
        new.ajoute_le := clock_timestamp();
        new.ajoute_par := {COMPTE_COURANT};
        new.modifie_le := null;
        new.modifie_par := null;
    else
        new.ajoute_le := old.ajoute_le;
        new.ajoute_par := old.ajoute_par;
        new.modifie_le := clock_timestamp();
        new.modifie_par := {COMPTE_COURANT};
    end if;
    return new;
end
$$
"""

CORBEILLE = "kora.corbeille"
"""Réglage PostgreSQL qui fait voir les lignes supprimées. Voir
« app.base.corbeille.ouvrir_la_corbeille »."""

NOMMER = "kora.nommer"
"""Réglage PostgreSQL posé le temps de lire des noms : une facture dit « Kouassi (supprimé) » même à
qui ne verrait pas ce client dans la corbeille. Voir « app.base.liens.nommer »."""

VISIBLE = f"supprime_le is null or current_setting('{CORBEILLE}', true) = 'ouverte'"
"""Condition que toute ligne lue ou écrite doit remplir, dans une table qui a une corbeille."""

# Comme « _SUIVRE ». Supprimer ne change pas la fiche : elle garde son dernier auteur.
# Remettre la change : on voit ainsi qui l'a fait.
_SUIVRE_LA_CORBEILLE = f"""
create or replace function public.kora_suivre_la_corbeille() returns trigger
language plpgsql {CHEMIN}
as $$
begin
    if current_setting('{MIGRATION}', true) = 'oui' then
        if {EN_MIGRATION} then
            return new;
        end if;
    end if;
    if tg_op = 'INSERT' then
        new.ajoute_le := clock_timestamp();
        new.ajoute_par := {COMPTE_COURANT};
        new.modifie_le := null;
        new.modifie_par := null;
        new.supprime_le := null;
        new.supprime_par := null;
        return new;
    end if;
    new.ajoute_le := old.ajoute_le;
    new.ajoute_par := old.ajoute_par;
    if old.supprime_le is null and new.supprime_le is not null then
        new.supprime_le := clock_timestamp();
        new.supprime_par := {COMPTE_COURANT};
        new.modifie_le := old.modifie_le;
        new.modifie_par := old.modifie_par;
        return new;
    end if;
    if new.supprime_le is null then
        new.supprime_par := null;
    else
        new.supprime_le := old.supprime_le;
        new.supprime_par := old.supprime_par;
    end if;
    new.modifie_le := clock_timestamp();
    new.modifie_par := {COMPTE_COURANT};
    return new;
end
$$
"""


LIMITES = "kora.limites"
"""Réglage PostgreSQL qui porte la portée des droits limités de la personne, en JSON. Voir
« app.base.portees.dire_les_limites »."""

HORS_DE_PORTEE = "KO403"
"""Code de l'erreur que lève PostgreSQL quand une personne change un élément hors de sa portée."""

# Une personne sans limites dites ne voit rien : un oubli ferme, il n'ouvre pas. Une portée
# inconnue non plus.
AUTEURS = f"""
create or replace function public.kora_auteurs(droit text) returns uuid[]
language plpgsql stable parallel safe {CHEMIN}
as $$
declare
    compte uuid := {COMPTE_COURANT};
    limites text := nullif(current_setting('{LIMITES}', true), '');
    portee text;
begin
    if compte is null then
        return null;
    end if;
    if limites is null then
        return array[]::uuid[];
    end if;
    portee := limites::jsonb ->> droit;
    if portee is null or portee = 'toutes' then
        return null;
    end if;
    if portee = 'siennes' then
        return array[compte];
    end if;
    if portee = 'equipe' then
        return array(
            select compte union
            select autre.compte_id from public.membres_des_equipes moi
            join public.membres_des_equipes autre
                on autre.tenant_id = moi.tenant_id and autre.equipe_id = moi.equipe_id
            where moi.compte_id = compte
        );
    end if;
    return array[]::uuid[];
end
$$
"""  # noqa: S608
"""Fonction qui dit de qui une personne peut toucher les éléments, pour un droit. NULL : de tous."""

# Le premier argument est le droit de modifier, le second celui de supprimer. Mettre dans la
# corbeille et en sortir demandent le second. « to_jsonb » : la table n'a pas toujours de corbeille.
_LIMITER = f"""
create or replace function public.kora_limiter() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    droit text := tg_argv[0];
    auteurs uuid[];
begin
    if tg_op = 'DELETE' then
        droit := tg_argv[1];
    elsif to_jsonb(old) -> 'supprime_le' is distinct from to_jsonb(new) -> 'supprime_le' then
        droit := tg_argv[1];
    end if;
    auteurs := public.kora_auteurs(droit);
    if auteurs is not null and (old.ajoute_par = any (auteurs)) is not true then
        raise exception 'élément hors de portée' using errcode = '{HORS_DE_PORTEE}',
            detail = coalesce(nullif(current_setting('{LIMITES}', true), '')::jsonb ->> droit, '');
    end if;
    if tg_op = 'DELETE' then
        return old;
    end if;
    return new;
end
$$
"""


EFFACEMENT = "kora.effacement"
"""Réglage PostgreSQL qui vaut « oui » pendant qu'on efface une personne. Il ne permet que cela :
voir « kora_effacement » (app/base/audit.py)."""

EFFACE = "Effacé"
"""Ce qui remplace un champ personnel obligatoire. Douze caractères le suivent s'il doit être
unique."""

_NOM_AU_PLUS = 63
"""Longueur d'un nom dans PostgreSQL, en octets. Ceux d'ici n'ont que des lettres sans accent."""

_GENRE = sa.text("""
    select format_type(atttypid, null) from pg_attribute
    where attrelid = to_regclass(:table) and attname = :colonne
""")

_TEXTES = ("text", "character varying")
"""Genres comparés sans leurs majuscules par « rendre_unique ». Un « varchar » s'écrit à la main."""

RESERVE = "KO422"
"""Code de l'erreur que lève PostgreSQL quand une personne remplit un champ réservé sans son droit.
Le détail nomme la colonne."""

SANS_LIMITE = '{"*": "toutes"}'
"""Valeur de « kora.limites » quand l'application agit d'elle-même au nom d'une personne : tout est
permis. Voir « app.base.portees.sans_limite »."""

# Le premier argument est le droit, le second la colonne. Un droit réservé absent de
# « kora.limites » est refusé : un oubli ferme. Une valeur vide n'efface rien : la page de cette
# personne ne lui montre pas ce champ, et l'enverrait vide sans le savoir. Une valeur égale à celle
# en place est refusée comme les autres : l'accepter dirait à qui l'essaie qu'il a deviné juste.
_RESERVER = f"""
create or replace function public.kora_reserver() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    droits jsonb;
    avant jsonb := 'null';
    apres jsonb := to_jsonb(new) -> tg_argv[1];
begin
    if {COMPTE_COURANT} is null then
        return new;
    end if;
    droits := nullif(current_setting('{LIMITES}', true), '')::jsonb;
    if droits ->> tg_argv[0] = 'toutes' or droits ->> '*' = 'toutes' then
        return new;
    end if;
    if apres <> 'null' then
        raise exception 'champ réservé' using errcode = '{RESERVE}', detail = tg_argv[1];
    end if;
    if tg_op = 'UPDATE' then
        avant := to_jsonb(old) -> tg_argv[1];
    end if;
    return jsonb_populate_record(new, jsonb_build_object(tg_argv[1], avant));
end
$$
"""

RECHERCHE = "kora_recherche"
"""Colonne qui garde le texte à chercher d'une ligne. Voir « chercher_dans »."""

# « nfkd » sépare chaque lettre de ses accents, que la suite retire. Les lettres qui n'en sont pas
# faites, comme « œ », sont remplacées une à une : celles du français, puis de quelques langues de
# Côte d'Ivoire et d'Europe. Les apostrophes et les tirets d'un traitement de texte deviennent ceux
# du clavier. Écrits par leur numéro, ils ne se confondent pas à la lecture.
#
# « immutable » : PostgreSQL l'exige d'une colonne calculée. Changer ce que rend cette fonction ne
# refait pas les colonnes déjà écrites : une migration devrait appeler « chercher_dans ».
_SANS_ACCENT = f"""
create or replace function public.kora_sans_accent(texte text) returns text
language sql immutable strict parallel safe {CHEMIN}
as $$
    select replace(replace(replace(translate(
        lower(regexp_replace(normalize(texte, nfkd), '[\u0300-\u036f]', '', 'g')),
        'øłđɛɔŋɲɩʋɓɗɣ\u2010\u2013\u2019\u2018\u02bc', 'oldeonniubdg--'''''''),
        'œ', 'oe'), 'æ', 'ae'), 'ß', 'ss')
$$
"""

# « pg_depend » et non une liste gardée à part : renommer une colonne la rendrait fausse.
_CHERCHEES = sa.text("""
    select distinct a.attname::text, quote_ident(a.attname), pg_get_expr(d.adbin, d.adrelid)
    from pg_attribute g
    join pg_attrdef d on d.adrelid = g.attrelid and d.adnum = g.attnum
    join pg_depend p on p.refclassid = 'pg_class'::regclass and p.refobjid = g.attrelid
        and p.refobjsubid <> g.attnum
        and (p.classid = 'pg_attrdef'::regclass and p.objid = d.oid
            or p.classid = 'pg_class'::regclass and p.objid = g.attrelid and p.objsubid = g.attnum)
    join pg_attribute a on a.attrelid = g.attrelid and a.attnum = p.refobjsubid
    where g.attrelid = to_regclass(:table) and g.attname = :recherche and not g.attisdropped
""")

_RESERVES = sa.text("""
    select tgname::text from pg_trigger
    where tgrelid = to_regclass(:table) and starts_with(tgname, 'kora_reserver_')
""")


def creer_table_du_client(nom: str, *elements: sa.schema.SchemaItem) -> None:
    """Crée une table dont chaque client ne voit que ses lignes.

    C'est la seule façon de créer une table métier. Elle ajoute « tenant_id »,
    rempli tout seul, et « id », puis la règle de séparation. L'application refuse
    de démarrer si une table ne l'a pas.

    Une clé étrangère vers une autre table métier contient toujours « tenant_id » :
    une ligne ne peut ainsi pas en désigner une d'un autre client.

    Args:
        nom: Nom de la table, dans le schéma public.
        *elements: Autres colonnes et contraintes, comme pour « op.create_table ».

    Example:
        Des lignes de facture, liées à leur facture::

            creer_table_du_client(
                "lignes",
                sa.Column("facture_id", sa.Uuid, nullable=False),
                sa.ForeignKeyConstraint(
                    ["tenant_id", "facture_id"], ["factures.tenant_id", "factures.id"]
                ),
            )
    """
    op.create_table(
        nom,
        sa.Column("tenant_id", sa.Uuid, nullable=False, server_default=sa.text(CLIENT_COURANT)),
        sa.Column("id", sa.Uuid, nullable=False),
        *elements,
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["kora.tenants.id"]),
    )
    table = citer(nom)
    op.execute(f"alter table {table} enable row level security")
    # FORCE : la règle vaut aussi pour le compte qui possède la table.
    op.execute(f"alter table {table} force row level security")
    # Sans « for », la règle vaut pour lire, ajouter, modifier et supprimer.
    op.execute(f"create policy client on {table} using ({REGLE})")


def suivre_les_changements(table: str) -> None:
    """Fait écrire par PostgreSQL qui ajoute et qui modifie chaque ligne, et quand.

    À appeler dans une migration, après « creer_table_du_client », ou plus tard pour une
    table qui existe déjà. Ses anciennes lignes restent sans auteur ni date : personne ne
    les a notés.

    La table reçoit « ajoute_le », « ajoute_par », « modifie_le » et « modifie_par ». Le
    modèle les déclare en héritant de « app.base.modeles.Suivie ». Aucune requête n'a à les
    remplir, ni ne peut les changer.

    Args:
        table: Nom de la table, qui a été créée par « creer_table_du_client ».

    Example:
        Une migration pour un module créé avant le suivi::

            def upgrade() -> None:
                suivre_les_changements("factures")


            def downgrade() -> None:
                ne_plus_suivre("factures")
    """
    for geste in ("ajoute", "modifie"):
        op.add_column(table, sa.Column(f"{geste}_le", sa.DateTime(timezone=True)))
        op.add_column(table, sa.Column(f"{geste}_par", sa.Uuid))
        # Avec le client : l'auteur ne peut pas être un compte d'une autre entreprise.
        op.create_foreign_key(
            None, table, "comptes", ["tenant_id", f"{geste}_par"], ["tenant_id", "id"]
        )
    # Créée ici et non par une migration du socle : un projet déjà créé a donné les numéros
    # suivants à ses modules.
    op.execute(_SUIVRE)
    op.execute(
        f"create trigger kora_suivre before insert or update on {citer(table)} "
        "for each row execute function public.kora_suivre()"
    )


def ajouter_une_corbeille(table: str) -> None:
    """Fait garder par une table ses lignes supprimées, que plus rien ne montre.

    À appeler dans une migration, après « suivre_les_changements ». La table reçoit
    « supprime_le » et « supprime_par », que le modèle déclare en héritant de
    « app.base.modeles.Jetable ». Supprimer se fait ensuite par « app.base.corbeille.jeter ».

    PostgreSQL cache lui-même ces lignes : une requête ne peut pas les montrer par oubli.
    Seul « app.base.corbeille.ouvrir_la_corbeille » les fait voir.

    Args:
        table: Nom de la table, dont les changements sont déjà suivis.

    Example:
        Une valeur unique ne doit pas être prise par une ligne supprimée. Un index partiel
        remplace alors « UniqueConstraint » ; « rendre_unique » l'écrit::

            rendre_unique("factures", "numero")
    """
    nom = citer(table)
    op.add_column(table, sa.Column("supprime_le", sa.DateTime(timezone=True)))
    op.add_column(table, sa.Column("supprime_par", sa.Uuid))
    op.create_foreign_key(
        None, table, "comptes", ["tenant_id", "supprime_par"], ["tenant_id", "id"]
    )
    op.create_index(
        None,
        table,
        ["tenant_id", "supprime_le"],
        postgresql_where=sa.text("supprime_le is not null"),
    )
    # « restrictive » : elle s'ajoute à la règle des clients, sans pouvoir l'assouplir. Pas de
    # « for select » : un « delete » sans condition ne lit rien, et viderait la corbeille.
    op.execute(f"create policy corbeille on {nom} as restrictive using ({VISIBLE})")
    op.execute(_SUIVRE_LA_CORBEILLE)
    op.execute(f"drop trigger kora_suivre on {nom}")
    op.execute(
        f"create trigger kora_suivre before insert or update on {nom} "
        "for each row execute function public.kora_suivre_la_corbeille()"
    )


def limiter(table: str, *, lire: str, modifier: str, supprimer: str) -> None:
    """Fait suivre par une table la portée de ses droits : les siennes, celles de l'équipe, toutes.

    À appeler dans une migration, après « suivre_les_changements » : l'auteur de chaque ligne dit
    à qui elle est. Le module déclare aussi ces droits avec « portee=True ». L'application refuse
    de démarrer si un droit déclaré ainsi n'est donné à aucun appel de cette fonction.

    Tant qu'aucun rôle ne limite ces droits, rien ne change. Une ligne sans auteur, d'avant le
    suivi ou ajoutée par l'application, n'est à personne : seul « toutes » la montre.

    Args:
        table: Nom de la table.
        lire: Droit de voir. Une ligne hors de sa portée n'existe pas pour la personne.
        modifier: Droit de modifier. Hors de sa portée, la base refuse, et l'API répond 403.
        supprimer: Droit de mettre dans la corbeille et d'en sortir. Même refus. Une ligne
            supprimée hors de sa portée n'existe pas pour la personne, même si elle voit tout le
            reste. Appelez donc « ajouter_une_corbeille » avant cette fonction.

    Example:
        Une migration pour un module créé avant les portées::

            def upgrade() -> None:
                limiter(
                    "factures",
                    lire="factures.lire",
                    modifier="factures.modifier",
                    supprimer="factures.supprimer",
                )


            def downgrade() -> None:
                ne_plus_limiter("factures")
    """
    nom = citer(table)
    # Créées ici, comme « kora_suivre » : à jour quel que soit le numéro de la migration.
    op.execute(AUTEURS)
    op.execute(_LIMITER)
    # Le « select » autour de la fonction : PostgreSQL l'appelle une fois, et non pour chaque ligne.
    auteurs, effaceurs = (
        f"(select public.kora_auteurs({texte_sql(droit)}))" for droit in (lire, supprimer)
    )
    condition = f"({auteurs} is null or ajoute_par = any ({auteurs}::uuid[]))"
    colonnes = {colonne["name"] for colonne in sa.inspect(op.get_bind()).get_columns(table)}
    if "supprime_le" in colonnes:
        # La corbeille s'ouvre avec le droit de supprimer, même sans celui de voir : elle suit donc
        # aussi sa portée.
        condition += (
            f" and (supprime_le is null or current_setting('{NOMMER}', true) = 'oui' "
            f"or {effaceurs} is null or ajoute_par = any ({effaceurs}::uuid[]))"
        )
    op.execute(f"create policy portee on {nom} as restrictive for select using ({condition})")
    op.execute(
        f"create trigger kora_limiter before update or delete on {nom} for each row "
        f"execute function public.kora_limiter({texte_sql(modifier)}, {texte_sql(supprimer)})"
    )


def ne_plus_limiter(table: str) -> None:
    """Défait « limiter » : chacun revoit toutes les lignes que ses droits montrent.

    À appeler dans « downgrade ». Inutile si la même migration retire la table.

    Args:
        table: Nom de la table.
    """
    op.execute(f"drop trigger kora_limiter on {citer(table)}")
    op.execute(f"drop policy portee on {citer(table)}")


def reserver(table: str, colonne: str, *, droit: str) -> None:
    """Réserve un champ à qui a un droit, comme la marge d'une facture.

    À appeler dans une migration, une fois la colonne créée. Elle doit pouvoir rester vide : qui
    n'a pas le droit ajoute une ligne sans la remplir. Sans ce droit, une valeur donnée est refusée,
    même si c'est celle en place, et l'API répond 422 sur ce champ. Une valeur vide laisse celle
    d'avant.

    Cette fonction protège l'écriture. Pour la lecture, le contrat porte « x-droit » sur ce champ
    (app/forme.py). Le module déclare enfin le droit, avec « champ ». L'application refuse de
    démarrer s'il manque l'un des trois.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
        droit: Droit de voir et de changer ce champ.

    Raises:
        ValueError: La recherche lit ce champ. Appelez d'abord « ne_plus_chercher_dans ».

    Example:
        Un champ réservé ajouté à un module qui existe::

            def upgrade() -> None:
                op.add_column("factures", sa.Column("marge", sa.Numeric(14, 2)))
                reserver("factures", "marge", droit="factures.marge")


            def downgrade() -> None:
                ne_plus_reserver("factures", "marge")
                op.drop_column("factures", "marge")
    """
    _refuser_un_champ_reserve({colonne}, _cherchees(table))
    op.execute(_RESERVER)
    # « of » : un ordre qui ne nomme pas la colonne n'y touche pas, comme une mise à la corbeille.
    op.execute(
        f"create trigger {citer(f'kora_reserver_{colonne}')} "
        f"before insert or update of {citer(colonne)} on {citer(table)} for each row "
        f"execute function public.kora_reserver({texte_sql(droit)}, {texte_sql(colonne)})"
    )


def ne_plus_reserver(table: str, colonne: str) -> None:
    """Défait « reserver » : qui peut modifier une ligne peut remplir ce champ.

    À appeler dans « downgrade », même si la même migration retire la colonne : le déclencheur
    resterait, et la migration ne pourrait plus remonter. Inutile si elle retire la table.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
    """
    op.execute(f"drop trigger {citer(f'kora_reserver_{colonne}')} on {citer(table)}")


def index_unique(table: str, *colonnes: str) -> str:
    """Nomme la règle que « rendre_unique » crée.

    Args:
        table: Nom de la table.
        *colonnes: Nom de la colonne, ou de chacune si la règle vaut pour toutes ensemble. Leur
            ordre ne change rien.

    Returns:
        « livres__code_unique », ou « seances__debut__salle_unique ». Avec un seul trait entre deux,
        le « livre_code » des « prets » et le « code » des « prets_livre » auraient le même nom.
        PostgreSQL coupe un nom de plus de 63 caractères : le milieu est alors remplacé par une
        empreinte, pour la même raison.
    """
    return nommer_une_regle((table, *sorted(colonnes)), "unique")


def nommer_une_regle(noms: Sequence[str], genre: str) -> str:
    """Nomme une règle d'après ce qu'elle regarde.

    Args:
        noms: La table, puis les colonnes.
        genre: Ce qu'elle interdit, comme « unique ».

    Returns:
        Tous ces noms, séparés par deux traits, puis le genre. Au-delà de 63 caractères, une
        empreinte remplace le milieu : voir « index_unique ».
    """
    nom = "__".join(noms) + f"_{genre}"
    if len(nom) <= _NOM_AU_PLUS:
        return nom
    return f"{nom[:40]}_{hashlib.sha256(nom.encode()).hexdigest()[:12]}_{genre}"


def rendre_unique(table: str, *colonnes: str, chiffres: bool | Collection[str] = False) -> None:
    """Interdit que deux éléments d'un client aient la même valeur, comme le code d'un livre.

    Avec plusieurs colonnes, c'est l'ensemble qui ne revient pas : au cinéma, deux séances peuvent
    avoir la même salle, ou la même heure, mais pas les deux.

    À appeler dans une migration, après « ajouter_une_corbeille » : un élément supprimé libère sa
    valeur. Une valeur vide ne compte pas, et un texte se compare sans ses majuscules. Pour une
    colonne, marquez aussi celle du modèle avec « unique » ; pour plusieurs, donnez un « Ensemble »
    au modèle (app/base/unicite.py). La page dit ainsi pourquoi elle refuse.

    Args:
        table: Nom de la table, qui a une corbeille.
        *colonnes: Nom de la colonne, ou des colonnes : textes courts, nombres, dates, liens.
        chiffres: Vrai pour un téléphone : « 07 00 00 00 00 » et « 07.00.00.00.00 » sont alors le
            même. Parmi plusieurs colonnes, les noms de celles qui en sont un. Donnez la même chose
            à « unique », ou à « Ensemble ».

    Raises:
        RuntimeError: Des éléments déjà enregistrés ont la même valeur. Rien n'est changé :
            corrigez-les, puis recommencez.

    Example:
        Sur un module qui existe::

            def upgrade() -> None:
                rendre_unique("livres", "code")
                rendre_unique("seances", "salle", "debut")


            def downgrade() -> None:
                ne_plus_rendre_unique("seances", "salle", "debut")
                ne_plus_rendre_unique("livres", "code")
    """
    telephones = (colonnes if chiffres else ()) if isinstance(chiffres, bool) else chiffres
    compares = [_comparee(table, colonne, colonne in telephones) for colonne in colonnes]
    pleines = " and ".join(f"{compare} is not null" for compare in compares)
    nom = citer(table)
    # PostgreSQL refuserait aussi, sans dire combien. Une migration voit tous les clients
    # (app/migrations/env.py).
    doubles = op.get_bind().scalar(
        sa.text(
            f"select count(*) from (select from {nom} where supprime_le is null "  # noqa: S608
            f"and {pleines} group by tenant_id, {', '.join(compares)} having count(*) > 1) d"
        )
    )
    if doubles:
        combien = "1 valeur sert" if doubles == 1 else f"{doubles} valeurs servent"
        seule = f"« {colonnes[0]} » ne peut pas devenir unique"
        ensemble = f"{', '.join(colonnes)} ne peuvent pas devenir uniques ensemble"
        raise RuntimeError(
            f"{seule if len(colonnes) == 1 else ensemble} dans « {table} » : {combien} à plusieurs "
            "éléments. Corrigez-les d'abord : voir « kora docs modules#une-valeur-unique »."
        )
    op.create_index(
        index_unique(table, *colonnes),
        table,
        ["tenant_id", *map(sa.text, compares)],
        unique=True,
        postgresql_where=sa.text("supprime_le is null"),
    )


def _comparee(table: str, colonne: str, telephone: bool) -> str:
    """Écrit ce qu'une valeur unique compare d'une colonne.

    Args:
        table: Nom de la table.
        colonne: Nom de la colonne.
        telephone: Vrai si seuls ses chiffres comptent.

    Returns:
        Un morceau de SQL : ses chiffres, son texte en minuscules, ou elle-même.
    """
    if telephone:
        return f"regexp_replace({citer(colonne)}, '[ .()+-]', '', 'g')"
    genre = op.get_bind().scalar(_GENRE, {"table": citer(table), "colonne": colonne})
    return f"lower({citer(colonne)})" if genre in _TEXTES else citer(colonne)


def ne_plus_rendre_unique(table: str, *colonnes: str) -> None:
    """Défait « rendre_unique » : deux éléments peuvent à nouveau avoir la même valeur.

    Inutile si la même migration retire la colonne ou la table : la règle part avec elle.

    Args:
        table: Nom de la table.
        *colonnes: Les colonnes données à « rendre_unique ».
    """
    op.drop_index(index_unique(table, *colonnes), table)


def chercher_dans(table: str, *colonnes: str, sans_signes: Collection[str] = ()) -> None:
    """Fait trouver une ligne par ces champs de texte, sans tenir compte des accents.

    À appeler dans une migration, une fois les colonnes créées. PostgreSQL garde alors leur texte,
    sans accents ni majuscules, dans une colonne de plus, « kora_recherche ». Rien d'autre
    que lui ne peut l'écrire. Le modèle hérite de « app.base.modeles.Cherchable », et la requête
    emploie « app.base.recherche.contient ».

    Retirer les accents pendant la recherche irait sans cette colonne, mais prendrait des secondes,
    au lieu d'un dixième : mesuré sur 100 000 lignes.

    Sur une table qui a déjà des lignes, PostgreSQL les réécrit toutes : personne ne la lit pendant
    ce temps, quelques secondes pour 100 000 lignes.

    Args:
        table: Nom de la table.
        *colonnes: Noms des colonnes de texte. Elles s'ajoutent à celles où l'on cherchait déjà.
        sans_signes: Celles qui se trouvent aussi sans leurs espaces ni leurs signes, comme un
            téléphone qui a un pays : « 0700000000 » trouve « +225 07 00 00 00 00 ». Elles sont
            aussi dans « colonnes ».

    Raises:
        ValueError: L'un de ces champs est réservé à un droit : le trouver par sa valeur la dirait à
            qui ne peut pas la voir. Ou un nom de « sans_signes » n'est pas dans « colonnes ».

    Example:
        Un champ où l'on cherche, ajouté à un module qui existe::

            def upgrade() -> None:
                op.add_column("factures", sa.Column("objet", sa.Text))
                chercher_dans("factures", "objet")


            def downgrade() -> None:
                ne_plus_chercher_dans("factures", "objet")
                op.drop_column("factures", "objet")
    """
    for nom in sans_signes:
        if nom not in colonnes:
            raise ValueError(
                f"« {nom} » est dans sans_signes, mais pas parmi les champs à chercher"
            )
    reserves = op.get_bind().scalars(_RESERVES, {"table": citer(table)})
    _refuser_un_champ_reserve({nom.removeprefix("kora_reserver_") for nom in reserves}, [*colonnes])
    deja, colles = _cherchees(table), _cherchees_sans_signes(table)
    _tenir_la_recherche(
        table,
        [*dict.fromkeys([*deja, *colonnes])],
        [*dict.fromkeys([*colles, *sans_signes])],
    )


def ne_plus_chercher_dans(table: str, *colonnes: str) -> None:
    """Défait « chercher_dans » : ces champs ne font plus trouver une ligne.

    À appeler avant de retirer une de ces colonnes, ou de changer son type : PostgreSQL le
    refuserait. Inutile si la même migration retire la table.

    Args:
        table: Nom de la table.
        *colonnes: Noms des colonnes. Les autres se cherchent toujours.
    """
    _tenir_la_recherche(
        table,
        [c for c in _cherchees(table) if c not in colonnes],
        [c for c in _cherchees_sans_signes(table) if c not in colonnes],
    )


def _cherchees(table: str) -> list[str]:
    """Lit dans la base les colonnes où la recherche d'une table regarde.

    Args:
        table: Nom de la table.

    Returns:
        Leurs noms, dans l'ordre donné à « chercher_dans » : le premier est celui qui nomme une
        ligne. Aucun si elle n'a pas de recherche.
    """
    lues = op.get_bind().execute(_CHERCHEES, {"table": citer(table), "recherche": RECHERCHE})
    places: dict[str, int] = {}
    for nom, cite, calcul in lues:
        # « nom » n'est ni le début de « nom_usuel », ni le type de « ''::text ».
        place = re.search(rf'(?<![\w":]){re.escape(cite)}(?![\w"])', calcul)
        places[nom] = place.start() if place else len(calcul)
    return sorted(places, key=lambda nom: places[nom])


def _cherchees_sans_signes(table: str) -> list[str]:
    """Lit dans la base les colonnes qui se cherchent aussi sans leurs signes.

    Args:
        table: Nom de la table.

    Returns:
        Leurs noms, dans l'ordre où la recherche les garde.
    """
    lues = op.get_bind().execute(_CHERCHEES, {"table": citer(table), "recherche": RECHERCHE})
    places: dict[str, int] = {}
    for nom, cite, calcul in lues:
        # PostgreSQL réécrit le calcul à sa façon : des parenthèses ou un type en plus.
        place = re.search(rf'regexp_replace\(+COALESCE\({re.escape(cite)}(?![\w"])', calcul)
        if place is not None:
            places[nom] = place.start()
    return sorted(places, key=lambda nom: places[nom])


def _refuser_un_champ_reserve(reserves: set[str], cherches: list[str]) -> None:
    """Refuse qu'un champ soit réservé et cherché à la fois.

    Args:
        reserves: Champs réservés.
        cherches: Champs où l'on cherche.

    Raises:
        ValueError: L'un d'eux est les deux.
    """
    for nom in cherches:
        if nom in reserves:
            raise ValueError(
                f"le champ « {nom} » est réservé : la recherche dirait sa valeur à qui ne peut pas"
                " la voir"
            )


def _tenir_la_recherche(table: str, colonnes: list[str], sans_signes: list[str]) -> None:
    """Refait la colonne « kora_recherche » d'une table.

    Args:
        table: Nom de la table.
        colonnes: Colonnes où chercher. Aucune : la colonne s'en va.
        sans_signes: Celles qui se cherchent aussi sans espace ni signe.
    """
    # Créée ici, comme « kora_suivre » : à jour quel que soit le numéro de la migration.
    op.execute(_SANS_ACCENT)
    op.execute(f"alter table {citer(table)} drop column if exists {RECHERCHE}")
    if not colonnes:
        return
    # Un retour à la ligne entre deux champs : un mot ne peut pas être à cheval sur les deux.
    lignes = [f"coalesce({citer(colonne)}, '')" for colonne in colonnes]
    # À la fin : la première ligne reste ce qui nomme l'élément. Le « + » du début reste : après
    # lui vient l'indicatif, et la recherche s'en sert pour retrouver « 06 » dans « +33 6 ».
    lignes += [
        rf"regexp_replace(coalesce({citer(colonne)}, ''), '(^\+)|[^0-9A-Za-z]', '\1', 'g')"
        for colonne in sans_signes
    ]
    texte = " || E'\\n' || ".join(lignes)
    op.execute(
        f"alter table {citer(table)} add column {RECHERCHE} text not null "
        f"generated always as (public.kora_sans_accent({texte})) stored"
    )


def creer_la_fonction_sans_accent() -> None:
    """Crée la fonction de la base qui retire accents et majuscules.

    Seule la migration du socle l'appelle : les pages de Kora cherchent sans colonne.
    """
    op.execute(_SANS_ACCENT)


def retirer_la_fonction_sans_accent() -> None:
    """Défait « creer_la_fonction_sans_accent ».

    PostgreSQL refuse, et nomme la table, si une colonne « kora_recherche » s'en sert encore.
    """
    op.execute("drop function public.kora_sans_accent(text)")


def relier(table: str, champ: str, cible: str) -> None:
    """Fait désigner par une colonne une ligne d'une autre table, comme le client d'une facture.

    À appeler dans une migration, une fois la colonne créée. PostgreSQL refuse alors un
    identifiant qui n'existe pas, ou celui d'un autre client. Il refuse aussi d'effacer pour de
    bon une ligne encore désignée.

    Rien n'est à défaire dans « downgrade » : retirer la colonne ou la table retire le lien.

    Args:
        table: Nom de la table qui désigne.
        champ: Nom de sa colonne, de type « sa.Uuid ».
        cible: Nom de la table désignée, créée par « creer_table_du_client ».

    Example:
        Un lien ajouté à un module qui a déjà des lignes::

            op.add_column("factures", sa.Column("client", sa.Uuid))
            relier("factures", "client", "clients")
    """
    op.create_foreign_key(None, table, cible, ["tenant_id", champ], ["tenant_id", "id"])
    # Sans index, vider la corbeille de la table désignée lirait toutes les lignes de celle-ci.
    # PostgreSQL le nomme : deux liens d'une même table auraient sinon le même nom.
    op.execute(f"create index on {citer(table)} (tenant_id, {citer(champ)})")


def retirer_la_corbeille(table: str) -> None:
    """Défait « ajouter_une_corbeille ». Les lignes supprimées sont effacées pour de bon.

    À appeler dans « downgrade », avant « ne_plus_suivre ». Si une autre table désigne une de
    ces lignes, PostgreSQL refuse et la nomme : retirez d'abord ce lien.

    Args:
        table: Nom de la table.
    """
    nom = citer(table)
    # Sans la colonne, elles reviendraient parmi les autres.
    op.execute(f"delete from {nom} where supprime_le is not null")  # noqa: S608
    op.execute(f"drop trigger kora_suivre on {nom}")
    op.execute(
        f"create trigger kora_suivre before insert or update on {nom} "
        "for each row execute function public.kora_suivre()"
    )
    op.execute(f"drop policy corbeille on {nom}")
    op.drop_column(table, "supprime_par")
    op.drop_column(table, "supprime_le")


def ne_plus_suivre(table: str) -> None:
    """Défait « suivre_les_changements » : la table oublie les auteurs et les dates.

    À appeler dans « downgrade ». Inutile si la même migration retire la table.

    Args:
        table: Nom de la table.
    """
    op.execute(f"drop trigger kora_suivre on {citer(table)}")
    for colonne in ("modifie_par", "modifie_le", "ajoute_par", "ajoute_le"):
        op.drop_column(table, colonne)


def plusieurs_parmi(colonne: str, codes: Sequence[str]) -> str:
    """Écrit la règle d'un champ où plusieurs choix se cochent, comme les allergies d'un patient.

    À donner à « sa.CheckConstraint » ou à « op.create_check_constraint ». La base refuse alors un
    choix inconnu, une liste de listes, et une liste vide : rien de coché s'écrit null, d'une seule
    façon. L'ordre, et l'absence de doublon, viennent de l'API : la règle ne les contrôle pas.

    Args:
        colonne: Nom de la colonne, une liste de textes : « sa.ARRAY(sa.Text) ».
        codes: Tous les choix possibles.

    Returns:
        La règle, en SQL.

    Example:
        Dans la table des patients::

            sa.Column("allergies", sa.ARRAY(sa.Text)),
            sa.CheckConstraint(
                plusieurs_parmi("allergies", ["lait", "arachide"]), name="allergies_connu"
            ),
    """
    connus = ", ".join(texte_sql(code) for code in codes)
    nom = citer(colonne)
    # Une liste vide n'a pas de dimension : « array_ndims » y vaut null, qui laisserait passer.
    return f"{nom} <@ array[{connus}] and cardinality({nom}) > 0 and array_ndims({nom}) = 1"


def citer(nom: str) -> str:
    """Met un nom de table ou de colonne entre guillemets, pour l'écrire dans un ordre SQL.

    Args:
        nom: Le nom, tel quel.

    Returns:
        Le nom, que ses caractères ne peuvent plus faire sortir des guillemets.
    """
    return '"' + nom.replace('"', '""') + '"'


def texte_sql(valeur: str) -> str:
    """Met un texte entre apostrophes, pour l'écrire dans un ordre SQL.

    Args:
        valeur: Le texte.

    Returns:
        Le texte, que ses caractères ne peuvent plus faire sortir des apostrophes.
    """
    return "'" + valeur.replace("'", "''") + "'"
