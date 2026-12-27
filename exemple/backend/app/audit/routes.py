"""Routes de la page « Journal », décrites dans contrats/journal.yaml."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime

from app.audit import lecture
from app.audit.droits import LIRE
from app.audit.lecture import Filtre
from app.base.client import SessionDuClient
from app.comptes.acces import Peut, droit
from app.comptes.connexion import ChampRefuseError, exiger_du_texte
from app.contrats.journal import GesteDuJournal, PageDuJournal, PersonnesDuJournal
from app.droits.catalogue import catalogue_de
from app.saisie import normaliser

routeur = APIRouter(prefix="/api/journal")


@routeur.get("", operation_id="lireLeJournal", dependencies=[droit(LIRE)])
async def lire_le_journal(
    requete: Request,
    session: SessionDuClient,
    peut: Peut,
    personne: UUID | None = None,
    source: Annotated[
        list[Annotated[str, Query(max_length=63)]] | None, Query(max_length=50)
    ] = None,
    geste: GesteDuJournal | None = None,
    depuis: AwareDatetime | None = None,
    jusqu_a: AwareDatetime | None = None,
    element: UUID | None = None,
    apres: UUID | None = None,
) -> PageDuJournal:
    """Donne une page du journal, les lignes les plus récentes d'abord.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        peut: Dit si la personne a un droit.
        personne: Compte de qui a agi.
        source: Tables à montrer.
        geste: Geste à montrer.
        depuis: Premier moment montré.
        jusqu_a: Moment où s'arrêter.
        element: Élément dont on veut l'histoire.
        apres: Dernière ligne déjà lue.

    Returns:
        La page.
    """
    for table in source or ():
        exiger_du_texte("source", table, place="query")
    filtre = Filtre(
        personne,
        source or (),
        geste,
        _en_utc("depuis", depuis),
        _en_utc("jusqu_a", jusqu_a),
        element,
    )
    declares = catalogue_de(requete.app).values()
    phrases = {declare.nom: declare.phrase for declare in declares}
    reserves = {d.champ for d in declares if d.champ and not peut(d.nom)}
    return await lecture.lire(session, filtre, apres, phrases, reserves=reserves)


def _en_utc(champ: str, moment: datetime | None) -> datetime | None:
    """Met un moment à l'heure universelle.

    Args:
        champ: Son nom dans l'adresse.
        moment: Le moment reçu.

    Returns:
        Le même moment.

    Raises:
        ChampRefuseError: Il sort du calendrier : le premier jour de l'an 1, à Tokyo, est encore
            la veille à Londres.
    """
    try:
        return moment and moment.astimezone(UTC)
    except OverflowError:
        raise ChampRefuseError(champ, "Cette date n'existe pas.", place="query") from None


@routeur.get("/personnes", operation_id="listerLesPersonnesDuJournal", dependencies=[droit(LIRE)])
async def lister_les_personnes(
    session: SessionDuClient,
    recherche: Annotated[str, Query(max_length=200)] = "",
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
) -> PersonnesDuJournal:
    """Liste les personnes à choisir dans le filtre.

    Args:
        session: Session de la base.
        recherche: Mots du nom ou de l'adresse, avec ou sans accents.
        page: Numéro de la page.

    Returns:
        La page.
    """
    exiger_du_texte("recherche", recherche, place="query")
    return await lecture.lister_les_personnes(session, normaliser(recherche), page)
