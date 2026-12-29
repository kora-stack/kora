"""Journal d'audit : qui a changé quoi, quand, avant et après.

PostgreSQL l'écrit lui-même, dans la transaction du changement : aucune requête ne peut
l'oublier. Le compte de l'application y ajoute des lignes, sans pouvoir en changer ni en
effacer. Chaque ligne est scellée : elle a un numéro qui suit le précédent, et une empreinte
qui en dépend. Une retouche faite directement dans la base se voit donc.

À ne pas confondre avec app/journal.py, le journal technique du serveur.

Example:
    La migration d'un module de factures::

        def upgrade() -> None:
            creer_table_du_client("factures", ...)
            tenir_le_journal("factures", nom="numero")

    Un fait qui ne change aucune ligne, dit par le module lui-même::

        await noter(session, "Envoyée par courriel", facture)
"""

import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, override

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele
from app.base.tables import (
    CHEMIN,
    COMPTE_COURANT,
    EFFACE,
    EN_MIGRATION,
    MIGRATION,
    RECHERCHE,
    REGLAGE,
    citer,
    creer_table_du_client,
)

SANS_JOURNAL = "Sans journal : "
"""Début du commentaire d'une table qui n'a pas de journal. La raison suit."""

LONGUEUR = 1000
"""Caractères gardés d'une valeur. Le journal dit ce qui s'est passé ; il ne remplace pas la
sauvegarde."""

VERROU = 7_305_812
"""Verrou qui fait sceller les lignes d'un client l'une après l'autre. Le nombre est quelconque."""


PREMIER_MOMENT = "timestamptz '0001-01-02 00:00+00'"
"""Première date que Python sait lire dans tous les fuseaux, en SQL."""

DERNIER_MOMENT = "timestamptz '9999-12-30 00:00+00'"
"""Dernière date que Python sait lire dans tous les fuseaux, en SQL."""


class _Valeurs(sa.TypeDecorator[dict[str, Any]]):
    """Valeurs d'une ligne du journal, dont les nombres à virgule restent justes.

    Lus comme d'habitude, ils deviendraient des flottants : 0,1 et 0,2 F n'y font pas 0,3 F.
    """

    impl = sa.Text
    cache_ok = True

    @override
    def column_expression(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[Any]:
        """Demande le texte à la base : SQLAlchemy lirait lui-même un « jsonb ».

        Args:
            column: La colonne.

        Returns:
            Ce qui est demandé à sa place.
        """
        # Sans « type_coerce », SQLAlchemy rendrait ce texte sans passer par la lecture ci-dessous.
        return sa.type_coerce(sa.cast(column, sa.Text), self)

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> dict[str, Any] | None:
        """Lit les valeurs.

        Args:
            value: Leur texte.
            dialect: Inutile ici.

        Returns:
            Les valeurs, par colonne. Un nombre à virgule est un « Decimal ».
        """
        return None if value is None else json.loads(value, parse_float=Decimal)


class _Moment(sa.TypeDecorator[datetime]):
    """Date d'une ligne du journal, que Python sait lire.

    PostgreSQL en accepte d'autres, comme « infinity » ou l'an 20000. Écrite à la main dans la base,
    une seule empêcherait de lire tout le journal, et de dire qu'il a été retouché.
    """

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    @override
    def column_expression(self, column: sa.ColumnElement[Any]) -> sa.ColumnElement[Any]:
        """Ramène la date entre les années 1 et 9999.

        Args:
            column: La colonne.

        Returns:
            Ce qui est demandé à sa place.
        """
        return sa.type_coerce(
            sa.func.least(
                sa.func.greatest(column, sa.literal_column(PREMIER_MOMENT)),
                sa.literal_column(DERNIER_MOMENT),
            ),
            self,
        )


class Trace(DuClient, Modele):
    """Une ligne du journal. PostgreSQL l'écrit ; le code la lit.

    Attributes:
        le: Date du changement.
        auteur: Compte de la personne. None si l'application a agi seule.
        source: Table dont une ligne a changé.
        element: Élément dont cette ligne fait partie.
        nom: Nom de l'élément ce jour-là.
        geste: « ajoute », « modifie », « supprime », « remis », « efface », ou « fait ».
        fait: Pour « fait » seulement, ce qu'un module dit s'être passé.
        avant: Valeurs d'avant, par colonne. Une valeur vide n'y est pas.
        apres: Valeurs d'après. Pour un ajout, toutes celles qui sont remplies.
        caches: Colonnes qui ont changé et dont la valeur n'est pas gardée.
    """

    __tablename__ = "audit"

    le: Mapped[datetime] = mapped_column(_Moment, server_default=sa.FetchedValue())
    auteur: Mapped[uuid.UUID | None] = mapped_column(server_default=sa.FetchedValue())
    source: Mapped[str]
    element: Mapped[uuid.UUID | None]
    nom: Mapped[str | None]
    geste: Mapped[str]
    fait: Mapped[str | None]
    avant: Mapped[dict[str, Any] | None] = mapped_column(_Valeurs)
    apres: Mapped[dict[str, Any] | None] = mapped_column(_Valeurs)
    caches: Mapped[list[str] | None] = mapped_column(sa.ARRAY(sa.Text))


# Le compte qui a créé les tables, celui des migrations. L'application n'en est pas membre :
# elle refuse sinon de démarrer (app/base/isolation.py). « current_user » et non « session_user »,
# à l'inverse d'une migration : « kora_sceller » écrit les sceaux au nom du propriétaire.
_PROPRIETAIRE = """pg_has_role(
        current_user, (select relowner from pg_class where oid = tg_relid), 'member')"""

# Sans « set search_path » : PostgreSQL peut alors l'écrire à sa place dans la requête, au lieu de
# l'appeler pour chaque valeur. Elle n'est appelée que d'une fonction qui l'a déjà fixé.
_ABREGER = f"""
create or replace function public.kora_abreger(valeur jsonb) returns jsonb
language sql immutable
as $$
    select case when jsonb_typeof(valeur) in ('string', 'array', 'object')
            and length(valeur #>> '{{}}') > {LONGUEUR}
        then to_jsonb(left(valeur #>> '{{}}', {LONGUEUR}) || '…') else valeur end
$$
"""

# Une migration qui corrige des données n'est pas le geste d'une personne.
#
# Une colonne binaire est cachée d'office : c'est un secret ou un fichier, jamais une valeur à
# lire. Celles que « tenir_le_journal » a trouvées sont retirées avant d'écrire la ligne en texte :
# un fichier de 20 Mo le serait sinon à chaque changement, et un plus gros serait refusé.
#
# Une colonne binaire ajoutée depuis est reconnue à son type : une personne pourrait donner à un
# texte l'allure d'un contenu binaire. Le type n'est demandé que si la valeur en a l'allure, « \x »
# avec ce réglage de « bytea_output » : le demander à chaque fois doublerait presque le temps d'un
# import.
#
# « extra_float_digits » : deux nombres proches ne doivent pas s'écrire pareil.
#
# « selon » : les noms de cette table viennent d'une autre, qui dit s'ils sont personnels.
#
# Une décision ne change que si l'on efface une personne, et son ancien nom peut être le sien.
_JOURNALISER = f"""
create or replace function public.kora_journaliser() returns trigger
language plpgsql {CHEMIN} set bytea_output = 'hex' set extra_float_digits = 1
as $$
declare
    a_part text[] := array['tenant_id', 'ajoute_le', 'ajoute_par', 'modifie_le', 'modifie_par',
        'supprime_le', 'supprime_par', '{RECHERCHE}'];
    reglages jsonb := tg_argv[0]::jsonb;
    -- Chacune avec la valeur « null ».
    binaires constant jsonb := reglages -> 'binaires';
    vieux jsonb := '{{}}';
    neuf jsonb := '{{}}';
    ligne jsonb;
    fait text;
    les_avant jsonb;
    les_apres jsonb;
    les_caches text[];
    binaire text;
    change boolean;
    changes text[] := '{{}}';
begin
    if current_setting('{MIGRATION}', true) = 'oui' then
        if {EN_MIGRATION} then
            return null;
        end if;
    end if;
    if tg_op <> 'INSERT' then
        vieux := to_jsonb(case when binaires = '{{}}' then old
            else jsonb_populate_record(old, binaires) end);
    end if;
    if tg_op <> 'DELETE' then
        neuf := to_jsonb(case when binaires = '{{}}' then new
            else jsonb_populate_record(new, binaires) end);
    end if;
    -- Déjà dans « element », sauf s'il change.
    if tg_op = 'INSERT' then
        a_part := a_part || 'id'::text;
    end if;
    ligne := case when tg_op = 'DELETE' then vieux else neuf end;
    if reglages ? 'selon' and public.kora_personnel(
        coalesce(reglages #>> '{{selon,table}}' || '.', '')
            || (ligne ->> (reglages #>> '{{selon,colonne}}')))
    then
        reglages := reglages || jsonb_build_object(
            'nom', 'id', 'caches', reglages -> 'caches' || (reglages -> 'nom'));
    end if;
    fait := case
        when tg_op = 'INSERT' then 'ajoute'
        when tg_op = 'DELETE' and vieux ->> 'supprime_le' is not null then 'efface'
        when tg_op = 'DELETE' then 'supprime'
        when vieux ->> 'supprime_le' is null and neuf ->> 'supprime_le' is not null then 'supprime'
        when vieux ->> 'supprime_le' is not null and neuf ->> 'supprime_le' is null then 'remis'
        else 'modifie'
    end;
    if tg_op <> 'DELETE' then
        select jsonb_object_agg(cle, public.kora_abreger(avant)) filter (where not cachee
                and avant <> 'null'),
            jsonb_object_agg(cle, public.kora_abreger(apres)) filter (where not cachee
                and apres <> 'null'),
            array_agg(cle order by cle) filter (where cachee)
        into les_avant, les_apres, les_caches
        from (
            select n.key as cle, coalesce(vieux -> n.key, 'null') as avant, n.value as apres,
                reglages -> 'caches' ? n.key
                    or tg_op = 'UPDATE' and tg_table_name = 'decisions_de_validation'
                    or coalesce(reglages -> 'personnels' ? n.key, false)
                    or starts_with(coalesce(neuf ->> n.key, vieux ->> n.key, ''), '\\x')
                    and exists (
                        select from pg_attribute a where a.attrelid = tg_relid
                        and a.attname = n.key and a.atttypid = 'bytea'::regtype
                    ) as cachee
            from jsonb_each(neuf) n
            where n.key <> all (a_part) and not reglages -> 'ignores' ? n.key
        ) champs
        where avant <> apres;
        if binaires <> '{{}}' then
            for binaire in select jsonb_object_keys(binaires) loop
                if tg_op = 'INSERT' then
                    execute format('select ($1).%I is not null', binaire) into change using new;
                else
                    execute format('select ($1).%1$I is distinct from ($2).%1$I', binaire)
                    into change using old, new;
                end if;
                if change and not reglages -> 'ignores' ? binaire then
                    changes := changes || binaire;
                end if;
            end loop;
            if cardinality(changes) > 0 then
                les_caches := array(select c from unnest(les_caches || changes) c order by c);
            end if;
        end if;
        if fait = 'modifie' and num_nonnulls(les_avant, les_apres, les_caches) = 0 then
            return null;
        end if;
    end if;
    insert into public.audit (tenant_id, id, source, element, nom, geste, avant, apres, caches)
    values (
        (ligne ->> 'tenant_id')::uuid, gen_random_uuid(), tg_table_name,
        (ligne ->> (reglages ->> 'element'))::uuid,
        left(ligne ->> (reglages ->> 'nom'), {LONGUEUR}), fait, les_avant, les_apres, les_caches
    );
    return null;
end
$$
"""  # noqa: S608

# « factures.scan » demande si ce champ de fichiers est personnel ; « patients », si le nom d'un
# patient l'est. La réponse est dans le réglage de la table, que « tenir_le_journal » a écrit : la
# liste n'est ainsi qu'à un endroit.
#
# Dans le doute, oui : une table retirée ne dit plus rien, et ses fichiers s'effacent après elle.
_PERSONNEL = f"""
create or replace function public.kora_personnel(reference text) returns boolean
language sql stable {CHEMIN}
as $$
    select coalesce((
        select case when strpos(reference, '.') = 0 then lu.reglages ? 'affiche'
            else coalesce(lu.reglages -> 'fichiers' ? split_part(reference, '.', 2), false) end
        from pg_trigger t join pg_class c on c.oid = t.tgrelid
            -- « case » : les arguments d'un autre déclencheur ne se liraient pas.
            cross join lateral (select case when t.tgname = 'kora_journaliser' then convert_from(
                substring(t.tgargs for octet_length(t.tgargs) - 1), getdatabaseencoding()
            )::jsonb end) lu (reglages)
        where t.tgname = 'kora_journaliser' and c.relnamespace = 'public'::regnamespace
            and c.relname = split_part(reference, '.', 1)
    ), true)
$$
"""  # noqa: S608

# Dit si un changement ne fait qu'effacer une personne : seuls des champs personnels changent, et
# ils deviennent vides ou « Effacé ». Les verrous d'un circuit laissent passer cela, et rien
# d'autre : un code qui se tromperait ne peut pas changer un montant validé en se disant
# « effacement ».
#
# PostgreSQL calcule certaines colonnes après un déclencheur « before » : elles y paraissent
# changées.
_EFFACEMENT = f"""
create or replace function public.kora_effacement(relation oid, vieux jsonb, neuf jsonb)
returns boolean
language sql stable {CHEMIN}
as $$
    select coalesce((
        select not exists (
            select from jsonb_each(neuf) n
            where n.value is distinct from vieux -> n.key
                and n.key <> all (array['version', 'modifie_le', 'modifie_par'])
                and not exists (select from pg_attribute a where a.attrelid = relation
                    and a.attname = n.key and a.attgenerated <> '')
                and not (
                    coalesce(lu.reglages -> 'personnels' ? n.key, false)
                    and coalesce(n.value #>> '{{}}' ~ '^{EFFACE}( [0-9a-f]{{12}})?$', true)
                )
        )
        from pg_trigger t cross join lateral (select convert_from(
            substring(t.tgargs for octet_length(t.tgargs) - 1), getdatabaseencoding()
        )::jsonb) lu (reglages)
        where t.tgrelid = relation and t.tgname = 'kora_journaliser'
    ), false)
$$
"""  # noqa: S608

# La base ne croit pas la requête. Vider la corbeille n'est pas le geste de la personne qui a
# supprimé autre chose ce jour-là : c'est celui de l'application, après 30 jours.
#
# Un module peut dire un fait, par une simple requête. Un changement ne s'écrit que depuis
# « kora_journaliser », donc à deux déclencheurs de profondeur : sinon, l'application pourrait en
# inventer un.
_DATER = f"""
create or replace function public.kora_dater() returns trigger
language plpgsql {CHEMIN}
as $$
begin
    if new.geste <> 'fait' and pg_trigger_depth() < 2 then
        raise exception 'Un changement s''écrit tout seul dans le journal d''audit.'
            using errcode = 'insufficient_privilege';
    end if;
    new.le := clock_timestamp();
    new.auteur := case when new.geste <> 'efface' then {COMPTE_COURANT} end;
    return new;
end
$$
"""

# Refusé ici et non en retirant un droit : Kora rend ces droits à l'application chaque fois
# qu'il prépare la base (internal/base/preparer.go).
_PROTEGER = f"""
create or replace function public.kora_proteger() returns trigger
language plpgsql {CHEMIN}
as $$
begin
    if not {_PROPRIETAIRE} then
        raise exception 'Le journal d''audit ne se modifie pas et ne s''efface pas.'
            using errcode = 'insufficient_privilege';
    end if;
    return case when tg_op = 'DELETE' then old else new end;
end
$$
"""


def calculer_l_empreinte(ligne: str, numero: str, precedente: str) -> str:
    """Écrit en SQL le calcul de l'empreinte d'une ligne du journal.

    La base s'en sert pour sceller, et app/audit/controle.py pour contrôler. Le contrôle n'appelle
    pas « kora_empreinte » : qui retouche le journal peut aussi remplacer cette fonction.

    Args:
        ligne: Nom de la ligne de la table « audit » dans la requête.
        numero: Son numéro.
        precedente: Empreinte de la ligne d'avant, vide pour la première.

    Returns:
        L'expression SQL. Elle suppose que « pg_catalog » est seul dans « search_path », ou que
        personne n'y a mis d'autres fonctions.
    """
    # Les champs sont nommés un à un : une colonne ajoutée plus tard ne change pas les empreintes
    # déjà faites. La date est écrite en UTC, car le fuseau dépend de qui lit.
    return f"""sha256({precedente} || convert_to(jsonb_build_array(
        {numero}, {ligne}.tenant_id, {ligne}.id,
        to_char({ligne}.le at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), {ligne}.auteur,
        {ligne}.source, {ligne}.element, {ligne}.nom, {ligne}.geste, {ligne}.fait, {ligne}.avant,
        {ligne}.apres, {ligne}.caches
    )::text, 'UTF8'))"""


_EMPREINTE = f"""
create or replace function public.kora_empreinte(ligne public.audit, numero bigint,
    precedente bytea) returns bytea
language sql stable
as $$
    select {calculer_l_empreinte("ligne", "numero", "precedente")}
$$
"""

# « security definer » : elle seule écrit les sceaux, au nom du propriétaire. Il suit lui aussi la
# règle des clients : une correction faite à la main par un superutilisateur, qui l'ignore, n'a
# souvent choisi aucun client.
#
# PostgreSQL l'appelle pour chaque ligne. La première scelle toutes celles de la transaction, et les
# autres n'ont plus rien à faire : le client est ainsi réservé bien moins longtemps après un import.
# Les lignes sans sceau que l'on voit ici sont celles de cette transaction : une autre valide les
# siennes avec leurs sceaux. Celles d'avant ne sont pas scellées après coup, car une ligne glissée à
# la main dans la base passerait pour juste.
#
# En « repeatable read », deux transactions du même client se gênent, et la seconde échoue sur un
# numéro déjà pris. Kora travaille en « read committed ».
_SCELLER = f"""
create or replace function public.kora_sceller() returns trigger
language plpgsql security definer {CHEMIN}
as $$
declare
    client constant text := current_setting('{REGLAGE}', true);
    ligne public.audit;
    dernier bigint;
    precedente bytea;
begin
    if client is distinct from new.tenant_id::text then
        perform set_config('{REGLAGE}', new.tenant_id::text, true);
    end if;
    if not exists (select from public.audit_sceaux s
            where s.tenant_id = new.tenant_id and s.id = new.id) then
        perform pg_advisory_xact_lock({VERROU}, hashtext(new.tenant_id::text));
        select s.numero, s.empreinte into dernier, precedente from public.audit_sceaux s
        where s.tenant_id = new.tenant_id order by s.numero desc limit 1;
        dernier := coalesce(dernier, 0);
        precedente := coalesce(precedente, '');
        for ligne in
            select a.* from public.audit a
            -- L'heure du début, ou celle de la ligne si l'horloge a reculé depuis.
            where a.tenant_id = new.tenant_id and a.le >= least(now(), new.le)
                and not exists (select from public.audit_sceaux s
                    where s.tenant_id = a.tenant_id and s.id = a.id)
            order by a.le, a.id
        loop
            dernier := dernier + 1;
            precedente := public.kora_empreinte(ligne, dernier, precedente);
            insert into public.audit_sceaux (tenant_id, id, numero, empreinte)
            values (ligne.tenant_id, ligne.id, dernier, precedente);
        end loop;
    end if;
    if client is distinct from new.tenant_id::text then
        perform set_config('{REGLAGE}', coalesce(client, ''), true);
    end if;
    return null;
end
$$
"""  # noqa: S608

_FONCTIONS = (
    "kora_journaliser()",
    "kora_dater()",
    "kora_sceller()",
    "kora_proteger()",
    "kora_empreinte(public.audit, bigint, bytea)",
    "kora_abreger(jsonb)",
    "kora_personnel(text)",
    "kora_effacement(oid, jsonb, jsonb)",
)

_SANS_TRACE = sa.text("""
    select c.relname::text as nom from pg_class c
    where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p')
        and not exists (select from pg_trigger t where t.tgrelid = c.oid
            and t.tgname = 'kora_journaliser' and t.tgenabled <> 'D')
        and not starts_with(coalesce(obj_description(c.oid, 'pg_class'), ''), :debut)
    order by 1
""")

# Seules, dans un tableau, ou sous un autre nom de type (« create domain »).
_BINAIRE = "'bytea'::regtype in (t.oid, t.typelem, t.typbasetype)"

_BINAIRES = sa.text(f"""
    select a.attname::text from pg_attribute a join pg_type t on t.oid = a.atttypid
    where a.attrelid = to_regclass(:table) and a.attnum > 0 and {_BINAIRE}
    order by 1
""")  # noqa: S608

_REGLAGES = sa.text(f"""
    select c.relname::text,
        array(select a.attname::text from pg_attribute a
            where a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped),
        array(select a.attname::text from pg_attribute a join pg_type t on t.oid = a.atttypid
            where a.attrelid = c.oid and a.attnum > 0 and {_BINAIRE}),
        t.tgargs
    from pg_trigger t join pg_class c on c.oid = t.tgrelid
    where t.tgname = 'kora_journaliser' and c.relnamespace = 'public'::regnamespace
    order by 1
""")  # noqa: S608

_REGLAGE = sa.text("""
    select tgargs from pg_trigger
    where tgrelid = to_regclass(:table) and tgname = 'kora_journaliser'
""")

_SUIVIES = sa.text("""
    select c.relname::text, t.tgargs, (
            select jsonb_object_agg(a.attname, v.relname)
            from pg_constraint f join pg_class v on v.oid = f.confrelid
                cross join unnest(f.conkey, f.confkey) cle (ici, la)
                join pg_attribute a on a.attrelid = f.conrelid and a.attnum = cle.ici
                join pg_attribute b on b.attrelid = f.confrelid and b.attnum = cle.la
            where f.conrelid = c.oid and f.contype = 'f' and b.attname = 'id'
        )
    from pg_trigger t join pg_class c on c.oid = t.tgrelid
    where t.tgname = 'kora_journaliser' and c.relnamespace = 'public'::regnamespace
""")


@dataclass(frozen=True, slots=True)
class TableSuivie:
    """Ce que la base sait d'une table qui tient son journal.

    Attributes:
        nom: Colonne qui nomme un élément.
        element: Colonne qui dit de quel élément la ligne fait partie.
        liens: Table désignée par chaque colonne qui garde l'identifiant d'un élément.
        nom_personnel: Vrai si le journal garde l'identifiant d'un élément à la place de son nom.
        selon: Colonne qui dit, ligne par ligne, si le nom est personnel, et la table à laquelle
            elle se rapporte. None si la question ne se pose pas.
        personnels: Colonnes personnelles.
        fichiers: Champs de fichiers personnels.
    """

    nom: str
    element: str
    liens: Mapping[str, str]
    nom_personnel: bool
    selon: tuple[str, str | None] | None
    personnels: Sequence[str]
    fichiers: Sequence[str]


async def tables_suivies(session: AsyncSession) -> dict[str, TableSuivie]:
    """Lit comment chaque table tient son journal, tel que les migrations l'ont dit.

    Args:
        session: Session de la base.

    Returns:
        Les tables, par nom.
    """
    suivies: dict[str, TableSuivie] = {}
    for table, brut, liens in await session.execute(_SUIVIES):
        reglages = _lire_les_reglages(brut)
        selon = reglages.get("selon")
        suivies[table] = TableSuivie(
            nom=reglages.get("affiche", reglages["nom"]),
            element=reglages["element"],
            liens=liens or {},
            nom_personnel="affiche" in reglages,
            selon=selon and (selon["colonne"], selon.get("table")),
            personnels=reglages.get("personnels", ()),
            fichiers=reglages.get("fichiers", ()),
        )
    return suivies


async def noter(session: AsyncSession, fait: str, ligne: DuClient) -> None:
    """Écrit au journal un fait qui ne change aucune ligne : un envoi, une lecture, un export.

    Un changement n'en a pas besoin : la base l'écrit seule. Le fait est dans la transaction de la
    demande : si elle échoue, il n'existe pas.

    Args:
        session: Session de la base.
        fait: Ce qui s'est passé, en quelques mots. Jamais un mot de passe ni un jeton : le journal
            ne s'efface pas.
        ligne: La ligne concernée. Le fait entre dans l'histoire de son élément.

    Raises:
        ValueError: Le fait est vide, ou la table de cette ligne ne tient pas de journal.

    Example:
        Dans « depot.py », pour un dossier dont la lecture doit laisser une trace::

            ligne = await session.scalar(sa.select(LignePatient).where(LignePatient.id == id))
            if ligne:
                await noter(session, "Dossier ouvert", ligne)
    """
    if not (fait := fait.strip()):
        raise ValueError("le fait à noter est vide")
    # Une ligne pas encore enregistrée n'a pas d'identifiant, et son ajout doit venir avant.
    await session.flush()
    correspondance = sa.inspect(ligne).mapper
    table = correspondance.local_table.name
    suivie = (await tables_suivies(session)).get(table)
    if suivie is None:
        raise ValueError(
            f"la table « {table} » ne tient pas de journal : appelez « tenir_le_journal » dans une"
            " migration"
        )
    colonnes = correspondance.local_table.c
    lues = {
        champ: correspondance.get_property_by_column(colonnes[champ]).key
        for champ in (suivie.nom, suivie.element, *(suivie.selon or ())[:1])
    }
    if depassees := {*lues.values()} & sa.inspect(ligne).expired_attributes:
        await session.refresh(ligne, depassees)
    nom = getattr(ligne, lues[suivie.nom])
    if suivie.selon is not None:
        colonne, de = suivie.selon
        reference = ".".join(filter(None, (de, getattr(ligne, lues[colonne]))))
        personnel = await session.scalar(sa.select(sa.func.public.kora_personnel(reference)))
    else:
        personnel = suivie.nom_personnel
    if personnel:
        nom = ligne.id
    await session.execute(
        sa.insert(Trace).values(
            source=table,
            element=getattr(ligne, lues[suivie.element]),
            nom=None if nom is None else str(nom)[:LONGUEUR],
            geste="fait",
            fait=fait[:LONGUEUR],
        )
    )


def _lire_les_reglages(brut: bytes) -> dict[str, Any]:
    """Lit ce que « tenir_le_journal » a donné au déclencheur d'une table.

    Args:
        brut: Ses arguments, tels que PostgreSQL les garde.

    Returns:
        Les réglages.
    """
    return json.loads(bytes(brut).rstrip(b"\0"))


def creer_le_journal() -> None:
    """Crée le journal d'audit. La migration 0005 le fait dans tout nouveau projet.

    Un projet créé avant le journal l'appelle dans une nouvelle migration, avant le premier
    « tenir_le_journal ».
    """
    creer_table_du_client(
        "audit",
        sa.Column("le", sa.DateTime(timezone=True), nullable=False),
        # Sans clé étrangère : le journal ne doit pas empêcher d'effacer une personne.
        sa.Column("auteur", sa.Uuid),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("element", sa.Uuid),
        sa.Column("nom", sa.Text),
        sa.Column("geste", sa.Text, nullable=False),
        # Ce qu'un module dit lui-même, sans qu'une ligne ait changé : « envoyée par courriel ».
        sa.Column("fait", sa.Text),
        sa.Column("avant", JSONB),
        sa.Column("apres", JSONB),
        sa.Column("caches", sa.ARRAY(sa.Text)),
        sa.CheckConstraint(
            "geste in ('ajoute', 'modifie', 'supprime', 'remis', 'efface', 'fait')",
            name="geste_connu",
        ),
        sa.CheckConstraint("(geste = 'fait') = (fait is not null)", name="fait_dit"),
    )
    op.create_index("audit_par_date", "audit", ["tenant_id", "le", "id"])
    op.create_index("audit_par_element", "audit", ["tenant_id", "element", "le"])
    # À part : une ligne du journal n'est ainsi jamais modifiée, même pour la sceller.
    creer_table_du_client(
        "audit_sceaux",
        sa.Column("numero", sa.BigInteger, nullable=False),
        sa.Column("empreinte", sa.LargeBinary, nullable=False),
        sa.UniqueConstraint("tenant_id", "numero"),
    )
    for fonction in (
        _ABREGER,
        _PERSONNEL,
        _EFFACEMENT,
        _JOURNALISER,
        _DATER,
        _PROTEGER,
        _EMPREINTE,
        _SCELLER,
    ):
        op.execute(fonction)
    op.execute(
        "create trigger kora_dater before insert on audit "
        "for each row execute function public.kora_dater()"
    )
    # À la validation seulement : le verrou ne dure que la fin de la transaction. Pris au
    # premier changement, deux personnes qui en font plusieurs se bloqueraient l'une l'autre.
    op.execute(
        "create constraint trigger kora_sceller after insert on audit "
        "deferrable initially deferred for each row execute function public.kora_sceller()"
    )
    for table, gestes in (
        ("audit", "update or delete"),
        ("audit_sceaux", "insert or update or delete"),
    ):
        op.execute(
            f"create trigger kora_proteger before {gestes} on {table} "
            "for each row execute function public.kora_proteger()"
        )
    sans_journal("audit", "c'est le journal")
    sans_journal("audit_sceaux", "ce sont les sceaux du journal")


def refaire_la_fonction_du_journal() -> None:
    """Remplace dans la base la fonction qui écrit au journal, et celles qui lisent ses réglages.

    À appeler dans une migration du socle quand l'une d'elles change : sinon, une base déjà créée
    garderait l'ancienne.
    """
    op.execute(_PERSONNEL)
    op.execute(_EFFACEMENT)
    op.execute(_JOURNALISER)


def retirer_le_journal() -> None:
    """Défait « creer_le_journal ». Tout le journal est perdu."""
    op.drop_table("audit_sceaux")
    op.execute("drop trigger kora_dater on audit")
    # Avec elle, partent les déclencheurs des tables qui tenaient encore leur journal.
    for fonction in _FONCTIONS:
        op.execute(f"drop function public.{fonction} cascade")
    op.drop_table("audit")


def tenir_le_journal(
    table: str,
    *,
    nom: str,
    element: str = "id",
    caches: Sequence[str] = (),
    ignores: Sequence[str] = (),
    personnels: Sequence[str] = (),
    fichiers: Sequence[str] = (),
) -> None:
    """Fait écrire au journal chaque changement d'une table.

    À appeler dans une migration, après « creer_table_du_client », ou plus tard pour une table
    qui a déjà des lignes : le journal commence alors ce jour-là. Un champ ajouté ensuite est
    suivi sans rien faire.

    Args:
        table: Nom de la table.
        nom: Colonne qui nomme l'élément pour une personne, comme « numero ». Le journal garde
            sa valeur : on lit encore « F-102 » quand la facture n'existe plus. « id » si toutes
            les autres sont à cacher.
        element: Colonne qui dit de quel élément la ligne fait partie. À donner pour une table de
            détail : « facture_id » range les lignes d'une facture dans l'histoire de celle-ci.
        caches: Colonnes dont le journal dit qu'elles ont changé, sans donner la valeur. Une
            colonne binaire l'est d'office.
        ignores: Colonnes techniques, qui changent sans que personne n'ait rien fait.
        personnels: Colonnes qui parlent d'une personne, comme « telephone ». Le journal cache leur
            valeur, comme pour « caches ». La colonne « nom » peut en être : le journal garde alors
            l'identifiant de l'élément, et la page lit son nom dans sa fiche. Une fois la fiche
            vidée, plus rien ne le dit.
        fichiers: Champs de fichiers dont le nom parle d'une personne, comme « ordonnance ».

    Raises:
        ValueError: La table n'a pas l'une de ces colonnes : mal écrite, une colonne à cacher ne
            le serait pas. Ou une colonne personnelle est l'identifiant de la ligne. Ou la colonne
            qui nomme l'élément est cachée. Ou « element » n'est pas un identifiant.

    Example:
        ::

            tenir_le_journal("patients", nom="nom", personnels=("nom", "telephone"))
    """
    connexion = op.get_bind()
    types = {
        colonne["name"]: colonne["type"] for colonne in sa.inspect(connexion).get_columns(table)
    }
    _exiger_les_colonnes(table, types, (nom, element, *caches, *ignores), personnels)
    binaires = [*connexion.scalars(_BINAIRES, {"table": citer(table)})]
    if nom in caches or nom in binaires:
        raise ValueError(
            f"la colonne « {nom} » est cachée, et nommerait pourtant l'élément dans le journal."
            " Donnez-en une autre, ou « id »"
        )
    if not isinstance(types[element], sa.Uuid):
        raise ValueError(
            f"la colonne « {element} » ne désigne pas un élément : elle n'est pas UUID"
        )
    # Celle de « Jetable », un compteur. Ailleurs, « version » est une colonne comme une autre.
    comptees = {"version", "modifie_le"} <= types.keys() and "version" not in ignores
    reglages = {
        "nom": nom,
        "element": element,
        "caches": [*caches],
        "ignores": [*ignores, *(["version"] if comptees else [])],
        "binaires": dict.fromkeys(binaires),
        "personnels": [*personnels],
        "fichiers": [*fichiers],
    }
    if nom in personnels:
        reglages |= {"nom": "id", "affiche": nom}
    _poser_le_journal(table, reglages)


def cacher_au_journal(table: str, *colonnes: str, fichiers: Sequence[str] = ()) -> None:
    """Dit que des champs parlent d'une personne : le journal n'en garde plus la valeur.

    À appeler dans une migration, pour un champ ajouté après la création du module, ou qu'on avait
    oublié. Ce que le journal a déjà écrit y reste.

    Args:
        table: Nom de la table, qui tient déjà son journal.
        *colonnes: Colonnes à cacher. Voir « personnels », dans « tenir_le_journal ».
        fichiers: Champs de fichiers dont cacher le nom des fichiers.

    Example:
        ::

            cacher_au_journal("patients", "telephone", fichiers=("ordonnance",))
    """
    types = {colonne["name"] for colonne in sa.inspect(op.get_bind()).get_columns(table)}
    _exiger_les_colonnes(table, types, (), colonnes)
    reglages = _reglages_de(table)
    for cle, ajoutes in (("personnels", colonnes), ("fichiers", fichiers)):
        # Un dictionnaire garde l'ordre, et chaque nom une seule fois.
        reglages[cle] = [*dict.fromkeys((*reglages.get(cle, ()), *ajoutes))]
    if (nom := reglages["nom"]) in colonnes:
        reglages |= {"nom": "id", "affiche": nom}
    _reposer_le_journal(table, reglages)


def ne_plus_cacher_au_journal(table: str, *colonnes: str, fichiers: Sequence[str] = ()) -> None:
    """Défait « cacher_au_journal ». Une colonne de « caches » reste cachée.

    À appeler dans « downgrade ». Inutile si la même migration retire la table.

    Gardez « fichiers » pour un champ coché par erreur. Quand le champ s'en va, laissez-les cachés :
    ses fichiers s'effacent plus tard, et leur nom entrerait ce jour-là dans le journal.

    Args:
        table: Nom de la table.
        *colonnes: Colonnes dont le journal garde de nouveau la valeur.
        fichiers: Champs de fichiers dont il garde de nouveau le nom des fichiers.
    """
    reglages = _reglages_de(table)
    for cle, retires in (("personnels", colonnes), ("fichiers", fichiers)):
        reglages[cle] = [nom for nom in reglages.get(cle, ()) if nom not in retires]
    if reglages.get("affiche") in colonnes:
        reglages["nom"] = reglages.pop("affiche")
    _reposer_le_journal(table, reglages)


def cacher_le_nom_selon(table: str, colonne: str, *, de: str | None = None) -> None:
    """Fait dépendre le nom gardé par le journal de ce qu'une autre table dit être personnel.

    Pour une table qui recopie des noms : ceux des fichiers joints, ou des éléments à valider. Le
    journal demande à chaque ligne, donc un champ coché plus tard est caché sans rien refaire ici.

    Args:
        table: Nom de la table qui recopie des noms.
        colonne: Colonne qui dit d'où vient le nom : « patients » pour le nom d'un patient, ou
            « patients.ordonnance » pour celui d'un fichier.
        de: Table à ajouter devant, quand la colonne ne contient que « ordonnance ».
    """
    reglages = _reglages_de(table)
    reglages["selon"] = {"colonne": colonne} | ({} if de is None else {"table": de})
    _reposer_le_journal(table, reglages)


def ne_plus_cacher_le_nom_selon(table: str) -> None:
    """Défait « cacher_le_nom_selon ».

    Args:
        table: Nom de la table.
    """
    reglages = _reglages_de(table)
    reglages.pop("selon", None)
    _reposer_le_journal(table, reglages)


def renommer_au_journal(table: str, ancien: str, nouveau: str) -> None:
    """Dit au journal qu'une colonne a changé de nom, pour qu'il la cache ou l'ignore toujours.

    « renommer_une_colonne » l'appelle, une fois la colonne renommée. Une table qui ne tient pas de
    journal n'a rien à faire. Ce qui est déjà écrit garde l'ancien nom.

    Args:
        table: Nom de la table.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
    """
    brut = op.get_bind().scalar(_REGLAGE, {"table": citer(table)})
    if brut is None:
        return
    reglages = _lire_les_reglages(brut)

    def suivre(nom: str) -> str:
        """Rend le nom d'aujourd'hui d'une colonne.

        Args:
            nom: Son nom dans les réglages.

        Returns:
            Le nouveau si c'est elle, le sien sinon.
        """
        return nouveau if nom == ancien else nom

    for cle in ("nom", "affiche", "element"):
        if cle in reglages:
            reglages[cle] = suivre(reglages[cle])
    for cle in ("caches", "ignores", "personnels"):
        if cle in reglages:
            reglages[cle] = [suivre(nom) for nom in reglages[cle]]
    if binaires := reglages.get("binaires"):
        reglages["binaires"] = {suivre(nom): valeur for nom, valeur in binaires.items()}
    if selon := reglages.get("selon"):
        reglages["selon"] = selon | {"colonne": suivre(selon["colonne"])}
    _reposer_le_journal(table, reglages)


def _exiger_les_colonnes(
    table: str, connues: Collection[str], voulues: Sequence[str], personnels: Sequence[str]
) -> None:
    """Refuse une colonne mal écrite : sa valeur entrerait dans le journal sans que rien le dise.

    Args:
        table: Nom de la table.
        connues: Ses colonnes.
        voulues: Celles que la migration nomme.
        personnels: Celles qu'elle dit personnelles.

    Raises:
        ValueError: L'une d'elles n'existe pas, ou une colonne personnelle identifie la ligne.
    """
    for colonne in (*voulues, *personnels):
        if colonne not in connues:
            raise ValueError(f"la table « {table} » n'a pas de colonne « {colonne} »")
    for colonne in ("id", "tenant_id"):
        if colonne in personnels:
            raise ValueError(
                f"« {colonne} » ne peut pas être personnel : le journal ne saurait plus de quelle"
                " ligne il parle"
            )


def _reglages_de(table: str) -> dict[str, Any]:
    """Lit comment une table tient son journal.

    Args:
        table: Nom de la table.

    Returns:
        Ses réglages.

    Raises:
        ValueError: Elle n'en tient pas.
    """
    brut = op.get_bind().scalar(_REGLAGE, {"table": citer(table)})
    if brut is None:
        raise ValueError(
            f"la table « {table} » ne tient pas de journal : appelez d'abord « tenir_le_journal »"
        )
    return _lire_les_reglages(brut)


def _reposer_le_journal(table: str, reglages: Mapping[str, Any]) -> None:
    """Change la façon dont une table tient son journal. Les lignes déjà écrites restent.

    Args:
        table: Nom de la table.
        reglages: Ses nouveaux réglages.
    """
    ne_plus_tenir_le_journal(table)
    _poser_le_journal(table, reglages)


def _poser_le_journal(table: str, reglages: Mapping[str, Any]) -> None:
    """Crée le déclencheur qui écrit au journal chaque changement d'une table.

    Args:
        table: Nom de la table.
        reglages: Ce que « kora_journaliser » lit à chaque changement.
    """
    texte = json.dumps(reglages, ensure_ascii=False).replace("'", "''")
    op.execute(
        sa.text(
            f"create trigger kora_journaliser after insert or update or delete on {citer(table)} "
            "for each row execute function public.kora_journaliser("
            # Un « : » suivi d'un mot serait pris pour un paramètre.
            + f"'{texte}')".replace(":", r"\:")
        )
    )


def ne_plus_tenir_le_journal(table: str) -> None:
    """Défait « tenir_le_journal ». Les lignes déjà écrites restent.

    À appeler dans « downgrade ». Inutile si la même migration retire la table.

    Args:
        table: Nom de la table.
    """
    op.execute(f"drop trigger kora_journaliser on {citer(table)}")


def sans_journal(table: str, raison: str) -> None:
    """Dit qu'une table n'a pas de journal, et pourquoi.

    Un test du projet refuse une table qui n'a ni journal, ni raison.

    Args:
        table: Nom de la table.
        raison: Pourquoi ses changements n'intéressent personne.

    Example:
        ::

            sans_journal("tirages", "calculés chaque nuit à partir des factures")
    """
    op.create_table_comment(table, SANS_JOURNAL + raison)


def tables_sans_trace(connexion: Connection) -> list[str]:
    """Cherche les tables dont les changements ne laissent aucune trace.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.

    Returns:
        Leurs noms, sans celles qui disent pourquoi (« sans_journal »).
    """
    return list(connexion.scalars(_SANS_TRACE, {"debut": SANS_JOURNAL}))


def colonnes_a_revoir(connexion: Connection) -> list[str]:
    """Cherche les colonnes que « tenir_le_journal » ne connaît pas sous leur nom d'aujourd'hui.

    Une colonne cachée puis renommée ne l'est plus : sa valeur entrerait dans le journal. Une
    colonne binaire ajoutée depuis est écrite en texte à chaque changement avant d'être cachée, ce
    qui est lent.

    Args:
        connexion: Connexion ouverte, avec n'importe quel compte de la base.

    Returns:
        Leurs noms, chacun après celui de sa table : « patients.diagnostic ».
    """
    a_revoir: list[str] = []
    for table, colonnes, binaires, brut in connexion.execute(_REGLAGES):
        reglages = _lire_les_reglages(brut)
        nommees = {reglages["nom"], reglages["element"], *reglages["caches"], *reglages["ignores"]}
        nommees |= {*reglages.get("personnels", ())}
        inconnues = nommees - {*colonnes} | {*binaires} ^ {*reglages["binaires"]}
        a_revoir += [f"{table}.{colonne}" for colonne in sorted(inconnues)]
    return a_revoir
