"""Périodes qui ne se chevauchent pas : une salle ne passe pas deux films en même temps.

Un film va de 20 h à 22 h. Un autre, à 20 h 30 dans la même salle, est refusé ; à 22 h, il passe :
la fin d'une période est libre pour la suivante. Un élément supprimé libère sa place. Un élément
refusé par son circuit de validation aussi, et celui que son état annule, si la règle le dit.

C'est PostgreSQL qui refuse, et non une lecture faite avant d'enregistrer. Deux personnes qui
réservent à la même seconde passent l'une après l'autre : la base prend un verrou sur la salle, puis
regarde. Elle regarde tous les éléments du client, même ceux que la personne n'a pas le droit de
voir : le refus dit donc la période prise, et jamais par qui.

Example:
    La migration crée la règle, et le modèle la donne au champ où commence la période::

        interdire_les_chevauchements("seances", "salle", debut="debut", fin="fin")

        debut: Mapped[datetime.datetime] = mapped_column(
            sa.DateTime,
            info=_periodes(Periode(("salle",), "Cette salle est déjà prise.", fin="fin")),
        )
"""

import datetime
import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any, cast

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.modeles import Modele
from app.base.portees import sans_limite
from app.base.tables import CHEMIN, LIMITES, SANS_LIMITE, citer, nommer_une_regle, texte_sql
from app.base.unicite import DejaPrisError
from app.base.verrous import REFUSEE

FIN_DES_TEMPS = datetime.datetime(9999, 12, 31, 23, 59)  # noqa: DTZ001
"""Le dernier moment que Python sait lire. PostgreSQL va plus loin, avec une très longue durée."""

type Moment = datetime.date | datetime.datetime
"""Un bout de période : un jour, ou un jour et son heure, celle du lieu."""

_PERIODES = "kora.periodes"
"""Clé où une colonne garde les règles des périodes qu'elle commence."""

LONGUE = 4_200_000_000
"""Minutes d'une durée au-delà de laquelle tout se vaut : la période finit après l'an 9999. Une
durée encore plus longue ne tient pas dans un calcul de PostgreSQL, et ferait une erreur."""

CHEVAUCHE = "KO423"
"""Code de l'erreur que lève PostgreSQL. Le détail donne la période déjà prise, en JSON."""

_DEMANDES = "demandes_de_validation"
"""Table des demandes d'un circuit de validation (app/circuits/modeles.py)."""

# Les arguments : la table, le début, la fin ou rien, la durée ou rien, le champ qui annule ou rien,
# sa valeur, puis ce qui est occupé.
#
# Deux déclencheurs l'appellent. Celui de la table, et celui des demandes de validation : rouvrir un
# élément refusé lui rend sa place, qu'un autre a pu prendre. Une seule fonction pour les deux : une
# autre, appelée par celle-ci, demanderait un droit de plus au compte de l'application.
#
# Les limites de la personne s'élargissent le temps de regarder, et reviennent avant tout refus. Une
# erreur entre les deux les rend aussi : ce réglage suit la transaction, et ses points de reprise.
#
# Parmi des périodes qui ne se chevauchent pas, la dernière à commencer finit aussi la dernière.
# Regarder celle-là suffit, et l'index y mène tout droit : une salle de dix ans ne coûte pas plus
# qu'une neuve. Une période vide, ou à l'envers, n'occupe rien et ne compte pas : commencée au
# milieu d'une autre, elle la cacherait.
#
# Un lien, une personne ou un nombre se compare tel quel, et la date avec une date. La séparation
# des clients interdit en effet à l'index de servir après un calcul, comme « lower » ou un
# changement de genre : PostgreSQL craint qu'il montre une ligne cachée. Un texte se compare sans
# ses majuscules : l'index mène alors à la bonne date, puis les autres salles se lisent une à une
# jusqu'à celle-ci.
#
# Le verrou n'a que 1024 places par table et par client : un import de 5 000 lignes remplirait sinon
# la mémoire que PostgreSQL leur réserve. Deux salles à la même place s'attendent, sans se gêner.
_VERIFIER = f"""
create or replace function public.kora_periode() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    element constant uuid :=
        case when tg_table_name = '{_DEMANDES}' then to_jsonb(new) ->> 'element_id'
            else to_jsonb(new) ->> 'id' end;
    limites constant text := current_setting('{LIMITES}', true);
    finir text := format('e.%I', tg_argv[2]);
    compte text := format('e.supprime_le is null and e.%I is not null', tg_argv[1]);
    -- La ligne que PostgreSQL vient d'écrire est déjà ici : la relire coûterait une recherche.
    source text := '(select ($3).*) e';
    lieux text[];
    pareils text := '';
    genre text;
    famille "char";
    occupe text[];
    debut timestamp;
    fin timestamp;
    autre_debut timestamp;
    autre_fin timestamp;
begin
    if tg_table_name = '{_DEMANDES}' then
        source := format('public.%I e', tg_argv[0]);
    end if;
    if tg_argv[2] = '' then
        finir := format('e.%I + least(e.%I, {LONGUE}) * interval ''1 minute''',
            tg_argv[1], tg_argv[3]);
    end if;
    if tg_argv[4] <> '' then
        compte := compte || format(' and e.%I is distinct from %L', tg_argv[4], tg_argv[5]);
    end if;
    compte := compte || format(' and not exists (select from public.{_DEMANDES} d
        where d.tenant_id = e.tenant_id and d.module = %L and d.element_id = e.id
            and d.etat = ''{REFUSEE}'')', tg_argv[0]);
    for n in 6 .. tg_nargs - 1 loop
        select format_type(a.atttypid, a.atttypmod), t.typcategory into genre, famille
        from pg_attribute a join pg_type t on t.oid = a.atttypid
        where a.attrelid = to_regclass(format('public.%I', tg_argv[0])) and a.attname = tg_argv[n];
        lieux := lieux || format('lower(e.%I::text)', tg_argv[n]);
        pareils := pareils || case when famille = 'S'
            then format(' and lower(e.%I::text) = $4[%s]', tg_argv[n], n - 5)
            else format(' and e.%I = $4[%s]::%s', tg_argv[n], n - 5, genre) end;
    end loop;
    select format_type(a.atttypid, a.atttypmod) into genre from pg_attribute a
    where a.attrelid = to_regclass(format('public.%I', tg_argv[0])) and a.attname = tg_argv[1];
    perform set_config('{LIMITES}', '{SANS_LIMITE}', true);
    execute format('select array[%s], e.%I, %s from %s
        where e.tenant_id = $1 and e.id = $2 and %s',
        array_to_string(lieux, ', '), tg_argv[1], finir, source, compte)
    into occupe, debut, fin using new.tenant_id, element, new;
    if fin > debut and array_position(occupe, null) is null then
        perform pg_advisory_xact_lock(
            hashtext('kora_periode ' || tg_name || ' ' || new.tenant_id),
            hashtext(array_to_string(occupe, E'\\x1f')) & 1023
        );
        execute format('select e.%I::timestamp as debut, (%s)::timestamp as fin from public.%I e
            where e.tenant_id = $1 and e.id <> $2 and %s%s and e.%I <= $3::%s and e.%I < $3
                and %s > e.%I
            order by e.%I desc limit 1',
            tg_argv[1], finir, tg_argv[0], compte, pareils, tg_argv[1], genre, tg_argv[1], finir,
            tg_argv[1], tg_argv[1])
        into autre_debut, autre_fin using new.tenant_id, element, fin, occupe;
    end if;
    perform set_config('{LIMITES}', coalesce(limites, ''), true);
    if autre_fin > debut then
        raise exception 'période déjà prise' using errcode = '{CHEVAUCHE}',
            table = tg_argv[0], constraint = tg_name,
            detail = jsonb_build_object(
                'debut', autre_debut, 'fin', least(autre_fin, '{FIN_DES_TEMPS}')
            )::text;
    end if;
    return null;
end
$$
"""  # noqa: S608


@dataclass(frozen=True, slots=True)
class Periode:
    """Une période que rien d'autre n'occupe au même endroit, à partir du champ qui la porte.

    Ne crée pas la règle : c'est « interdire_les_chevauchements », dans une migration.

    Attributes:
        occupe: Champs qui disent ce qui est pris : une salle, un véhicule, une coiffeuse.
        phrase: Ce que dit un refus. La période déjà prise s'y ajoute. Pas quel élément l'a prise :
            la personne n'a peut-être pas le droit de le voir.
        fin: Champ où la période finit, du même type que le début.
        duree: Champ qui donne sa durée en minutes, à la place de « fin ».
        sauf: Un champ et sa valeur, comme « ("etat", "annulee") » : qui l'a n'occupe rien.
    """

    occupe: tuple[str, ...]
    phrase: str
    fin: str | None = None
    duree: str | None = None
    sauf: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Essai:
    """Une période à essayer, avant d'enregistrer.

    Attributes:
        occupe: Ce qu'elle prend, dans l'ordre de « Periode.occupe ».
        debut: Son début.
        fin: Sa fin.
    """

    occupe: tuple[Any, ...]
    debut: Moment
    fin: Moment


@dataclass(frozen=True, slots=True)
class Occupee:
    """Ce qu'un essai vaut aux yeux de la règle.

    Attributes:
        cle: Ce que la base compare. Deux périodes de même clé sont au même endroit.
        prise: La période enregistrée qui gêne, écrite pour une personne, ou None.
    """

    cle: str
    prise: str | None


def periodes(*voulues: Periode) -> dict[str, object]:
    """Dit qu'une colonne commence une période que rien ne chevauche, pour « info ».

    Args:
        *voulues: Une « Periode » par règle : une séance prend une salle, et un projectionniste.

    Returns:
        Ce que « mapped_column » garde avec la colonne.
    """
    return {_PERIODES: voulues}


def lire_les_periodes(modele: type[Modele]) -> list[tuple[str, Periode]]:
    """Donne les périodes d'une table qui ne se chevauchent pas.

    Args:
        modele: Modèle de la table.

    Returns:
        Pour chaque règle, le champ où la période commence, et la règle.
    """
    return _periodes_de(cast("sa.Table", modele.__table__))


def _periodes_de(table: sa.Table) -> list[tuple[str, Periode]]:
    """Lit ce que « periodes » a laissé dans une table.

    Args:
        table: La table.

    Returns:
        La même chose que « lire_les_periodes ».
    """
    return [
        (colonne.name, periode)
        for colonne in table.columns
        for periode in colonne.info.get(_PERIODES, ())
    ]


def nom_de_la_periode(table: str, debut: str, occupe: Sequence[str]) -> str:
    """Nomme la règle que « interdire_les_chevauchements » crée.

    Args:
        table: Nom de la table.
        debut: Colonne où la période commence.
        occupe: Colonnes de ce qui est pris. Leur ordre ne change rien.

    Returns:
        « seances__debut__salle_periode », ou un nom plus court si PostgreSQL devait le couper.
    """
    return nommer_une_regle((table, debut, *sorted(occupe)), "periode")


def champs_de_la_periode(debut: str, periode: Periode) -> list[str]:
    """Donne tous les champs qu'une règle regarde.

    Args:
        debut: Champ où la période commence.
        periode: La règle.

    Returns:
        Leurs noms.
    """
    sauf = periode.sauf[:1] if periode.sauf else ()
    return [*periode.occupe, debut, periode.fin or periode.duree or "", *sauf]


def finir(debut: Any, bout: Any) -> Any:  # noqa: ANN401
    """Calcule la fin d'une période saisie.

    Args:
        debut: Son début.
        bout: Sa fin, ou sa durée en minutes.

    Returns:
        Sa fin. Une durée démesurée s'arrête au dernier jour que Python connaît.
    """
    if not isinstance(bout, int):
        return bout
    try:
        return debut + datetime.timedelta(minutes=bout)
    except OverflowError:
        return FIN_DES_TEMPS


def gene(une: Essai, autre: Essai) -> bool:
    """Dit si deux périodes au même endroit se chevauchent.

    Args:
        une: Une période.
        autre: L'autre.

    Returns:
        Faux si l'une commence quand l'autre finit : la fin est libre.
    """
    return une.debut < autre.fin and autre.debut < une.fin


def dire_la_periode(debut: Moment, fin: Moment) -> str:
    """Écrit une période pour une personne.

    Args:
        debut: Son début.
        fin: Sa fin.

    Returns:
        « le 12/03/2027 de 20 h 00 à 22 h 00 », ou « du 12/03/2027 au 15/03/2027 ».
    """
    if not isinstance(debut, datetime.datetime) or not isinstance(fin, datetime.datetime):
        return f"du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}"
    de, a = horloge.ecrire_l_heure(debut), horloge.ecrire_l_heure(fin)
    if debut.date() == fin.date():
        return f"le {debut:%d/%m/%Y} de {de} à {a}"
    return f"du {debut:%d/%m/%Y} à {de} au {fin:%d/%m/%Y} à {a}"


def dire_le_chevauchement(phrase: str, prise: str) -> str:
    """Ajoute la période déjà prise à la phrase d'un refus.

    Args:
        phrase: Celle de la règle, comme « Cette salle est déjà prise. »
        prise: La période, comme « dire_la_periode » l'écrit.

    Returns:
        « Cette salle est déjà prise, le 12/03/2027 de 20 h 00 à 22 h 00. »
    """
    if phrase.endswith(("!", "?", "…")):
        return f"{phrase} {prise.capitalize()}."
    return f"{phrase.rstrip('.')}, {prise}."


def refus_de_la_periode(erreur: SQLAlchemyError) -> DejaPrisError | None:
    """Reconnaît le refus d'une règle créée par « interdire_les_chevauchements ».

    Args:
        erreur: Erreur levée pendant le travail.

    Returns:
        Le refus, sous le champ où la période commence, ou None si l'erreur dit autre chose : une
        règle que le modèle ne donne pas reste une erreur du code. Hors de la page du champ, et chez
        un module qui écoute, il ne donne pas la période : la personne n'a peut-être pas ce droit.
    """
    # SQLAlchemy entoure deux fois l'erreur d'asyncpg.
    origine = erreur.__cause__ and erreur.__cause__.__cause__
    if getattr(origine, "sqlstate", None) != CHEVAUCHE:
        return None
    table = Modele.metadata.tables.get(str(getattr(origine, "table_name", "")))
    regle = getattr(origine, "constraint_name", None)
    for debut, periode in _periodes_de(table) if table is not None else ():
        if table is not None and nom_de_la_periode(table.name, debut, periode.occupe) == regle:
            dits = json.loads(str(getattr(origine, "detail", "")))
            bouts = [datetime.datetime.fromisoformat(dits[nom]) for nom in ("debut", "fin")]
            if not isinstance(table.columns[debut].type, sa.DateTime):
                bouts = [bout.date() for bout in bouts]
            phrase = dire_le_chevauchement(periode.phrase, dire_la_periode(*bouts))
            return DejaPrisError(table.name, debut, periode.phrase, phrase)
    return None


async def lire_les_periodes_prises(
    session: AsyncSession,
    modele: type[Modele],
    debut: str,
    periode: Periode,
    essais: Collection[Essai],
) -> list[Occupee]:
    """Dit quelles périodes sont déjà prises, pour prévenir avant d'enregistrer.

    Pour le contrôle d'un fichier Excel. La base reste seule juge : quelqu'un peut prendre la place
    juste après. Tous les éléments du client comptent, même ceux que la personne ne voit pas.

    Args:
        session: Session de la base.
        modele: Modèle de la table.
        debut: Champ où la période commence.
        periode: La règle.
        essais: Les périodes à essayer.

    Returns:
        Une réponse par essai, dans le même ordre.
    """
    if not essais:
        return []
    table = cast("sa.Table", modele.__table__)
    commence = table.columns[debut]
    lieux = [table.columns[champ] for champ in periode.occupe]
    colonnes = [*(lieu.type for lieu in lieux), commence.type, commence.type]
    valeurs = [(*essai.occupe, essai.debut, essai.fin) for essai in essais]
    donnees = sa.func.unnest(
        *(
            sa.bindparam(f"valeurs_{n}", [ligne[n] for ligne in valeurs], sa.ARRAY(genre))
            for n, genre in enumerate(colonnes)
        )
    )
    recues = [sa.column(f"valeur_{n}", genre) for n, genre in enumerate(colonnes)]
    essai = donnees.table_valued(*recues, with_ordinality="rang").render_derived()
    *ici, au_debut, a_la_fin = [essai.c[f"valeur_{n}"] for n in range(len(colonnes))]
    demandes = sa.table(
        _DEMANDES,
        sa.column("tenant_id", sa.Uuid),
        sa.column("module", sa.Text),
        sa.column("element_id", sa.Uuid),
        sa.column("etat", sa.Text),
    )
    finit = _fin(table, debut, periode)
    conditions = [
        *(_comparer(lieu) == _comparer(la) for lieu, la in zip(lieux, ici, strict=True)),
        table.columns["supprime_le"].is_(None),
        commence < a_la_fin,
        au_debut < a_la_fin,
        finit > commence,
        ~sa.exists().where(
            demandes.c.tenant_id == table.columns["tenant_id"],
            demandes.c.module == table.name,
            demandes.c.element_id == table.columns["id"],
            demandes.c.etat == REFUSEE,
        ),
    ]
    if periode.sauf:
        champ, annule = periode.sauf
        conditions.append(table.columns[champ].is_distinct_from(annule))
    # La même question que « kora_periode » : la dernière à commencer finit aussi la dernière, sans
    # les périodes vides ou à l'envers.
    derniere = (
        sa.select(commence.label("debut"), finit.label("fin"))
        .where(*conditions)
        .order_by(commence.desc())
        .limit(1)
        .lateral()
    )
    # En JSON, deux lieux ne se confondent pas : « a, b » n'est pas « a » puis « b ».
    lus = [sa.func.lower(sa.cast(la, sa.Text)) for la in ici]
    cle = sa.cast(sa.func.json_build_array(*lus), sa.Text)
    async with sans_limite(session):
        lues = await session.execute(
            sa.select(cle, au_debut, derniere.c.debut, derniere.c.fin)
            .select_from(essai.outerjoin(derniere, sa.true()))
            .order_by(essai.c.rang)
        )
        return [
            Occupee(lieu, dire_la_periode(autre, fin) if fin is not None and fin > de else None)
            for lieu, de, autre, fin in lues
        ]


def _comparer(valeur: sa.ColumnElement[Any]) -> sa.ColumnElement[Any]:
    """Écrit ce que la règle compare de ce qui est pris, comme « kora_periode ».

    Args:
        valeur: Une colonne, ou une valeur à essayer.

    Returns:
        Un texte en minuscules, ou la valeur elle-même : l'index ne sert qu'à elle.
    """
    return sa.func.lower(valeur) if isinstance(valeur.type, sa.String) else valeur


def _fin(table: sa.Table, debut: str, periode: Periode) -> sa.ColumnElement[Any]:
    """Écrit la fin d'une période enregistrée.

    Args:
        table: La table.
        debut: Champ où elle commence.
        periode: La règle.

    Returns:
        La colonne de fin, ou le début et la durée.
    """
    if periode.fin is not None:
        return table.columns[periode.fin]
    assert periode.duree is not None  # noqa: S101
    minute = sa.literal(datetime.timedelta(minutes=1), sa.Interval)
    minutes = sa.func.least(table.columns[periode.duree], sa.literal_column(str(LONGUE)))
    commence = table.columns[debut]
    fin = sa.type_coerce(commence + minutes * minute, commence.type)
    return sa.func.least(fin, sa.literal(FIN_DES_TEMPS, commence.type), type_=commence.type)


def interdire_les_chevauchements(
    table: str,
    *occupe: str,
    debut: str,
    fin: str | None = None,
    duree: str | None = None,
    sauf: tuple[str, str] | None = None,
) -> None:
    """Interdit deux périodes au même endroit en même temps, comme deux films dans une salle.

    À appeler dans une migration, après « ajouter_une_corbeille ». Une valeur vide ne compte pas.
    Donnez la même chose au modèle, avec « periodes » : la page dit ainsi pourquoi elle refuse.

    La règle ne dit pas que la fin vient après le début : c'est une contrainte « <fin>_apres »
    (app/base/suites.py), ou un minimum d'une minute pour une durée.

    Args:
        table: Nom de la table, qui a une corbeille.
        *occupe: Colonnes de ce qui est pris : une salle, ou une salle et une rangée.
        debut: Colonne où la période commence : une date, ou une date avec son heure.
        fin: Colonne où elle finit, du même type.
        duree: Colonne de sa durée en minutes, à la place de « fin ».
        sauf: Une colonne et sa valeur : l'élément qui l'a n'occupe rien, comme une séance annulée.

    Raises:
        RuntimeError: Des périodes déjà enregistrées se chevauchent. Rien n'est changé :
            corrigez-les, puis recommencez.
        ValueError: Ni fin ni durée, ou les deux, ou rien qui soit pris.

    Example:
        Au salon, une coiffeuse n'a qu'une cliente à la fois::

            def upgrade() -> None:
                interdire_les_chevauchements(
                    "rendez_vous", "coiffeuse", debut="debut", duree="duree"
                )


            def downgrade() -> None:
                permettre_les_chevauchements("rendez_vous", "coiffeuse", debut="debut")
    """
    if (fin is None) == (duree is None) or not occupe:
        raise ValueError("dites ce qui est pris, puis « fin » ou « duree », pas les deux")
    lieux = ", ".join(f"lower({citer(colonne)}::text)" for colonne in occupe)
    minutes = f"least({citer(duree or '')}, {LONGUE})"
    finit = citer(fin) if fin else f"{citer(debut)} + {minutes} * interval '1 minute'"
    libre = f"and {citer(sauf[0])} is distinct from {texte_sql(sauf[1])}" if sauf else ""
    pris = " and ".join(f"{citer(colonne)} is not null" for colonne in occupe)
    # Une migration voit tous les clients (app/migrations/env.py).
    genes = op.get_bind().scalar(
        sa.text(
            "select count(*) from (select "  # noqa: S608
            f"{citer(debut)} as debut, max({finit}) over (partition by tenant_id, "
            f"{lieux} order by {citer(debut)}, id "
            "rows between unbounded preceding and 1 preceding) "
            f"as avant from {citer(table)} t where supprime_le is null and {pris} {libre}"
            f" and {finit} > {citer(debut)} and not exists (select from {_DEMANDES} d where"
            " d.tenant_id = t.tenant_id and d.module = :table and d.element_id = t.id"
            " and d.etat = :refusee)) p where avant > debut"
        ),
        {"table": table, "refusee": REFUSEE},
    )
    if genes:
        combien = "1 période en gêne" if genes == 1 else f"{genes} périodes en gênent"
        raise RuntimeError(
            f"« {table} » : {combien} une autre au même endroit ({', '.join(occupe)}). "
            "Corrigez-les d'abord : voir "
            "« kora docs modules#des-périodes-qui-ne-se-chevauchent-pas »."
        )
    regle = nom_de_la_periode(table, debut, occupe)
    genres = {c["name"]: c["type"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    # Sans les textes, que la règle compare par un calcul : l'index s'arrêterait avant la date.
    directes = [colonne for colonne in occupe if not isinstance(genres[colonne], sa.String)]
    op.create_index(
        regle,
        table,
        ["tenant_id", *directes, debut],
        postgresql_where=sa.text("supprime_le is null"),
    )
    poser_la_regle(regle, [table, debut, fin or "", duree or "", *(sauf or ("", "")), *occupe])


def poser_la_regle(regle: str, arguments: Sequence[str]) -> None:
    """Crée ou refait les deux déclencheurs d'une règle, avec ces arguments.

    Args:
        regle: Son nom.
        arguments: Ceux de « kora_periode » : la table, le début, la fin, la durée, le champ qui
            annule, sa valeur, puis ce qui est pris. Un texte vide vaut rien.
    """
    # Créée ici, comme « kora_suivre » : à jour quel que soit le numéro de la migration.
    op.execute(_VERIFIER)
    op.execute("revoke execute on function public.kora_periode() from public")
    table = arguments[0]
    utiles = [*dict.fromkeys(nom for nom in (*arguments[1:5], *arguments[6:]) if nom)]
    appel = f"public.kora_periode({', '.join(texte_sql(valeur) for valeur in arguments)})"
    op.execute(
        f"create or replace trigger {citer(regle)} after insert or update of "
        f"{', '.join(citer(nom) for nom in utiles)}, supprime_le on {citer(table)} "
        f"for each row execute function {appel}"
    )
    op.execute(
        f"create or replace trigger {citer(regle)} after update of etat on {_DEMANDES} "
        f"for each row when (new.module = {texte_sql(table)} and old.etat = {texte_sql(REFUSEE)} "
        f"and new.etat <> old.etat) execute function {appel}"
    )


def permettre_les_chevauchements(table: str, *occupe: str, debut: str) -> None:
    """Défait « interdire_les_chevauchements ».

    À appeler aussi avant de retirer la table : un déclencheur reste sinon sur les demandes de
    validation, et empêcherait d'en rouvrir une.

    Args:
        table: Nom de la table.
        *occupe: Les colonnes données à « interdire_les_chevauchements ».
        debut: Colonne où la période commence.
    """
    regle = nom_de_la_periode(table, debut, occupe)
    for source in (table, _DEMANDES):
        op.execute(f"drop trigger {citer(regle)} on {citer(source)}")
    op.drop_index(regle, table)


_REGLES = sa.text("""
    select tgname::text as regle, tgargs from pg_trigger
    where tgrelid = to_regclass(:table) and tgfoid = to_regproc('public.kora_periode')
    order by tgname
""")


def renommer_dans_les_periodes(table: str, ancien: str, nouveau: str) -> None:
    """Suit une colonne renommée dans les règles des périodes : elles gardent son nom en texte.

    « renommer_une_colonne » (app/base/renommage.py) l'appelle.

    Args:
        table: Nom de la table, où la colonne a déjà son nouveau nom.
        ancien: Nom de la colonne avant.
        nouveau: Son nom maintenant.
    """
    for avant, brut in op.get_bind().execute(_REGLES, {"table": citer(table)}).all():
        # PostgreSQL finit chaque argument par un octet nul.
        arguments = bytes(brut).decode().split("\0")[:-1]
        # Ni la table, ni la valeur qui annule ne sont des colonnes.
        suivis = [
            nouveau if nom == ancien and rang not in (0, 5) else nom
            for rang, nom in enumerate(arguments)
        ]
        if suivis == arguments:
            continue
        apres = nom_de_la_periode(table, suivis[1], suivis[6:])
        for source in (table, _DEMANDES):
            op.execute(f"drop trigger {citer(avant)} on {citer(source)}")
        if apres != avant:
            op.execute(f"alter index {citer(avant)} rename to {citer(apres)}")
        poser_la_regle(apres, suivis)
