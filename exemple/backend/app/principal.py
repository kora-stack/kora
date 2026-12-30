"""Assemblage de l'application : l'API, puis les pages.

Les deux sont créées séparément, puis réunies. Un test peut ainsi ajouter une
route à l'API avant l'assemblage.
"""

import asyncio
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp

from app import alertes, departs, erreurs, horloge, recherche_rapide, services, systeme
from app.activite import Activite, titres_de_l_api, titres_des_pages
from app.audit import droits as droits_du_journal
from app.audit import routes as routes_du_journal
from app.base.connexion import Base, OuvrirSession
from app.base.portees import Limites
from app.carnet import DOSSIER, Carnet
from app.circuits import departs as circuits_de_depart
from app.circuits import routes as routes_des_circuits
from app.circuits.avis import Avis
from app.circuits.demandes import AVIS
from app.circuits.regles import Regles
from app.compression import PagesCompressees
from app.comptes import (
    acces,
    routes,
    routes_cles,
    routes_equipes,
    routes_personnes,
    routes_roles,
    routes_utilisateurs,
)
from app.comptes.departs import poser_les_roles, signaler_les_ecarts
from app.comptes.droits import DROITS
from app.comptes.oubli import OUBLI
from app.courriel.poste import POSTE, Poste
from app.droits.catalogue import Catalogue, declarer
from app.droits.politique import Politiques
from app.fichiers import antivirus, place
from app.fichiers.rangement import Attente, Disque
from app.fichiers.stockage import Stockage, annoncer
from app.front import Aiguillage, creer_front
from app.installable import droits as droits_de_l_icone
from app.installable import gestion as gestion_de_l_icone
from app.installable import routes as routes_installables
from app.module import Module, reunir
from app.modules import registre
from app.personnes import droits as droits_des_personnes
from app.personnes import effacement
from app.personnes import routes as routes_des_personnes
from app.personnes.effaces import FICHIER, Registre
from app.personnes.restes import Restes
from app.reglages import Reglages
from app.secours.fichiers import Fichiers
from app.secours.mode import Secours
from app.secours.tenue import Tenue
from app.securite import Protection, politiques_des_pages
from app.travaux import droits as droits_des_travaux
from app.travaux import routes as routes_des_travaux
from app.travaux.ouvriers import Ouvriers


def creer_api(reglages: Reglages, modules: Sequence[Module] | None = None) -> FastAPI:
    """Crée l'API, avec les routes du socle puis celles de chaque module.

    Un nouveau module n'a rien à changer ici : « kora gen » l'inscrit dans
    app/modules/registre.py.

    Args:
        reglages: Réglages de l'application.
        modules: Modules à brancher, ceux du registre par défaut. Un test du socle donne
            une suite vide.

    Returns:
        L'API seule, dont les erreurs ont déjà la forme commune.

    Raises:
        DroitMalDeclareError: Un module déclare mal un droit ou son circuit de validation, ou sa
            recherche rapide demande un droit qui n'existe pas ; l'application ne démarre pas.
        TravailMalDeclareError: Deux modules donnent le même nom à un travail de fond.
    """
    base = Base(reglages.base)
    catalogue = Catalogue()
    politiques = Politiques(catalogue)
    fichiers = Fichiers(reglages.donnees / "secours", reglages.secret) if reglages.donnees else None
    secours = Secours(politiques, fichiers)
    tenue = Tenue(base, politiques, fichiers, secours)

    effaces = Registre(reglages.donnees / FICHIER) if reglages.donnees else None

    async def reprendre(ouvrir: OuvrirSession) -> set[UUID]:
        """Reporte dans la base ce qui s'est passé sans elle, puis refait les copies.

        Une base restaurée a aussi oublié les derniers effacements : ils sont refaits d'abord.

        Args:
            ouvrir: Ouvre une session de la base chez un client.

        Returns:
            Les clients chez qui il reste à faire, car ils sont fermés.
        """
        fermes: set[UUID] = set()
        if effaces is not None:
            fermes |= await effacement.reprendre(ouvrir, effaces)
            restes.reveil.set()
        fermes |= await secours.finir(ouvrir)
        tenue.tout_reprendre()
        return fermes

    base.au_retour = reprendre
    # Côte à côte : un fichier reçu se déplace alors sans être recopié.
    joints = reglages.donnees / "fichiers" if reglages.donnees else None
    attente = Attente(joints / "attente") if joints else None
    stockage = Stockage(reglages.stockage) if reglages.stockage else None
    controle = antivirus.Controle(
        antivirus.trouver(
            reglages.clamav,
            surveille=attente.dossier if attente and reglages.antivirus == "systeme" else None,
        ),
        reglages.antivirus,
        developpement=reglages.developpement,
    )
    veille = antivirus.Veille(controle, reglages.donnees)
    # Pour la surveillance en direct, et pour dire pourquoi une page est lente.
    base.chronometrer()
    carnet = Carnet(
        reglages.donnees / DOSSIER if reglages.donnees else None,
        reglages.version,
        toujours=reglages.developpement,
    )

    @asynccontextmanager
    async def vie(_: FastAPI) -> AsyncGenerator[None]:
        """Ouvre la base au démarrage et la ferme à l'arrêt.

        Args:
            _: L'API, inutile ici.

        Yields:
            Rien ; l'application sert ses demandes pendant ce temps.

        Raises:
            IsolationIncompleteError: La base ne sépare pas les clients ; le serveur
                refuse alors de démarrer.
        """
        carnet.demarrer()
        await base.ouvrir()
        await tenue.demarrer()
        if attente is not None:
            await asyncio.to_thread(attente.vider)
        if reglages.donnees is not None:
            await place.noter(
                reglages.donnees,
                reglages.place_par_client,
                reglages.stockage.adresse if reglages.stockage else None,
            )
        await veille.demarrer()
        restes.demarrer()
        ouvriers.demarrer()
        # À part : un stockage qui démarre met quinze secondes à savoir écrire.
        essai = asyncio.create_task(annoncer(stockage)) if stockage else None
        yield
        if essai is not None:
            essai.cancel()
        await ouvriers.arreter()
        await restes.arreter()
        await veille.arreter()
        await tenue.arreter()
        await base.fermer()
        await asyncio.to_thread(carnet.arreter)

    # Les pages de documentation de FastAPI chargent des fichiers depuis
    # Internet, et montreraient toute l'API à un visiteur : elles sont coupées.
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=vie)
    # Les routes les retrouvent par « SessionDuClient » (app/base/client.py).
    api.state.base, api.state.reglages = base, reglages
    # Les droits que chaque module déclare, et les règles de chaque client.
    api.state.droits, api.state.politiques = catalogue, politiques
    api.state.secours, api.state.tenue = secours, tenue
    # None sans dossier de données : un envoi est alors refusé, avec la raison.
    api.state.attente = attente
    api.state.rangement = stockage or (joints and Disque(joints / "ranges"))
    restes = Restes(base, api.state.rangement)
    api.state.antivirus = controle
    # None sans dossier de données : une base restaurée montrerait de nouveau les fiches effacées.
    api.state.effaces = effaces
    # Un test y attend que tout soit écrit.
    api.state.carnet = carnet
    erreurs.installer(api, reglages, carnet)
    api.include_router(systeme.routeur)
    api.include_router(routes_installables.routeur)
    declarer(api, "Utilisateurs", DROITS)
    api.include_router(routes.routeur)
    api.include_router(routes_cles.routeur)
    api.include_router(routes_utilisateurs.routeur)
    api.include_router(routes_roles.routeur)
    api.include_router(routes_equipes.routeur)
    api.include_router(routes_personnes.routeur)
    declarer(api, "Journal", droits_du_journal.DROITS)
    api.include_router(routes_du_journal.routeur)
    declarer(api, "Données personnelles", droits_des_personnes.DROITS)
    api.include_router(routes_des_personnes.routeur)
    declarer(api, "Travaux", droits_des_travaux.DROITS)
    api.include_router(routes_des_travaux.routeur)
    declarer(api, "Application", droits_de_l_icone.DROITS)
    api.include_router(gestion_de_l_icone.routeur)
    declarer(api, "Alertes", alertes.DROITS)
    api.include_router(alertes.routeur)
    branches = registre.MODULES if modules is None else modules
    poste = Poste(reglages)
    horloge.regler_le_lieu(reglages.fuseau)
    services.regler(reglages.services)
    services.prevenir(developpement=reglages.developpement)
    base.abonnements = reunir(branches)
    for module in branches:
        declarer(api, module.titre, module.droits)
        api.include_router(module.routeur)
    recherche_rapide.installer(api, branches)
    circuits = routes_des_circuits.installer(api, branches)
    avis = Avis(circuits, politiques)
    base.apports = {POSTE: poste, AVIS: avis.arriver}
    travaux = [poste.travail, OUBLI, avis.travail]
    travaux += [travail for module in branches for travail in module.travaux]
    # Un test du socle, sans les modules du projet, n'a ni leurs rôles, ni leurs circuits.
    de_depart: Mapping[str, Limites] = departs.ROLES if modules is None else {}
    a_regler: Mapping[str, Regles] = departs.CIRCUITS if modules is None else {}

    # Les pages « Rôles » et « Circuits » les comparent à ceux du client.
    api.state.roles_de_depart, api.state.circuits_de_depart = de_depart, a_regler

    laisses: set[tuple[UUID, str]] = set()

    async def accueillir(session: AsyncSession) -> None:
        """Pose chez un client les rôles et les circuits de départ qui lui manquent.

        Avec « kora dev », dit aussi lesquels ne suivent plus roles.yaml et circuits.yaml.

        Args:
            session: Session de la base, ouverte sur lui.
        """
        await poser_les_roles(session, catalogue, de_depart)
        # Ensuite seulement : une étape nomme ces rôles.
        await circuits_de_depart.poser_les_circuits(session, circuits, a_regler, laisses)
        if reglages.developpement:
            await signaler_les_ecarts(session, catalogue, de_depart)
            await circuits_de_depart.signaler_les_ecarts(session, a_regler)

    ouvriers = Ouvriers(
        base,
        travaux,
        reglages.fuseau,
        garder=reglages.developpement,
        carnet=carnet,
        plusieurs=reglages.resolution != "aucune",
        accueil=accueillir,
    )
    # Un test y appelle « tout_faire », et la page y lit le titre de chaque travail.
    api.state.ouvriers = ouvriers
    # Le nom de chaque partie de l'API, pour la surveillance en direct.
    api.state.titres = titres_de_l_api(branches)
    base.verrous = {table: (c.nom, c.champ) for table, c in circuits.items()}
    base.portees = [droit.nom for droit in catalogue.values() if droit.portee]
    base.reserves = {droit.nom: droit.champ for droit in catalogue.values() if droit.champ}
    return api


def assembler(api: FastAPI, reglages: Reglages) -> ASGIApp:
    """Ajoute à l'API les pages du front compilé, et protège le tout.

    Args:
        api: API rendue par « creer_api ».
        reglages: Réglages de l'application. En développement, les pages ne sont
            pas ajoutées : Next.js les sert lui-même.

    Returns:
        L'application entière, prête à être servie.

    Raises:
        AccesNonDitError: Une route ne dit pas qui peut s'en servir, ou demande un droit
            inconnu.
        FrontAbsentError: Le front n'est pas compilé, hors développement.
        ValueError: SOURCES_EXTERIEURES, dans app/projet.py, est mal remplie.
    """
    acces.verifier(api)
    if reglages.developpement:
        # Les pages reçoivent leur politique de Next.js (frontend/next.config.ts).
        return Protection(Aiguillage(api, None), reglages, {})
    # Lève une erreur si le front n'est pas compilé : mieux vaut refuser de
    # démarrer que servir une application sans pages.
    pages = creer_front(reglages.front)
    erreurs.installer(pages, reglages, api.state.carnet)
    servies = routes_installables.IconeDuClient(PagesCompressees(pages, reglages.front), api)
    aiguillage = Aiguillage(api, servies)
    entiere = Protection(aiguillage, reglages, politiques_des_pages(reglages.front))
    if not reglages.activite:
        return entiere
    return Activite(entiere, api.state.titres, titres_des_pages(reglages.front))


def creer(reglages: Reglages) -> ASGIApp:
    """Crée l'application entière.

    C'est la fonction à appeler pour servir l'application. Un test qui ajoute des
    routes appelle plutôt « creer_api », puis « assembler ».

    Args:
        reglages: Réglages de l'application.

    Returns:
        L'application prête à être servie.

    Raises:
        AccesNonDitError: Une route ne dit pas qui peut s'en servir.
        FrontAbsentError: Le front n'est pas compilé, hors développement.
    """
    return assembler(creer_api(reglages), reglages)
