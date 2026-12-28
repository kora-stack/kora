"""Donner la liste d'un module dans un fichier Excel.

La route d'un module lit sa liste ; le reste est ici : les limites, le fichier, et la trace dans le
journal d'audit. Emporter mille patients dans un fichier n'est pas en lire un.

La liste se lit par paquets, un seul export à la fois : les autres pages répondent pendant ce temps.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated, Protocol, cast
from urllib.parse import quote

from fastapi import Depends, Request
from fastapi.responses import Response

from app.base.client import SessionDuClient
from app.comptes.acces import Moi
from app.comptes.trace import tracer
from app.erreurs import ProblemeError
from app.forme import Forme
from app.tableur.classeur import Classeur

NOMBRE_MAXIMAL = 10_000
"""Éléments d'un fichier, au plus. Au-delà, sa fabrication gênerait les autres personnes."""

LIGNES_MAXIMALES = 50_000
"""Lignes de ces éléments, au plus, comme les billets de toutes les séances."""

PAQUET = 500
"""Éléments lus à la fois. Entre deux paquets, l'application répond aux autres demandes."""

GENRE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
"""Genre d'un fichier Excel, pour un navigateur."""


class Liste(Protocol):
    """Une page d'une liste, telle que le contrat de chaque module la décrit."""

    @property
    def total(self) -> int:
        """Nombre d'éléments de toute la liste."""
        ...

    @property
    def elements(self) -> Sequence[Forme]:
        """Ceux de la page."""
        ...


class FabriqueExcel:
    """Fabrique un fichier Excel pour la personne de la demande. Une route prend « SortieExcel »."""

    def __init__(self, requete: Request, session: SessionDuClient, moi: Moi) -> None:
        """Prépare la fabrique.

        Args:
            requete: La demande, qui dit de quelle application elle est.
            session: Session de la base.
            moi: Session de la personne.
        """
        self._session = session
        self._moi = moi
        etat = requete.app.state
        if not hasattr(etat, "exports"):
            # Un fichier à la fois : dix ensemble prendraient toute la mémoire du serveur.
            etat.exports = asyncio.Semaphore(1)
        self._tour = cast("asyncio.Semaphore", etat.exports)

    async def rendre(
        self, classeur: Classeur, lire: Callable[[int, int], Awaitable[Liste]]
    ) -> Response:
        """Met une liste dans un fichier Excel, et le note au journal d'audit.

        Args:
            classeur: Ce que le module y met.
            lire: Lit une page de la liste, avec la recherche en cours. Elle reçoit le nombre
                d'éléments d'une page, puis le numéro de celle à lire.

        Returns:
            Le fichier. La session de la demande est validée avant et après la lecture.

        Raises:
            ProblemeError: Il y a trop d'éléments, ou trop de lignes : réponse 422, qui dit combien.

        Example:
            Dans « routes.py »::

                return await sortie.rendre(
                    EXCEL, lambda nombre, page: depot.lister(session, recherche, nombre, page)
                )
        """
        # Rend la connexion pendant l'attente, puis pendant l'écriture : la base n'en a qu'une
        # quinzaine pour tout le monde.
        await self._session.commit()
        async with self._tour:
            elements = await self._lire(classeur, lire)
            await self._session.commit()
            contenu = await asyncio.to_thread(classeur.ecrire, elements)
        # Les mots cherchés n'y sont pas : c'est souvent le nom d'une personne.
        pluriel = "s" if len(elements) > 1 else ""
        fait = f"Export Excel de « {classeur.titre} » : {len(elements)} élément{pluriel}"
        await tracer(self._session, self._moi.compte, fait)
        nom = quote(f"{classeur.titre}.xlsx", safe="")
        return Response(
            contenu,
            media_type=GENRE,
            headers={"content-disposition": f"attachment; filename*=UTF-8''{nom}"},
        )

    async def _lire(
        self, classeur: Classeur, lire: Callable[[int, int], Awaitable[Liste]]
    ) -> list[Forme]:
        """Lit toute la liste, paquet par paquet.

        Args:
            classeur: Ce que le module y met.
            lire: Lit une page de la liste.

        Returns:
            Les éléments.

        Raises:
            ProblemeError: Il y en a trop, ou trop de lignes : réponse 422.
        """
        # Toutes les pages voient la base au même instant : sinon, un élément supprimé pendant la
        # lecture en ferait sauter un autre, à la limite de deux pages.
        await self._session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        elements: list[Forme] = []
        lignes, page = 0, 1
        while True:
            liste = await lire(PAQUET, page)
            if liste.total > NOMBRE_MAXIMAL:
                raise ProblemeError(422, _trop(liste.total, "éléments", NOMBRE_MAXIMAL))
            elements += liste.elements
            lignes += sum(classeur.compter_les_lignes(element) for element in liste.elements)
            if lignes > LIGNES_MAXIMALES:
                raise ProblemeError(422, _trop(None, "lignes", LIGNES_MAXIMALES))
            if len(liste.elements) < PAQUET or len(elements) >= liste.total:
                return elements
            page += 1


SortieExcel = Annotated[FabriqueExcel, Depends(FabriqueExcel)]
"""À mettre dans les arguments d'une route qui rend un fichier Excel."""


def _trop(total: int | None, quoi: str, limite: int) -> str:
    """Explique qu'une liste ne tient pas dans un fichier.

    Args:
        total: Combien il y en a, ou None si le compte s'est arrêté à la limite.
        quoi: Ce qui est compté, comme « éléments ».
        limite: Combien un fichier en prend.

    Returns:
        La phrase, avec quoi faire.
    """
    ecrite = f"{limite:,}".replace(",", "\u202f")
    combien = "trop de" if total is None else f"{total:,}".replace(",", "\u202f")
    return (
        f"Cette liste a {combien} {quoi}, et un fichier en prend {ecrite} au plus. "
        "Cherchez d'abord ce qu'il vous faut, puis exportez."
    )
