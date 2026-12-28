"""Ce que PostgreSQL garantit d'un circuit de validation, à appeler dans une migration.

Un élément envoyé, validé ou refusé ne change plus, quelle que soit la requête. Une demande
n'avance que par une décision, et une décision ne se modifie ni ne s'efface.

Example:
    La migration des dépenses, dont les lignes de détail se verrouillent avec elles ::

        def upgrade() -> None:
            ...
            tenir_le_journal("depenses", nom="objet")
            suivre_un_circuit("depenses")
            verrouiller_avec("lignes_de_depenses", "depenses", colonne="depense_id")


        def downgrade() -> None:
            ne_plus_suivre_un_circuit("depenses")
            ...
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.base.tables import (
    AUTEURS,
    CHEMIN,
    COMPTE_COURANT,
    EFFACE,
    EFFACEMENT,
    EN_MIGRATION,
    MIGRATION,
    citer,
    texte_sql,
)
from app.base.verrous import (
    A_VALIDER,
    DEPASSEE,
    EN_PLACE,
    REFUSEE,
    RENVOYEE,
    REPRISE,
    ROUVERTE,
    VALIDEE,
    VERROUILLE,
)

ETATS_EN_PLACE = ", ".join(texte_sql(etat) for etat in EN_PLACE)
"""États qui verrouillent l'élément, pour un « in (…) » en SQL."""

_LIRE_L_ETAT = f"""
        select d.etat into etat from public.demandes_de_validation d
        where d.tenant_id = old.tenant_id and d.module = tg_argv[0]
            and d.element_id = old.id and d.etat in ({ETATS_EN_PLACE});
"""  # noqa: S608

# Une migration corrige des données sans être le geste d'une personne : elle passe. Une remise aussi
# (app/base/remise.py) : une demande et ses décisions reviennent avec leurs dates et leurs auteurs.
_EN_MIGRATION = f"""
    if current_setting('{MIGRATION}', true) = 'oui' then
        if {EN_MIGRATION} then
            return coalesce(new, old);
        end if;
    end if;
"""

# Effacer une personne ne change rien de ce qui a été validé : le reste est comparé.
_EN_EFFACEMENT = f"""
    if tg_op = 'UPDATE' and current_setting('{EFFACEMENT}', true) = 'oui' then
        if public.kora_effacement(tg_relid, to_jsonb(old), to_jsonb(new)) then
            return new;
        end if;
    end if;
"""

# PostgreSQL calcule lui-même ces colonnes, comme « kora_recherche », et après un déclencheur
# « before » : elles y paraissent toujours changées.
_CALCULEES = """array(
        select attname::text from pg_attribute
        where attrelid = {table} and attgenerated <> '' and not attisdropped
    )"""

# Attend qui change l'élément au même instant, ou qui l'envoie : PostgreSQL réserve la ligne avant
# d'appeler ce déclencheur, et la requête qui suit voit alors la demande.
#
# Une ligne refusée peut encore aller à la corbeille.
#
# « extra_float_digits » : deux nombres proches ne doivent pas s'écrire pareil.
_VERROUILLER = f"""
create or replace function public.kora_circuit() returns trigger
language plpgsql {CHEMIN} set extra_float_digits = 1
as $$
declare
    a_part text[] := array['version', 'modifie_le', 'modifie_par'];
    etat text;
begin
{_EN_MIGRATION}
{_EN_EFFACEMENT}
{_LIRE_L_ETAT}
    if etat is null or tg_op = 'DELETE' and etat = '{REFUSEE}' then
        return coalesce(new, old);
    end if;
    if tg_op = 'UPDATE' then
        a_part := a_part || {_CALCULEES.format(table="tg_relid")} || case etat
            when '{REFUSEE}' then array['supprime_le', 'supprime_par']
            when '{VALIDEE}' then tg_argv[1]::text[]
        end;
        if to_jsonb(old) - a_part = to_jsonb(new) - a_part then
            return new;
        end if;
    end if;
    raise exception 'élément dans un circuit de validation' using errcode = '{VERROUILLE}',
        detail = etat;
end
$$
"""

# « for key share » attend un envoi en cours : la clé étrangère n'attendrait qu'après ce
# déclencheur, et la ligne entrerait dans une dépense déjà envoyée. Elle n'attend rien si la
# personne ne voit pas l'élément : la ligne est alors refusée.
#
# Une ligne ne passe pas d'un élément à un autre : le journal ne nommerait que le second, et l'on
# changerait le premier sans en devenir l'un des auteurs.
#
# Effacer une personne retire aussi les fichiers de ses champs personnels.
_VERROUILLER_LE_DETAIL = f"""
create or replace function public.kora_circuit_du_detail() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    ligne jsonb := to_jsonb(coalesce(new, old));
    avant uuid := (to_jsonb(old) ->> tg_argv[1])::uuid;
    element uuid := (ligne ->> tg_argv[1])::uuid;
    present boolean;
    etat text;
begin
{_EN_MIGRATION}
{_EN_EFFACEMENT}
    if tg_op = 'DELETE' and current_setting('{EFFACEMENT}', true) = 'oui' then
        if tg_table_name = 'fichiers_de_' || tg_argv[0]
            and public.kora_personnel(tg_argv[0] || '.' || (ligne ->> 'champ'))
        then
            return old;
        end if;
    end if;
    if avant is distinct from element and avant is not null then
        raise exception 'Une ligne ne passe pas d''un élément à un autre.'
            using errcode = 'restrict_violation',
                hint = 'Supprimez-la, puis ajoutez-la à l''autre.';
    end if;
    if element is null then
        return coalesce(new, old);
    end if;
    execute format(
        'select true from public.%I where tenant_id = $1 and id = $2 for key share', tg_argv[0]
    ) into present using (ligne ->> 'tenant_id')::uuid, element;
    select d.etat into etat from public.demandes_de_validation d
    where d.tenant_id = (ligne ->> 'tenant_id')::uuid and d.module = tg_argv[0]
        and d.element_id = element and d.etat in ({ETATS_EN_PLACE});
    -- L'élément vient de s'effacer pour de bon, et ses lignes avec lui. Son propre verrou ne le
    -- permet qu'en préparation, ou refusé. Un ordre donné à cette table est à la profondeur 1.
    if present is null and tg_op = 'DELETE' and pg_trigger_depth() > 1
        and (etat is null or etat = '{REFUSEE}')
    then
        return old;
    end if;
    if etat is not null then
        raise exception 'élément dans un circuit de validation'
            using errcode = '{VERROUILLE}', detail = etat;
    end if;
    if present is null then
        raise exception 'Cet élément n''existe pas.' using errcode = 'foreign_key_violation';
    end if;
    return coalesce(new, old);
end
$$
"""  # noqa: S608

# Le compte qui a créé les tables. « current_user » : voir « _PROPRIETAIRE » dans app/base/audit.py.
_PROPRIETAIRE = """pg_has_role(
        current_user, (select relowner from pg_class where oid = tg_relid), 'member')"""

# Refusé ici et non en retirant un droit : Kora rend ces droits à l'application chaque fois qu'il
# prépare la base.
#
# Effacer une personne retire son nom d'une décision, s'il y a été recopié avant que le champ ne
# soit coché.
_GARDER = f"""
create or replace function public.kora_garder() returns trigger
language plpgsql {CHEMIN}
as $$
begin
    if tg_op = 'UPDATE' and tg_table_name = 'decisions_de_validation'
        and current_setting('{EFFACEMENT}', true) = 'oui'
    then
        if to_jsonb(new) ->> 'nom' = '{EFFACE}'
            and to_jsonb(new) - 'nom' = to_jsonb(old) - 'nom'
            and exists (
                select from public.demandes_de_validation d
                where d.tenant_id = (to_jsonb(old) ->> 'tenant_id')::uuid
                    and d.id = (to_jsonb(old) ->> 'demande_id')::uuid
                    and public.kora_personnel(d.module)
            )
        then
            return new;
        end if;
    end if;
    if not {_PROPRIETAIRE} then
        raise exception 'Cette ligne ne se modifie pas et ne s''efface pas.'
            using errcode = 'insufficient_privilege';
    end if;
    return coalesce(new, old);
end
$$
"""

# La base ne croit pas la requête : elle réserve elle-même l'élément, et cherche ses auteurs dans
# le journal d'audit, que l'application ne peut pas inventer. Sans la réserve, un changement
# commencé avant l'envoi finirait après lui.
#
# Est auteur qui a ajouté ou modifié l'élément, et qui a touché à ses lignes, même pour en retirer.
# Mettre à la corbeille ou en sortir n'en fait pas un, sauf si la même requête change autre chose.
# Changer une colonne libre non plus : Awa valide une dépense, puis note qu'elle est payée.
#
# « modifie_par » en plus du journal : le module a pu en recevoir un après ses premières lignes.
_DEMANDER = f"""
create or replace function public.kora_demander() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    -- Celles de « suivre_un_circuit », écrites en arguments du déclencheur.
    libres text[];
    trouve boolean;
    modifie_par uuid;
begin
{_EN_MIGRATION}
    if tg_op <> 'INSERT' then
        -- Une décision fait avancer la demande depuis son propre déclencheur.
        if tg_op = 'UPDATE' and pg_trigger_depth() > 1 or {_PROPRIETAIRE} then
            return coalesce(new, old);
        end if;
        if tg_op = 'UPDATE' and current_setting('{EFFACEMENT}', true) = 'oui' then
            if new.nom = '{EFFACE}' and to_jsonb(new) - 'nom' = to_jsonb(old) - 'nom'
                and public.kora_personnel(new.module)
            then
                return new;
            end if;
        end if;
        raise exception 'Une demande ne se modifie que par une décision, et ne s''efface pas.'
            using errcode = 'insufficient_privilege';
    end if;
    select (string_to_array(convert_from(
            decode(replace(encode(tgargs, 'hex'), '00', '0a'), 'hex'), 'UTF8'), E'\n'))[2]::text[]
        || {_CALCULEES.format(table="tgrelid")}
    into libres from pg_trigger
    where tgrelid = to_regclass(format('public.%I', new.module)) and tgname = 'kora_circuit';
    if not found then
        raise exception 'La table « % » ne suit aucun circuit.', new.module
            using errcode = 'invalid_parameter_value';
    end if;
    execute format(
        'select to_jsonb(e) ->> ''supprime_le'' is null, ajoute_par, modifie_par from public.%I e
        where tenant_id = $1 and id = $2 for update', new.module
    ) into trouve, new.ajoute_par, modifie_par using new.tenant_id, new.element_id;
    if trouve is not true then
        raise exception 'Cet élément n''existe pas.' using errcode = 'foreign_key_violation';
    end if;
    new.etat := '{A_VALIDER}';
    new.etape := 1;
    new.envoyee_le := clock_timestamp();
    new.envoyee_par := {COMPTE_COURANT};
    new.auteurs := array(
        with gestes as (
            select a.auteur, a.source <> new.module or a.geste = 'ajoute'
                or (coalesce(a.avant, '{{}}') || coalesce(a.apres, '{{}}')) - libres <> '{{}}'
                or not coalesce(a.caches, '{{}}') <@ libres as saisie
            from public.audit a
            where a.tenant_id = new.tenant_id and a.element = new.element_id
                and a.geste <> 'fait'
                and a.source not in ('demandes_de_validation', 'decisions_de_validation')
        )
        select auteur from gestes where saisie and auteur is not null
        union select qui from unnest(array[
            new.ajoute_par, new.envoyee_par,
            case when not exists (select from gestes where auteur = modifie_par)
                then modifie_par end
        ]) qui
        where qui is not null
        order by 1
    );
    return new;
end
$$
"""  # noqa: S608

# Deux temps. Avant d'écrire la décision, réserver la demande fait passer un par un ceux qui
# décident au même instant : le second trouve l'étape déjà passée.
#
# La demande n'avance qu'une fois la décision écrite. PostgreSQL peut encore écarter la ligne après
# le premier temps (« on conflict do nothing ») : la demande serait validée sans aucune décision.
_DECIDER = f"""
create or replace function public.kora_decider() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    demande public.demandes_de_validation;
    suite text;
begin
{_EN_MIGRATION}
    select * into demande from public.demandes_de_validation d
    where d.tenant_id = new.tenant_id and d.id = new.demande_id for update;
    if not found then
        raise exception 'Cette demande n''existe pas.' using errcode = 'foreign_key_violation';
    end if;
    if tg_when = 'BEFORE' then
        new.element_id := demande.element_id;
        -- Une décision ne s'efface jamais : elle ne recopie pas le nom d'une personne.
        new.nom := case when public.kora_personnel(demande.module) then demande.id::text
            else demande.nom end;
        new.le := clock_timestamp();
        new.par := {COMPTE_COURANT};
    end if;
    suite := case
        when new.etape <> demande.etape then null
        when new.geste = 'rouvre' and demande.etat in ({ETATS_EN_PLACE}) then '{ROUVERTE}'
        when demande.etat <> '{A_VALIDER}' then null
        when new.geste = 'valide' and demande.etape < jsonb_array_length(demande.etapes)
            then '{A_VALIDER}'
        when new.geste = 'valide' then '{VALIDEE}'
        when new.geste = 'renvoie' then '{RENVOYEE}'
        when new.geste = 'refuse' then '{REFUSEE}'
        when new.geste = 'reprend' and demande.etape = 1 and demande.envoyee_par = new.par
            then '{REPRISE}'
    end;
    if suite is null then
        raise exception 'décision impossible' using errcode = '{VERROUILLE}',
            detail = '{DEPASSEE}';
    end if;
    if tg_when = 'AFTER' then
        update public.demandes_de_validation set etat = suite,
            etape = etape + case when suite = '{A_VALIDER}' then 1 else 0 end
        where tenant_id = demande.tenant_id and id = demande.id;
    end if;
    return new;
end
$$
"""  # noqa: S608


def installer_les_gardes() -> None:
    """Fait tenir l'histoire des circuits par PostgreSQL. La migration 0012 l'appelle."""
    refaire_les_gardes()
    for table in ("circuits_de_validation", "decisions_de_validation"):
        op.execute(
            f"create trigger kora_garder before update or delete on {table} "
            "for each row execute function public.kora_garder()"
        )
    op.execute(
        "create trigger kora_demander before insert or update or delete on demandes_de_validation "
        "for each row execute function public.kora_demander()"
    )
    for moment in ("before", "after"):
        op.execute(
            f"create trigger kora_decider_{moment} {moment} insert on decisions_de_validation "
            "for each row execute function public.kora_decider()"
        )


def refaire_les_gardes() -> None:
    """Remplace dans la base les fonctions des circuits par celles d'aujourd'hui.

    À appeler dans une migration du socle quand l'une d'elles change : sinon, une base déjà créée
    garderait l'ancienne.
    """
    for fonction in (_GARDER, _DEMANDER, _DECIDER):
        op.execute(fonction)


def refaire_les_verrous() -> None:
    """Remplace dans la base les fonctions qui verrouillent les éléments par celles d'aujourd'hui.

    À appeler comme « refaire_les_gardes ». Sans effet pour une fonction qu'aucun module n'a encore
    demandée : « suivre_un_circuit » et « verrouiller_avec » créeront la bonne.
    """
    for nom, fonction in (
        ("kora_circuit", _VERROUILLER),
        ("kora_circuit_du_detail", _VERROUILLER_LE_DETAIL),
    ):
        presente = sa.text("select to_regprocedure(:nom) is not null")
        if op.get_bind().scalar(presente, {"nom": f"public.{nom}()"}):
            op.execute(fonction)


def retirer_les_gardes() -> None:
    """Retire les fonctions d'« installer_les_gardes », une fois les tables parties."""
    for fonction in ("kora_garder", "kora_demander", "kora_decider"):
        op.execute(f"drop function public.{fonction}()")


def suivre_un_circuit(table: str, *, libres: Sequence[str] = ()) -> None:
    """Fait suivre un circuit de validation par les éléments d'un module.

    Un élément envoyé ou validé ne se modifie plus et ne se supprime plus. Refusé, il peut
    seulement être supprimé. Le reste du circuit est dans « demandes.py ».

    À appeler dans une migration, après « suivre_les_changements » et « tenir_le_journal » : le
    journal dit qui a saisi l'élément, donc qui ne peut pas le valider seul.

    Pour changer « libres » plus tard, appelez-la de nouveau dans une autre migration, avec toutes
    les colonnes libres : la liste remplace celle d'avant. Les demandes en cours restent.

    Args:
        table: Nom de la table du module.
        libres: Colonnes qui changent encore une fois l'élément validé, comme « payee_le ». N'y
            mettez rien de ce que la personne a validé.

    Raises:
        ValueError: La table n'est pas suivie, ne tient pas de journal, ou n'a pas l'une de ces
            colonnes.
    """
    connexion = op.get_bind()
    colonnes = {colonne["name"] for colonne in sa.inspect(connexion).get_columns(table)}
    for colonne in libres:
        if colonne not in colonnes:
            raise ValueError(f"la table « {table} » n'a pas de colonne « {colonne} »")
    if not {"ajoute_par", "modifie_par"} <= colonnes:
        raise ValueError(f"appelez d'abord « suivre_les_changements » sur « {table} »")
    if not connexion.scalar(
        sa.text(
            "select exists (select from pg_trigger where tgrelid = to_regclass(:table)"
            " and tgname = 'kora_journaliser')"
        ),
        {"table": citer(table)},
    ):
        raise ValueError(f"appelez d'abord « tenir_le_journal » sur « {table} »")
    # Créée ici, comme « kora_suivre » : à jour quel que soit le numéro de la migration.
    op.execute(_VERROUILLER)
    # « dans_la_portee » la demande à l'envoi, même si aucune table n'appelle « limiter ».
    op.execute(AUTEURS)
    noms = "{" + ",".join(citer(colonne) for colonne in libres) + "}"
    op.execute(
        f"create or replace trigger kora_circuit before update or delete on {citer(table)} "
        f"for each row execute function public.kora_circuit({texte_sql(table)}, {texte_sql(noms)})"
    )


def verrouiller_avec(detail: str, table: str, *, colonne: str) -> None:
    """Verrouille les lignes d'une table de détail avec l'élément auquel elles appartiennent.

    Sans cela, une dépense validée ne change plus, mais ses lignes ou ses fichiers joints, si.

    À appeler dans une migration, après « suivre_un_circuit ». Donnez aussi à « tenir_le_journal »
    le même « element » : qui change une ligne devient l'un des auteurs de l'élément.

    Args:
        detail: Nom de la table de détail.
        table: Nom de la table du module.
        colonne: Colonne du détail qui désigne l'élément, comme « depense_id ».

    Raises:
        ValueError: La table de détail ne tient pas de journal, ou il ne dit pas à quel élément
            appartient une ligne : qui la change ne serait pas l'un de ses auteurs.
    """
    reglages = op.get_bind().scalar(
        sa.text(
            "select convert_from(substring(tgargs for length(tgargs) - 1), 'UTF8')::jsonb"
            " from pg_trigger where tgrelid = to_regclass(:table) and tgname = 'kora_journaliser'"
        ),
        {"table": citer(detail)},
    )
    if reglages is None or reglages["element"] != colonne:
        raise ValueError(
            f'appelez d\'abord « tenir_le_journal » sur « {detail} », avec element="{colonne}"'
        )
    op.execute(_VERROUILLER_LE_DETAIL)
    op.execute(
        f"create trigger kora_circuit before insert or update or delete on {citer(detail)} "
        "for each row execute function "
        f"public.kora_circuit_du_detail({texte_sql(table)}, {texte_sql(colonne)})"
    )


def ne_plus_verrouiller_avec(detail: str) -> None:
    """Défait « verrouiller_avec ». Inutile si la même migration retire la table de détail.

    Args:
        detail: Nom de la table de détail.
    """
    op.execute(f"drop trigger kora_circuit on {citer(detail)}")


def ne_plus_suivre_un_circuit(table: str) -> None:
    """Défait « suivre_un_circuit », et efface les circuits, demandes et décisions du module.

    À appeler dans « downgrade », même si la même migration retire la table : des demandes
    resteraient, pour des éléments qui n'existent plus. Le journal d'audit les garde toutes.

    Args:
        table: Nom de la table du module.
    """
    op.execute(f"drop trigger kora_circuit on {citer(table)}")
    # La règle de séparation cacherait toutes les lignes : une migration n'agit pour aucun client.
    tables = ("decisions_de_validation", "demandes_de_validation", "circuits_de_validation")
    for nom in tables:
        op.execute(f"alter table {nom} no force row level security")
    module = texte_sql(table)
    op.execute(
        "delete from decisions_de_validation d using demandes_de_validation a "  # noqa: S608
        f"where a.tenant_id = d.tenant_id and a.id = d.demande_id and a.module = {module}"
    )
    op.execute(f"delete from demandes_de_validation where module = {module}")  # noqa: S608
    op.execute(f"delete from circuits_de_validation where module = {module}")  # noqa: S608
    for nom in tables:
        op.execute(f"alter table {nom} force row level security")
