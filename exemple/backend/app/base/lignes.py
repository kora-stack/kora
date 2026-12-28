"""Lignes d'un élément : les billets d'une réservation, les médicaments d'une ordonnance.

Une ligne n'existe pas sans son élément. Elle se saisit dans sa fenêtre, s'enregistre avec lui et
s'efface avec lui : elle n'a ni page, ni droit, ni corbeille à elle.

Example:
    La migration des réservations::

        creer_les_lignes("billets", sa.Column("place", sa.Text, nullable=False), de="reservations")
        tenir_le_journal("billets", nom="place", element="element_id", ignores=("rang",))

    Leur « depot.py »::

        class LigneBillet(DeLElement, Modele):
            __tablename__ = "billets"
            place: Mapped[str]

        await enregistrer_les_lignes(session, LigneBillet, fiche.id, "billets", saisie.billets)
        billets = await lire_les_lignes(session, LigneBillet, [fiche.id])
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from app.base.liens import Lien, Trouver, verifier
from app.base.modeles import DuClient
from app.base.tables import citer, creer_table_du_client
from app.saisie import SaisieRefuseeError

#: Ce que lit la personne qui choisit deux fois la même chose.
DEJA_CHOISI = "Déjà choisi plus haut."


class DeLElement(DuClient):
    """Colonnes communes à toutes les tables de lignes.

    Attributes:
        element_id: L'élément dont la ligne fait partie.
        rang: Sa place parmi les lignes de l'élément, à partir de 0.
    """

    element_id: Mapped[UUID]
    rang: Mapped[int]


def creer_les_lignes(
    table: str, *colonnes: sa.schema.SchemaItem, de: str, une_fois: str | None = None
) -> None:
    """Crée la table des lignes d'un module. À appeler dans une migration.

    PostgreSQL refuse alors une ligne sans élément, ou qui désigne celui d'un autre client. Les
    lignes d'un élément effacé pour de bon s'effacent avec lui.

    Il ne montre une ligne qu'à qui voit son élément. Le total des billets vendus, écrit à la
    main, ne compte donc ni ceux d'une réservation supprimée, ni ceux d'une réservation hors de la
    portée de la personne.

    Appelez ensuite « tenir_le_journal » avec ``element="element_id"`` : un billet changé se lit
    ainsi dans l'histoire de sa réservation. Et « verrouiller_avec », si le module suit un circuit
    de validation.

    Args:
        table: Nom de la table à créer, comme « billets ».
        *colonnes: Ses colonnes et contraintes, comme pour « op.create_table ».
        de: Nom de la table du module, créée par « creer_table_du_client ».
        une_fois: Colonne dont la valeur ne peut pas être deux fois dans le même élément, comme
            « acteur » : un film ne nomme pas deux fois la même personne. Donnez-la aussi à
            « enregistrer_les_lignes », qui le dit à la personne. PostgreSQL le contrôle à la fin
            de la transaction : un script qui importe des lignes écarte donc lui-même les doublons,
            avec « where not exists ». « on conflict » n'est pas permis sur cette table.
    """
    if une_fois is not None:
        # Contrôlé à la fin de la transaction : deux acteurs peuvent échanger leur place.
        colonnes = (
            *colonnes,
            sa.UniqueConstraint(
                "tenant_id", "element_id", une_fois, deferrable=True, initially="DEFERRED"
            ),
        )
    creer_table_du_client(
        table,
        sa.Column("element_id", sa.Uuid, nullable=False),
        sa.Column("rang", sa.Integer, nullable=False),
        *colonnes,
        sa.ForeignKeyConstraint(
            ["tenant_id", "element_id"], [f"{de}.tenant_id", f"{de}.id"], ondelete="cascade"
        ),
    )
    # PostgreSQL le nomme : le nom de la table peut être déjà long.
    op.create_index(None, table, ["tenant_id", "element_id"])
    # Les règles de la table du module s'appliquent aussi dans ce « exists » : la corbeille et les
    # portées, même ajoutées plus tard, valent ici sans être récrites. Rien n'est demandé à une
    # ligne qu'on ajoute : la clé étrangère s'en charge.
    ici = citer(table)
    op.execute(
        f"create policy element on {ici} as restrictive using (exists (select from {citer(de)} de "
        f"where de.tenant_id = {ici}.tenant_id and de.id = {ici}.element_id)) with check (true)"
    )


async def enregistrer_les_lignes[Ligne: DeLElement](
    session: AsyncSession,
    table: type[Ligne],
    element: UUID,
    champ: str,
    saisies: Sequence[BaseModel],
    liens: Mapping[str, Lien] | None = None,
    peut: Callable[[str], bool] | None = None,
    *,
    une_fois: str | None = None,
) -> None:
    """Donne à un élément les lignes saisies, dans leur ordre.

    Une ligne déjà là garde son identifiant, et n'est écrite que si elle change : le journal
    d'audit dit « a changé le prix du billet A12 », et non que tout a été refait. Celle qui n'est
    plus dans la saisie s'efface.

    À appeler après avoir écrit l'élément lui-même, dans la même transaction : deux personnes qui
    enregistrent en même temps passent alors l'une après l'autre.

    Args:
        session: Session de la base.
        table: Modèle de la table des lignes.
        element: L'élément.
        champ: Nom du champ dans le contrat, pour nommer ce qui est refusé.
        saisies: Les lignes, déjà contrôlées. « id » est celui d'une ligne à garder, ou None. Un
            identifiant qui n'est pas celui d'une ligne de cet élément compte comme None : un
            collègue vient de la retirer, et la personne veut la garder.
        liens: Les champs d'une ligne qui désignent un élément d'un autre module, par nom.
        peut: Dit si la personne a un droit. Obligatoire avec « liens ».
        une_fois: Champ dont la valeur ne se choisit qu'une fois, le même que pour
            « creer_les_lignes ».

    Raises:
        TypeError: « liens » est donné sans « peut » : rien ne serait contrôlé.
        SaisieRefuseeError: Une ligne désigne un élément que la personne ne peut pas choisir, ou
            déjà choisi. Elle nomme chaque champ par sa place, comme « billets.0.film ».
    """
    if une_fois is not None:
        _refuser_les_doublons(champ, saisies, une_fois)
    lues = await session.scalars(
        sa.select(table)
        .where(table.element_id == element)
        # Une ligne déjà lue dans cette demande a pu changer depuis.
        .execution_options(populate_existing=True)
    )
    restantes = {ligne.id: ligne for ligne in lues}
    # « pop » : le même identifiant deux fois ne garde qu'une ligne, et en ajoute une.
    gardees = [restantes.pop(id, None) if (id := _identifiant(s)) else None for s in saisies]
    if liens:
        if peut is None:
            raise TypeError(
                "« liens » demande aussi « peut », qui dit ce que la personne peut voir"
            )
        await _verifier_les_liens(session, champ, saisies, gardees, liens, peut)
    # Avant les ajouts : une ligne peut reprendre la place d'une autre, si l'équipe l'exige unique.
    for ligne in restantes.values():
        await session.delete(ligne)
    await session.flush()
    neuves: list[dict[str, Any]] = []
    for rang, (saisie, gardee) in enumerate(zip(saisies, gardees, strict=True)):
        valeurs = {**saisie.model_dump(exclude={"id"}), "element_id": element, "rang": rang}
        if gardee is None:
            neuves.append(valeurs)
        for nom, valeur in valeurs.items() if gardee else ():
            setattr(gardee, nom, valeur)
    await session.flush()
    if neuves:
        # D'un seul envoi : « session.add » en ferait un par ligne, pour relire son client.
        # Les champs vides s'écrivent aussi : sinon, il y aurait un envoi par façon de remplir.
        await session.execute(sa.insert(table), neuves, execution_options={"render_nulls": True})


def _refuser_les_doublons(champ: str, saisies: Sequence[BaseModel], une_fois: str) -> None:
    """Refuse une valeur déjà donnée par une ligne plus haut.

    Args:
        champ: Nom du champ dans le contrat.
        saisies: Les lignes.
        une_fois: Champ d'une ligne dont la valeur doit rester seule. Vide, il ne compte pas.

    Raises:
        SaisieRefuseeError: Une valeur y est deux fois.
    """
    vues: set[object] = set()
    refus: dict[str, str] = {}
    for rang, saisie in enumerate(saisies):
        valeur: object = getattr(saisie, une_fois)
        if valeur in vues:
            refus[f"{champ}.{rang}.{une_fois}"] = DEJA_CHOISI
        elif valeur is not None:
            vues.add(valeur)
    if refus:
        raise SaisieRefuseeError(refus)


def _identifiant(saisie: BaseModel) -> UUID | None:
    """Donne l'identifiant d'une ligne saisie.

    Args:
        saisie: La ligne.

    Returns:
        Son identifiant, ou None si elle est nouvelle.
    """
    return getattr(saisie, "id", None)


async def _verifier_les_liens(
    session: AsyncSession,
    champ: str,
    saisies: Sequence[BaseModel],
    gardees: Sequence[DeLElement | None],
    liens: Mapping[str, Lien],
    peut: Callable[[str], bool],
) -> None:
    """Contrôle ce que chaque ligne désigne, comme « verifier » le fait pour un élément.

    Args:
        session: Session de la base.
        champ: Nom du champ dans le contrat.
        saisies: Les lignes.
        gardees: Pour chacune, la ligne enregistrée qu'elle remplace, ou None.
        liens: Les champs qui sont des liens, par nom.
        peut: Dit si la personne a un droit.

    Raises:
        SaisieRefuseeError: Un lien au moins ne convient pas.
    """
    # Cent billets du même film ne le cherchent qu'une fois.
    liens = {nom: replace(lien, trouver=_une_fois(lien.trouver)) for nom, lien in liens.items()}
    refus: dict[str, str] = {}
    for rang, (saisie, gardee) in enumerate(zip(saisies, gardees, strict=True)):
        avant = gardee and {nom: getattr(gardee, nom) for nom in liens}
        try:
            await verifier(session, peut, liens, saisie, avant)
        except SaisieRefuseeError as refusee:
            refus |= {f"{champ}.{rang}.{nom}": raison for nom, raison in refusee.refus.items()}
    if refus:
        raise SaisieRefuseeError(refus)


def _une_fois(trouver: Trouver) -> Trouver:
    """Retient ce que « trouver » a déjà répondu.

    Args:
        trouver: Le « trouver » d'un lien.

    Returns:
        Une fonction qui répond la même chose, avec une requête par élément différent.
    """
    connus: dict[UUID, object | None] = {}

    async def chercher(session: AsyncSession, id: UUID) -> object | None:
        """Cherche un élément, s'il ne l'a pas déjà été.

        Args:
            session: Session de la base.
            id: L'élément.

        Returns:
            Ce que « trouver » en dit.
        """
        if id not in connus:
            connus[id] = await trouver(session, id)
        return connus[id]

    return chercher


async def lire_les_lignes[Ligne: DeLElement](
    session: AsyncSession, table: type[Ligne], elements: Sequence[UUID]
) -> list[list[Ligne]]:
    """Donne les lignes d'éléments, dans leur ordre.

    À appeler une fois pour toute une page : il y a une seule requête, quel que soit le nombre
    d'éléments.

    Args:
        session: Session de la base.
        table: Modèle de la table des lignes.
        elements: Les éléments, que la personne a le droit de voir. Pour ceux de la corbeille,
            appelez-la dans « ouvrir_la_corbeille » : leurs lignes se cachent avec eux.

    Returns:
        Pour chaque élément, dans le même ordre, ses lignes.
    """
    lignes: dict[UUID, list[Ligne]] = {element: [] for element in elements}
    if elements:
        lues = await session.scalars(
            sa.select(table)
            .where(table.element_id.in_(lignes))
            .order_by(table.element_id, table.rang, table.id)
            .execution_options(populate_existing=True)
        )
        for ligne in lues:
            lignes[ligne.element_id].append(ligne)
    return [lignes[element] for element in elements]
