"""Routes de la page « Données personnelles », décrites dans contrats/donnees_personnelles.yaml."""

import asyncio
import errno
import logging
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.responses import FileResponse, Response

from app import horloge
from app.base.audit import noter
from app.base.client import SessionDuClient
from app.base.isolation import champs_reserves
from app.comptes.acces import Moi, Peut, droit
from app.comptes.connexion import exiger_du_texte
from app.contrats.donnees_personnelles import (
    ChampPersonnel,
    FichePersonnelle,
    FichesChoisies,
    FichesEffacees,
    FichesTrouvees,
    FichierPersonnel,
    PersonneCherchee,
)
from app.droits.catalogue import catalogue_de
from app.erreurs import ProblemeError
from app.fichiers.envoi import expliquer
from app.fichiers.rangement import (
    Attente,
    PlusDePlaceError,
    Rangement,
    RangementIndisponibleError,
)
from app.personnes import dossier, effacement, recherche
from app.personnes.droits import CHERCHER, EFFACER
from app.personnes.effaces import Registre
from app.personnes.recherche import Fiche, Fouille
from app.saisie import normaliser

PLEIN = "Le disque du serveur est presque plein. Prévenez l'administrateur."
REFUSE = (
    "Le module « {titre} » refuse un champ vide ou « Effacé ». Rien n'a été effacé. Prévenez "
    "l'administrateur."
)
CHANGEE = "Une fiche choisie n'existe plus. Cherchez de nouveau."

journal = logging.getLogger("app")

_MARGE = 1_048_576
"""Octets de plus que les fichiers : les deux documents, et l'index du dossier."""

routeur = APIRouter(prefix="/api/donnees-personnelles")


@routeur.post("/recherche", operation_id="chercherUnePersonne", dependencies=[droit(CHERCHER)])
async def chercher_une_personne(
    requete: Request, session: SessionDuClient, peut: Peut, saisie: PersonneCherchee
) -> FichesTrouvees:
    """Cherche une personne dans les champs personnels de tous les modules.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        peut: Dit si la personne a un droit.
        saisie: Mots à trouver.

    Returns:
        Les fiches, et tout ce qui empêche la réponse d'être entière.
    """
    exiger_du_texte("recherche", saisie.recherche)
    fouilles = await _fouilles(requete, session, peut)
    trouvees = await recherche.chercher(session, fouilles, normaliser(saisie.recherche))
    return FichesTrouvees(
        fiches=[_montrer(fiche) for fiche in trouvees.fiches],
        suites=[*trouvees.suites],
        absents=[*trouvees.absents],
        reserves=[champ for fouille in fouilles for champ in fouille.reserves],
    )


@routeur.post(
    "/dossier",
    operation_id="remettreLesDonnees",
    response_class=Response,
    dependencies=[droit(CHERCHER, preuve=True)],
)
async def remettre_les_donnees(
    requete: Request, session: SessionDuClient, peut: Peut, moi: Moi, choix: FichesChoisies
) -> Response:
    """Réunit des fiches dans un dossier compressé.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        peut: Dit si la personne a un droit.
        moi: Qui le demande.
        choix: Les fiches.

    Returns:
        Le dossier, effacé du serveur une fois envoyé.

    Raises:
        ProblemeError: Une fiche n'existe plus : 404. Le stockage ne répond pas : 503. Le disque du
            serveur est plein : 507.
    """
    fouilles = await _fouilles(requete, session, peut)
    voulues = {(fiche.source, fiche.id) for fiche in choix.fiches}
    fiches = await recherche.relire(session, fouilles, voulues)
    if fiches is None:
        raise ProblemeError(404, CHANGEE)
    client = moi.compte.tenant_id
    # Rend la connexion avant de lire des fichiers parfois longs.
    await session.commit()
    attente = cast("Attente | None", requete.app.state.attente)
    try:
        chemin = _place(attente, fiches)
    except PlusDePlaceError:
        raise ProblemeError(507, PLEIN) from None
    try:
        await dossier.composer(
            fiches,
            chemin,
            cast("Rangement | None", requete.app.state.rangement),
            client,
            horloge.maintenant(),
            [champ for fouille in fouilles for champ in fouille.reserves],
        )
        # Une fois le dossier prêt, et avant de l'envoyer : le journal ne dit pas « téléchargées »
        # quand rien n'est parti, et rien ne part sans lui.
        s = "s" * (len(fiches) > 1)
        await noter(
            session, f"Données d'une personne téléchargées : {len(fiches)} fiche{s}", moi.compte
        )
        await session.commit()
    except BaseException as erreur:
        Attente.oublier(chemin)
        if isinstance(erreur, RangementIndisponibleError):
            raise ProblemeError(
                503, expliquer(erreur, "Le dossier n'a pas pu être préparé.")
            ) from None
        if isinstance(erreur, OSError) and erreur.errno in {errno.ENOSPC, errno.EDQUOT}:
            raise ProblemeError(507, PLEIN) from None
        raise
    return FileResponse(
        chemin,
        media_type="application/zip",
        filename="donnees-personnelles.zip",
        headers={"cache-control": "private, no-store"},
        background=BackgroundTask(Attente.oublier, chemin),
    )


@routeur.post(
    "/effacement",
    operation_id="effacerUnePersonne",
    dependencies=[droit(EFFACER, avec=CHERCHER, preuve=True)],
)
async def effacer_une_personne(
    requete: Request, session: SessionDuClient, moi: Moi, choix: FichesChoisies
) -> FichesEffacees:
    """Vide les champs personnels de fiches, et supprime leurs fichiers.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        moi: Qui le demande.
        choix: Les fiches.

    Returns:
        Combien de fiches, et combien de fichiers le stockage garde encore.

    Raises:
        ProblemeError: Une fiche n'existe plus : 404. Un module refuse un champ vide : 409. Rien n'a
            alors été effacé.
    """
    client = moi.compte.tenant_id
    voulues = {(fiche.source, fiche.id) for fiche in choix.fiches}
    # Tous les champs, même réservés : elle les vide sans les lire.
    fouilles = await recherche.ou_chercher(session, ())
    try:
        efface = await effacement.effacer(session, client, fouilles, voulues)
    except effacement.RefuseError as refus:
        journal.exception("✗ Données personnelles : %s", refus)
        titre = refus.fouille.mots.titre
        raise ProblemeError(409, REFUSE.format(titre=titre)) from None
    if efface is None:
        raise ProblemeError(404, CHANGEE)
    s = "s" * (len(voulues) > 1)
    await noter(session, f"Données d'une personne effacées : {len(voulues)} fiche{s}", moi.compte)
    # La base d'abord : un fichier supprimé ne reviendrait pas si elle refusait le reste.
    await session.commit()
    registre = cast("Registre | None", requete.app.state.effaces)
    await asyncio.to_thread(effacement.inscrire, registre, efface.effacements)
    restants = await effacement.supprimer_les_fichiers(
        session,
        cast("Rangement | None", requete.app.state.rangement),
        client,
        efface.fichiers,
    )
    return FichesEffacees(fiches=len(voulues), fichiers_restants=restants)


def _place(attente: Attente | None, fiches: Sequence[Fiche]) -> Path:
    """Choisit où fabriquer le dossier.

    Args:
        attente: Dossier des envois. None : l'application ne garde pas de fichiers.
        fiches: Les fiches à y mettre.

    Returns:
        Son emplacement, que les autres comptes du serveur ne lisent pas.
    """
    if attente is None:
        fichier, chemin = tempfile.mkstemp(prefix="kora-")
        os.close(fichier)
        return Path(chemin)
    tailles = [fichier.taille for fiche in fiches for fichier in fiche.fichiers]
    # Chaque fichier est d'abord copié à côté du dossier.
    return attente.ouvrir(sum(tailles) + max(tailles, default=0) + _MARGE)


async def _fouilles(requete: Request, session: AsyncSession, peut: Peut) -> list[Fouille]:
    """Trouve où chercher, selon ce que la personne a le droit de voir.

    Args:
        requete: La demande reçue.
        session: Session de la base.
        peut: Dit si la personne a un droit.

    Returns:
        Les tables.
    """
    droits = catalogue_de(requete.app)
    # La base aussi : elle garde le champ d'un module que l'application n'a plus, ou dont le droit a
    # oublié « champ ».
    poses = await (await session.connection()).run_sync(champs_reserves)
    declares = {(declare.nom, declare.champ) for declare in droits.values() if declare.champ}
    reserves = {champ for nom, champ in poses | declares if nom not in droits or not peut(nom)}
    return await recherche.ou_chercher(session, reserves)


def _montrer(fiche: Fiche) -> FichePersonnelle:
    """Met une fiche dans la forme du contrat.

    Args:
        fiche: La fiche.

    Returns:
        Ce que la page en montre.
    """
    mots = fiche.fouille.mots
    return FichePersonnelle(
        source=fiche.fouille.table,
        id=fiche.id,
        module=mots.titre,
        nom=None if fiche.fouille.nom is None else fiche.nom or "Sans nom",
        supprimee=fiche.supprimee,
        champs=[
            ChampPersonnel(libelle=mots.libelle(colonne), valeur=mots.ecrire(colonne, valeur))
            for colonne, valeur in fiche.valeurs.items()
        ],
        fichiers=[
            FichierPersonnel(libelle=mots.libelle(fichier.champ), nom=fichier.nom)
            for fichier in fiche.fichiers
        ],
    )
