"""Routes de la page « Travaux », décrites dans contrats/travaux.yaml."""

from collections.abc import Mapping
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.base.client import SessionDuClient
from app.comptes.acces import Moi, droit
from app.contrats.travaux import TravailSuivi, TravauxListe, Vue
from app.travaux import suivi
from app.travaux.droits import SUIVRE
from app.travaux.travail import Travail

routeur = APIRouter(prefix="/api/travaux")


def _connus(requete: Request) -> Mapping[str, Travail[Any]]:
    """Donne les travaux que l'application sait faire.

    Args:
        requete: La demande reçue.

    Returns:
        Les travaux, par nom.
    """
    return requete.app.state.ouvriers.connus


type Connus = Annotated[Mapping[str, Travail[Any]], Depends(_connus)]
"""Les travaux que l'application sait faire, par nom."""


@routeur.get("", operation_id="listerLesTravaux", dependencies=[droit(SUIVRE)])
async def lister_les_travaux(
    session: SessionDuClient,
    connus: Connus,
    voir: Vue = Vue.a_decider,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    nombre: Annotated[int, Query(ge=1, le=100)] = 50,
) -> TravauxListe:
    """Liste une page de travaux.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire.
        voir: Lesquels montrer.
        page: Numéro de la page.
        nombre: Nombre de travaux d'une page.

    Returns:
        La page.
    """
    return await suivi.lister(session, connus, voir, page, nombre)


@routeur.post("/{travail}/relance", operation_id="relancerUnTravail", dependencies=[droit(SUIVRE)])
async def relancer_un_travail(
    session: SessionDuClient, connus: Connus, moi: Moi, travail: UUID
) -> TravailSuivi:
    """Fait de nouveau, ou enfin, un travail en échec ou en retard.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire.
        moi: Qui le décide.
        travail: Le travail.

    Returns:
        Le travail, de nouveau dans la file.
    """
    return await suivi.relancer(session, connus, travail, moi.compte.id)


@routeur.post(
    "/{travail}/abandon", operation_id="abandonnerUnTravail", dependencies=[droit(SUIVRE)]
)
async def abandonner_un_travail(
    session: SessionDuClient, connus: Connus, moi: Moi, travail: UUID
) -> TravailSuivi:
    """Renonce à un travail qui attend, est en retard ou a échoué.

    Args:
        session: Session de la base.
        connus: Les travaux que l'application sait faire.
        moi: Qui le décide.
        travail: Le travail.

    Returns:
        Le travail, abandonné.
    """
    return await suivi.abandonner(session, connus, travail, moi.compte.id)
