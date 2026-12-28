"""Envois répétés : la même action demandée deux fois ne se fait qu'une fois.

Quand le réseau coupe avant la réponse, la personne ne sait pas si c'est enregistré, et
recommence. La page donne donc un numéro à chaque formulaire ouvert, dans l'en-tête
« Idempotency-Key ». Le premier envoi est gardé avec sa réponse ; un envoi du même numéro
reçoit cette réponse, et rien n'est refait.

Example:
    Une route qui ajoute une facture ::

        @routeur.post("", dependencies=[droit(MODIFIER)])
        async def ajouter(
            session: SessionDuClient, envoi: EnvoiDeLaPage, saisie: FactureSaisie
        ) -> Facture:
            return await envoi.une_fois(Facture, lambda: depot.ajouter(session, saisie))
"""

import hashlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Annotated
from uuid import UUID, uuid7

import sqlalchemy as sa
from fastapi import Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge
from app.base.client import SessionDuClient
from app.base.connexion import lire_l_arret
from app.comptes.acces import Moi
from app.comptes.modeles import Envoi
from app.erreurs import ProblemeError

DEJA_FAIT = "kora:envoi-deja-fait"
"""Genre du refus d'un numéro qui a déjà servi à autre chose."""

_PAS_FINI = (
    "Votre premier envoi n'est pas encore fini. Attendez une minute, puis recommencez ici : il ne "
    "sera pas fait deux fois."
)

GARDE = timedelta(hours=24)
"""Temps pendant lequel un envoi est reconnu. Ensuite, la personne regarde la liste."""


class EnvoiUnique:
    """L'envoi d'une page, avec de quoi ne le faire qu'une fois.

    Une route le reçoit par « EnvoiDeLaPage ».
    """

    def __init__(self, session: AsyncSession, compte: UUID, cle: UUID | None, demande: str) -> None:
        """Prépare l'envoi. Rien n'est lu ni écrit avant « une_fois ».

        Args:
            session: Session de la base, la même que celle du travail.
            compte: Compte de la personne.
            cle: Numéro donné par la page, ou None.
            demande: Empreinte de ce qui est demandé.
        """
        self._session = session
        self._compte = compte
        self._cle = cle
        self._demande = demande

    async def une_fois[Reponse: BaseModel](
        self, forme: type[Reponse], travail: Callable[[], Awaitable[Reponse]]
    ) -> Reponse:
        """Fait le travail, ou rend la réponse de la première fois.

        Le numéro et le travail sont validés ensemble : si l'un échoue, l'autre aussi, et le
        même numéro peut resservir.

        Args:
            forme: Type de la réponse, celui du contrat.
            travail: Ce qu'il faut faire. Il ne doit pas valider la session lui-même, ni agir
                hors de la base : un courriel parti ne se rattrape pas si la suite échoue.

        Returns:
            La réponse du travail. Sans numéro, le travail est toujours fait.

        Raises:
            ProblemeError: Ce numéro a déjà servi à autre chose (409), ou son premier envoi n'est
                pas fini (503).
        """
        if self._cle is None:
            return await travail()
        await self._oublier()
        reserve = await self._reserver(self._cle)
        if reserve is None:
            return forme.model_validate_json(await self._premiere_reponse(self._cle))
        reponse = await travail()
        await self._session.execute(
            sa.update(Envoi)
            .where(Envoi.id == reserve)
            .values(reponse=reponse.model_dump_json(by_alias=True))
        )
        return reponse

    async def _reserver(self, cle: UUID) -> UUID | None:
        """Garde le numéro, pour qu'il ne serve qu'une fois.

        Args:
            cle: Numéro de l'envoi.

        Returns:
            L'envoi gardé, ou None si ce numéro a déjà servi.

        Raises:
            ProblemeError: Son premier envoi n'est toujours pas fini : réponse 503. Dire que rien
                n'a été enregistré serait faux, et la personne recommencerait depuis le début.
            DBAPIError: PostgreSQL refuse autre chose.
        """
        try:
            # Si un envoi du même numéro est en cours, PostgreSQL attend ici qu'il finisse.
            return await self._session.scalar(
                insert(Envoi)
                .values(
                    id=uuid7(),
                    compte_id=self._compte,
                    cle=cle,
                    demande=self._demande,
                    cree_le=horloge.maintenant(),
                )
                .on_conflict_do_nothing(index_elements=["tenant_id", "compte_id", "cle"])
                .returning(Envoi.id)
            )
        except DBAPIError as erreur:
            arret = lire_l_arret(erreur)
            if arret is None or not arret.occupe:
                raise
            raise ProblemeError(503, _PAS_FINI) from None

    async def _premiere_reponse(self, cle: UUID) -> str:
        """Retrouve la réponse du premier envoi.

        Args:
            cle: Numéro de l'envoi.

        Returns:
            La réponse, en JSON.

        Raises:
            ProblemeError: Il demandait autre chose : réponse 409.
        """
        premier = (
            await self._session.execute(
                sa.select(Envoi.demande, Envoi.reponse).where(
                    Envoi.compte_id == self._compte, Envoi.cle == cle
                )
            )
        ).one()
        if premier.demande != self._demande:
            raise ProblemeError(
                409,
                "Votre premier envoi a bien été enregistré. Fermez cette fenêtre pour le "
                "retrouver, puis modifiez-le.",
                genre=DEJA_FAIT,
            )
        return premier.reponse

    async def _oublier(self) -> None:
        """Efface les envois trop vieux du client, pour que la table ne grossisse pas."""
        vieux = (
            sa.select(Envoi.id)
            .where(Envoi.cree_le < horloge.maintenant() - GARDE)
            # Un autre envoi s'occupe déjà de cette ligne : inutile de l'attendre.
            .with_for_update(skip_locked=True)
        )
        await self._session.execute(sa.delete(Envoi).where(Envoi.id.in_(vieux)))


async def _envoi(
    requete: Request,
    session: SessionDuClient,
    moi: Moi,
    cle: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> EnvoiUnique:
    """Prépare l'envoi de la demande.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Session de la personne.
        cle: Numéro donné par la page.

    Returns:
        L'envoi.
    """
    empreinte = hashlib.sha256(
        f"{requete.method} {requete.url.path}?{requete.url.query}\n".encode()
    )
    empreinte.update(await requete.body())
    return EnvoiUnique(session, moi.compte.id, cle, empreinte.hexdigest())


EnvoiDeLaPage = Annotated[EnvoiUnique, Depends(_envoi)]
"""À mettre dans les arguments d'une route qui crée quelque chose, ou qui agit : encaisser,
valider, relancer."""
