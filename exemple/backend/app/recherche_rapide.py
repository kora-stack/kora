"""Recherche rapide : la route de Ctrl+K, décrite dans contrats/recherche_rapide.yaml.

Une seule demande cherche dans tous les modules que la personne peut lire. Chacun dit comment, dans
son __init__.py, par « Recherche » (app/module.py) : le socle ne connaît aucune de leurs tables.
"""

import logging
from collections.abc import Iterable, Sequence
from typing import Annotated, cast

import sqlalchemy as sa
from fastapi import APIRouter, FastAPI, Query, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.client import SessionDuClient
from app.base.connexion import est_une_perte
from app.base.recherche import Trouve
from app.comptes.acces import Peut, connecte
from app.comptes.connexion import exiger_du_texte
from app.contrats.recherche_rapide import ElementTrouve, Resultats, ResultatsDuModule
from app.droits.catalogue import DroitMalDeclareError, catalogue_de
from app.module import Module, Recherche
from app.saisie import normaliser

PAR_MODULE = 3
"""Éléments montrés par module : au-delà, la personne cherche dans la page du module."""

DUREE = 5
"""Secondes laissées à chaque requête d'un module. Au-delà, il est dit absent."""

journal = logging.getLogger("app")

routeur = APIRouter()


def installer(api: FastAPI, modules: Iterable[Module]) -> None:
    """Ajoute la recherche rapide à l'API. « creer_api » s'en charge.

    Args:
        api: L'API, dont les droits sont déjà déclarés.
        modules: Les modules branchés.

    Raises:
        DroitMalDeclareError: Un module demande un droit qui n'existe pas. Sans ce refus, personne
            n'y trouverait jamais rien, et rien ne le dirait.
    """
    cherches = [module for module in modules if module.recherche]
    droits = catalogue_de(api)
    for module in cherches:
        if module.recherche and module.recherche.droit not in droits:
            raise DroitMalDeclareError(
                f"Recherche rapide du module {module.titre} : aucun module ne déclare le droit "
                f"« {module.recherche.droit} »."
            )
    api.state.cherches = cherches
    api.include_router(routeur)


@routeur.get("/api/recherche-rapide", operation_id="chercherPartout", dependencies=[connecte()])
async def chercher_partout(
    requete: Request,
    session: SessionDuClient,
    peut: Peut,
    recherche: Annotated[str, Query(min_length=2, max_length=200)],
) -> Resultats:
    """Cherche dans tous les modules que la personne peut lire.

    La session est celle des listes : PostgreSQL ne rend que les éléments de son client, et ceux
    que la portée de ses rôles lui laisse voir.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        peut: Dit si la personne a un droit.
        recherche: Mots à trouver.

    Returns:
        Ce qui a été trouvé, où l'on a cherché, et les modules qui n'ont pas pu répondre.
    """
    exiger_du_texte("recherche", recherche, place="query")
    voulue = normaliser(recherche)
    resultats: list[ResultatsDuModule] = []
    cherches: list[str] = []
    absents: list[str] = []
    await session.execute(sa.text(f"set local statement_timeout = '{DUREE}s'"))
    # Des espaces seuls : aucun mot à chercher, et tout conviendrait.
    for module in cast("list[Module]", requete.app.state.cherches) if voulue else ():
        if not module.recherche or not peut(module.recherche.droit):
            continue
        trouves = await _demander(session, module.titre, module.recherche, voulue)
        (absents if trouves is None else cherches).append(module.titre)
        if trouves:
            resultats.append(
                ResultatsDuModule(
                    titre=module.titre,
                    adresse=module.recherche.adresse,
                    elements=[
                        ElementTrouve(id=trouve.id, nom=trouve.nom, detail=trouve.detail)
                        for trouve in trouves[:PAR_MODULE]
                    ],
                    suite=len(trouves) > PAR_MODULE,
                )
            )
    return Resultats(modules=resultats, cherches=cherches, absents=absents)


async def _demander(
    session: AsyncSession, titre: str, recherche: Recherche, voulue: str
) -> Sequence[Trouve] | None:
    """Cherche dans un module. Son erreur ne prive pas la personne de ce que trouvent les autres.

    Args:
        session: Session de la base.
        titre: Nom du module, pour le journal du serveur.
        recherche: Ce que le module a déclaré.
        voulue: Mots à trouver.

    Returns:
        Les éléments, ou None si le module n'a pas pu répondre.

    Raises:
        Exception: La base est perdue : les autres modules ne répondraient pas non plus.
    """
    try:
        # À part : une requête refusée fermerait la transaction aux modules suivants.
        async with session.begin_nested():
            # Un de plus que ce qui est montré : il dit s'il y en a d'autres, sans les compter.
            return await recherche.chercher(session, voulue, PAR_MODULE + 1)
    except Exception as erreur:
        if isinstance(erreur, SQLAlchemyError) and est_une_perte(erreur):
            raise
        journal.error(
            "✗ Recherche rapide : le module « %s » n'a pas pu répondre", titre, exc_info=erreur
        )
        return None
