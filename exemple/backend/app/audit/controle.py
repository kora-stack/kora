"""Contrôle du journal d'audit : quelqu'un l'a-t-il retouché dans la base ?

Le journal ne se modifie pas depuis l'application. Une personne qui a le compte propriétaire de
la base le peut, à la main ; chaque ligne est donc scellée (app/base/audit.py), et ce contrôle
refait tous les sceaux. Il ne change rien.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.lecture import identifiant
from app.base.audit import DERNIER_MOMENT, PREMIER_MOMENT, calculer_l_empreinte

type Genre = Literal["changee", "retiree", "trou", "glissee"]
"""Ce qui ne va pas : une ligne changée ; une ligne retirée, dont le sceau reste ; des lignes
retirées avec leurs sceaux, ou leurs sceaux seuls ; une ligne sans sceau, ajoutée à la main."""

type EtatDuRepere = Literal["tenu", "absent", "different"]
"""Ce qu'est devenu un repère noté plus tôt : la ligne porte la même empreinte ; elle n'existe
plus ; elle en porte une autre."""

_PRECEDENTE = "coalesce(lag(s.empreinte) over sceaux, '')"

# Dans les deux sens : un sceau sans sa ligne, et une ligne sans son sceau. Celles-ci sont à part
# dans la fenêtre, pour ne pas s'intercaler entre deux sceaux. Une ligne sans rien à redire ne sort
# que s'il n'y a pas de défaut : les comptes sont alors sur elle.
_CONTROLER = sa.text(f"""
    with suite as (
        select s.numero, a.source, a.nom,
            case when a.id is not null then
                least(greatest(a.le, {PREMIER_MOMENT}), {DERNIER_MOMENT})
            end as le,
            a.id is null as retiree, s.id is null as glissee,
            coalesce(lag(s.numero) over sceaux, 0) + 1 as attendu,
            case when a.id is not null and s.id is not null then
                {calculer_l_empreinte("a", "s.numero", _PRECEDENTE)}
                    is distinct from s.empreinte
            end as changee
        from public.audit_sceaux s full join public.audit a using (tenant_id, id)
        window sceaux as (partition by s.id is null order by s.numero)
    ), jugee as (
        select *, case
            when glissee then 'glissee'
            when numero <> attendu then 'trou'
            when retiree then 'retiree'
            when changee then 'changee'
        end as genre
        from suite
    )
    select genre, numero, attendu, le, source, nom,
        count(*) filter (where not retiree) over () as lignes,
        coalesce(max(numero) over (), 0) as dernier,
        count(genre) over () as defauts
    from jugee order by genre is null, numero nulls last, le limit 1
""")  # noqa: S608

# Une fonction ajoutée à « public » pourrait sinon passer avant celle de PostgreSQL, et mentir.
_NE_CROIRE_QUE_POSTGRESQL = sa.text("set local search_path = pg_catalog")

_EMPREINTE = sa.text("select empreinte from public.audit_sceaux where numero = :numero")


@dataclass(frozen=True, slots=True)
class Defaut:
    """La première retouche trouvée.

    Attributes:
        genre: Ce qui ne va pas.
        numero: Numéro de la ligne, ou de la première qui manque. None sans sceau.
        jusqu_a: Numéro de la dernière qui manque ; ailleurs, le même que « numero ».
        le: Date de la ligne, si elle existe encore.
        source: Table dont elle parle.
        nom: Nom de l'élément dont elle parle.
    """

    genre: Genre
    numero: int | None
    jusqu_a: int | None
    le: datetime | None = None
    source: str | None = None
    nom: str | None = None


@dataclass(frozen=True, slots=True)
class Controle:
    """Ce que le contrôle dit du journal d'un client.

    Attributes:
        lignes: Nombre de lignes du journal.
        dernier: Numéro de la dernière. 0 si le journal est vide.
        empreinte: Empreinte de cette ligne, qui dépend de toutes les autres.
        defauts: Nombre d'endroits retouchés.
        premier: Le premier, ou None si tout est juste.
        repere: Ce qu'est devenu le repère donné, ou None sans repère.
    """

    lignes: int
    dernier: int
    empreinte: str
    defauts: int
    premier: Defaut | None
    repere: EtatDuRepere | None


async def controler(session: AsyncSession, repere: tuple[int, bytes] | None = None) -> Controle:
    """Refait la suite des sceaux d'un client.

    Une fin retirée avec ses sceaux ne laisse aucun trou, et une fin réécrite peut être bien
    scellée. Pour les voir, on donne un repère : le numéro et l'empreinte que ce contrôle avait
    rendus plus tôt, gardés ailleurs que dans la base.

    Args:
        session: Session de la base, chez ce client. Jusqu'à la fin de sa transaction, une table
            n'y est plus trouvée sans « public. » devant son nom.
        repere: Numéro d'une ligne et son empreinte ce jour-là.

    Returns:
        Le résultat. Compter une dizaine de secondes pour un million de lignes.
    """
    await session.execute(_NE_CROIRE_QUE_POSTGRESQL)
    vue = (await session.execute(_CONTROLER)).one_or_none()
    if vue is None:
        return Controle(0, 0, "", 0, None, "absent" if repere else None)
    etat: EtatDuRepere | None = None
    if repere:
        numero, attendue = repere
        trouvee = await session.scalar(_EMPREINTE, {"numero": numero})
        etat = "absent" if trouvee is None else "tenu" if trouvee == attendue else "different"
    empreinte: bytes | None = await session.scalar(_EMPREINTE, {"numero": vue.dernier})
    return Controle(
        lignes=vue.lignes,
        dernier=vue.dernier,
        empreinte=(empreinte or b"").hex(),
        defauts=vue.defauts,
        premier=_defaut(vue) if vue.genre else None,
        repere=etat,
    )


def _defaut(vue: sa.Row[tuple[object, ...]]) -> Defaut:
    """Décrit la première retouche.

    Args:
        vue: La ligne rendue par « _CONTROLER ».

    Returns:
        La retouche. Pour un trou, les lignes qui manquent, et non celle qui les suit. Sans nom si
        le journal n'en garde que la clé, comme pour une personne.
    """
    if vue.genre == "trou":
        return Defaut("trou", vue.attendu, vue.numero - 1)
    nom = None if identifiant(vue.nom) else vue.nom
    return Defaut(vue.genre, vue.numero, vue.numero, vue.le, vue.source, nom)
