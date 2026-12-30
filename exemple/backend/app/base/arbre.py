"""L'arbre d'une table reliée à elle-même : qui dépend de qui, un étage à la fois.

La page demande d'abord ceux du haut, puis ceux qui dépendent d'une personne quand on l'ouvre : cinq
mille employés n'arrivent jamais d'un coup.

Aucune requête ne nomme le client ni les droits : PostgreSQL ne montre que ce que la personne peut
voir, ici comme dans la liste. Quelqu'un dont le responsable est dans la corbeille, ou n'est pas
visible pour elle, est donc en haut : sinon, rien ne mènerait à lui.
"""

from typing import cast
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.base.listes import compter_les_pages, lire_page
from app.base.modeles import Jetable
from app.contrats.commun import Arbre, Branche


async def lire_l_arbre(
    session: AsyncSession,
    nom: InstrumentedAttribute[str],
    vers: InstrumentedAttribute[UUID | None],
    sous: UUID | None,
    nombre: int,
    page: int,
    *,
    par_numero: bool = False,
) -> Arbre:
    """Lit un étage de l'arbre.

    La table a sa règle, « interdire_les_boucles » : des éléments qui tournent en rond n'ont
    personne en haut, et n'y paraîtraient jamais.

    Args:
        session: Session de la base.
        nom: Colonne qui nomme un élément. L'étage se range dans l'ordre des noms.
        vers: Colonne par laquelle un élément en désigne un autre, comme son responsable.
        sous: L'élément que l'on ouvre. Sans lui, l'étage du haut.
        nombre: Nombre d'éléments d'une page.
        page: Numéro de la page, à partir de 1.
        par_numero: Vrai si « nom » est un numéro que la base donne. L'étage se range alors dans
            l'ordre où ils ont été donnés : F-10 vient après F-2, et non après F-1.

    Returns:
        Ceux de cet étage, avec le nombre de ceux qui dépendent de chacun.

    Example:
        ::

            await lire_l_arbre(session, LigneSalarie.nom, LigneSalarie.responsable, None, 50, 1)
    """
    table = cast("type[Jetable]", vers.class_)
    if sous is None:
        dessus = aliased(table)
        visible = sa.exists().where(dessus.id == vers)
        etage = sa.or_(vers.is_(None), ~visible)
    else:
        etage = vers == sous
    ordre = [] if par_numero else [sa.func.lower(nom)]
    # Un identifiant grandit avec le temps, comme un numéro.
    voulus = sa.select(table).where(etage).order_by(*ordre, table.id)
    total, lignes = await lire_page(session, voulus, nombre, page)
    # Seulement pour ceux de la page : compter tout l'arbre à chaque étage coûterait pour rien.
    ids = [ligne.id for ligne in lignes]
    comptes = await session.execute(
        sa.select(vers, sa.func.count()).where(vers.in_(ids)).group_by(vers)
    )
    dependants = dict(comptes.all())
    return Arbre(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            Branche(
                id=ligne.id, nom=getattr(ligne, nom.key), dependants=dependants.get(ligne.id, 0)
            )
            for ligne in lignes
        ],
    )
