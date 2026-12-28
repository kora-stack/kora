"""Rendre un élément en PDF : la route ne fait que lire l'élément, et le donner."""

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, cast
from urllib.parse import quote
from uuid import UUID

import sqlalchemy as sa
from fastapi import Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import horloge
from app.base.client import SessionDuClient
from app.circuits.demandes import EN_PREPARATION, en_place, nommer_les_etats
from app.circuits.modeles import Decision
from app.comptes.modeles import Compte
from app.forme import Forme
from app.impression.document import Format, Impression, Validations
from app.impression.entete import Entete
from app.impression.rendu import Accord, Suivi, dessiner, nommer
from app.securite import POLITIQUE_D_UN_PDF

GENRE = "application/pdf"

_SANS_NOM = "Compte supprimé"
_INTERDITS = re.compile(r'[\\/:*?"<>|\s]+')
"""Signes qu'un nom de fichier refuse sous Windows, et espaces en trop."""


@dataclass(frozen=True, slots=True)
class _Lu:
    """Ce que la base donne pour un document, en plus de l'élément.

    Attributes:
        entete: Le haut du document.
        suivi: Où en est l'élément dans son circuit, ou None.
        le: Heure de l'impression, à l'heure du lieu.
    """

    entete: Entete
    suivi: Suivi | None
    le: datetime


async def fabriquer(
    session: AsyncSession, impression: Impression, element: Forme, format: Format | None = None
) -> bytes:
    """Fabrique le PDF d'un élément.

    Pour un travail de fond. Une route prend « SortiePdf », qui donne aussi au fichier son nom et
    rend la connexion pendant le dessin.

    Args:
        session: Session de la base. Rien n'y est enregistré.
        impression: Ce que le module imprime.
        element: L'élément, tel que « lire » de « depot.py » le rend.
        format: Le papier. None : celui de l'impression.

    Returns:
        Le PDF. Hors d'une demande, comme dans un travail de fond, les champs réservés y sont.
    """
    return await _dessiner_a_cote(
        impression, element, await _lire(session, impression, element), format
    )


async def _lire(session: AsyncSession, impression: Impression, element: Forme) -> _Lu:
    """Lit ce qu'il faut pour dessiner un document.

    Args:
        session: Session de la base.
        impression: Ce que le module imprime.
        element: L'élément.

    Returns:
        L'en-tête, les validations et l'heure.
    """
    suivi = None
    for piece in impression.pieces:
        if isinstance(piece, Validations):
            suivi = await _lire_le_suivi(session, piece, element)
    return _Lu(await impression.entete(session), suivi, horloge.au_lieu(horloge.maintenant()))


async def _dessiner_a_cote(
    impression: Impression, element: Forme, lu: _Lu, format: Format | None
) -> bytes:
    """Dessine un document dans un autre fil : les autres demandes n'attendent pas le calcul.

    Args:
        impression: Ce que le module imprime.
        element: L'élément.
        lu: Ce que la base a donné.
        format: Le papier. None : celui de l'impression.

    Returns:
        Le PDF.
    """
    return await asyncio.to_thread(
        dessiner, impression, element, lu.entete, le=lu.le, format=format, suivi=lu.suivi
    )


async def _lire_le_suivi(session: AsyncSession, piece: Validations, element: Forme) -> Suivi:
    """Lit où en est un élément, et qui l'a validé depuis son dernier envoi.

    Args:
        session: Session de la base.
        piece: Ce que le document en montre.
        element: L'élément.

    Returns:
        Son état, et les validations, de la première à la dernière. Aucune s'il est en
        préparation : ce qui a été validé avant ne vaut plus.
    """
    etats = nommer_les_etats(feminin=piece.feminin)
    identifiant: UUID = getattr(element, "id")  # noqa: B009 - toutes les formes ne l'ont pas
    demande = await en_place(session, piece.table, identifiant)
    if demande is None:
        return Suivi(etats[EN_PREPARATION])
    remplace = aliased(Compte)
    lues = await session.execute(
        sa.select(Compte.nom, remplace.nom, Decision.le)
        .select_from(Decision)
        .outerjoin(Compte, Compte.id == Decision.par)
        .outerjoin(remplace, remplace.id == Decision.a_la_place_de)
        .where(Decision.demande_id == demande.id, Decision.geste == "valide")
        .order_by(Decision.le, Decision.etape)
    )
    return Suivi(
        etats[demande.etat],
        tuple(
            Accord(
                f"{par or _SANS_NOM}, à la place de {absent}" if absent else par or _SANS_NOM,
                horloge.au_lieu(le),
            )
            for par, absent, le in lues
        ),
    )


class FabriqueDePdf:
    """Rend un élément en PDF à la personne de la demande. Une route prend « SortiePdf »."""

    def __init__(
        self,
        requete: Request,
        session: SessionDuClient,
        format: Annotated[Format | None, Query()] = None,
    ) -> None:
        """Prépare la sortie. Rien n'est encore lu.

        Args:
            requete: La demande, qui dit de quelle application elle est.
            session: Session de la base.
            format: Papier que l'adresse demande, comme « ?format=recu ». None : celui du module.
        """
        self._session = session
        self._format = format
        etat = requete.app.state
        if not hasattr(etat, "impressions"):
            # Un dessin à la fois : dix ensemble n'iraient pas plus vite, et prendraient les fils
            # dont le reste de l'application a besoin.
            etat.impressions = asyncio.Semaphore(1)
        self._tour = cast("asyncio.Semaphore", etat.impressions)

    async def rendre(self, impression: Impression, element: Forme) -> Response:
        """Rend le PDF d'un élément.

        Args:
            impression: Ce que le module imprime.
            element: L'élément. C'est à la route de contrôler que la personne peut le lire.

        Returns:
            Le document. Le navigateur l'ouvre, prêt à imprimer. La session de la demande est
            validée avant le dessin.

        Example:
            Dans « routes.py »::

                return await sortie.rendre(IMPRESSION, element)
        """
        lu = await _lire(self._session, impression, element)
        # Rend la connexion pendant l'attente et le dessin : la base n'en a qu'une quinzaine.
        await self._session.commit()
        async with self._tour:
            contenu = await _dessiner_a_cote(impression, element, lu, self._format)
        propre = _INTERDITS.sub(" ", f"{impression.titre} {nommer(impression, element)}").strip(
            " ."
        )[:120]
        fichier = quote(f"{propre}.pdf", safe="")
        return Response(
            contenu,
            media_type=GENRE,
            headers={
                "content-disposition": f"inline; filename*=UTF-8''{fichier}",
                "content-security-policy": POLITIQUE_D_UN_PDF,
            },
        )


SortiePdf = Annotated[FabriqueDePdf, Depends(FabriqueDePdf)]
"""À mettre dans les arguments d'une route qui rend un document à imprimer."""
