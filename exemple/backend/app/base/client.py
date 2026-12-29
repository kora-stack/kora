"""Client d'une demande : à qui sont les données qu'elle peut toucher.

Le client se lit dans l'adresse (« acme.exemple.ci »), dans un en-tête, ou c'est
toujours le même, selon la réponse donnée à « kora new ». Ce choix est dans
app/projet.py.

Trouver le client ne dit pas que le visiteur en fait partie : c'est le rôle de la
connexion et des droits.
"""

import ipaddress
import re
from collections.abc import AsyncGenerator, Mapping
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.connexion import Base, BaseIndisponibleError
from app.reglages import Reglages
from app.secours.mode import ClientEnSecours, Secours, SecoursError
from app.secours.tenue import Tenue

EN_TETE = "x-kora-client"
"""En-tête qui nomme le client, quand le projet a choisi ce moyen."""

LECTURES = frozenset({"GET", "HEAD"})
"""Méthodes qui ne changent rien."""
_NOM = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def nom_du_client(entetes: Mapping[str, str], reglages: Reglages) -> str | None:
    """Lit le nom du client dans les en-têtes d'une demande.

    Args:
        entetes: En-têtes de la demande, aux noms en minuscules.
        reglages: Réglages de l'application, qui disent où le nom se trouve.

    Returns:
        Le nom court du client, ou None si la demande n'en désigne aucun. Il peut
        ne correspondre à aucun client connu.

    Example:
        Avec le domaine « exemple.ci » et la résolution par sous-domaine::

            nom_du_client({"host": "acme.exemple.ci"}, reglages)  # "acme"
            nom_du_client({"host": "a.b.exemple.ci"}, reglages)   # None
    """
    # En développement, une demande sans client va au client par défaut : le
    # développeur ouvre http://127.0.0.1:8080 et voit des données.
    repli = reglages.client_par_defaut if reglages.developpement else None
    match reglages.resolution:
        case "aucune":
            return reglages.client_par_defaut
        case "en-tete":
            nom = entetes.get(EN_TETE, "").strip().lower()
            if not nom:
                return repli
        case "sous-domaine":
            hote = _hote(entetes, reglages)
            domaine = (reglages.domaine or ("localhost" if reglages.developpement else "")).lower()
            if hote == domaine or _est_une_adresse_ip(hote):
                return repli
            nom, _, reste = hote.partition(".")
            # Sans domaine réglé, rien ne dit où finit le nom du client.
            if not domaine or reste != domaine:
                return None
    return nom if _NOM.fullmatch(nom) else None


def hote_demande(entetes: Mapping[str, str], reglages: Reglages) -> str:
    """Lit l'adresse de serveur que le visiteur a demandée.

    Args:
        entetes: En-têtes de la demande, aux noms en minuscules.
        reglages: Réglages de l'application.

    Returns:
        Le nom en minuscules, avec le port s'il est écrit : « acme.exemple.ci:8443 ».
    """
    hote = entetes.get("host", "")
    if reglages.developpement:
        # Next.js transmet la demande à l'API sous un autre nom, et garde celui du
        # visiteur ici. En production, un visiteur pourrait l'écrire lui-même.
        hote = entetes.get("x-forwarded-host", hote)
    return hote.strip().lower()


def _hote(entetes: Mapping[str, str], reglages: Reglages) -> str:
    """Lit le nom de serveur que le visiteur a demandé.

    Args:
        entetes: En-têtes de la demande.
        reglages: Réglages de l'application.

    Returns:
        Le nom en minuscules, sans le port ni le point final.
    """
    hote = hote_demande(entetes, reglages)
    # « [::1]:8080 » contient d'autres deux-points que celui du port.
    hote = hote.partition("]")[0] + "]" if hote.startswith("[") else hote.partition(":")[0]
    return hote.removesuffix(".")


def _est_une_adresse_ip(hote: str) -> bool:
    """Dit si un nom de serveur est une adresse IP, donc sans sous-domaine.

    Args:
        hote: Nom rendu par « _hote ».

    Returns:
        Vrai pour « 192.168.1.10 » ou « [::1] ».
    """
    try:
        ipaddress.ip_address(hote.strip("[]"))
    except ValueError:
        return False
    return True


def domaine_demande(entetes: Mapping[str, str], reglages: Reglages) -> str | None:
    """Donne le nom du serveur que le visiteur a demandé, sans son port.

    Args:
        entetes: En-têtes de la demande, aux noms en minuscules.
        reglages: Réglages de l'application.

    Returns:
        Le nom, comme « acme.exemple.ci », ou None pour une adresse IP.
    """
    hote = _hote(entetes, reglages)
    return None if not hote or _est_une_adresse_ip(hote) else hote


async def client_courant(requete: Request) -> UUID:
    """Donne à une route l'identifiant du client de la demande.

    Args:
        requete: La demande reçue.

    Returns:
        L'identifiant du client, qui existe et est actif.

    Raises:
        HTTPException: Aucun client ne correspond : réponse 404. La même pour un
            client inconnu et pour un client suspendu.
        BaseIndisponibleError: La base manque : réponse 503.
    """
    reglages = cast("Reglages", requete.app.state.reglages)
    base = cast("Base", requete.app.state.base)
    nom = nom_du_client(requete.headers, reglages)
    try:
        client = await base.trouver_client(nom) if nom else None
    except BaseIndisponibleError:
        # Encore prête : toutes ses connexions servent, ce n'est pas une panne.
        if base.prete or not nom:
            raise
        secours = cast("Secours", requete.app.state.secours).par_nom(nom)
        if secours is None:
            raise
        client = secours.copie.client
    if client is None:
        raise HTTPException(404, "Aucun client ne correspond à cette adresse.")
    if reglages.resolution != "aucune":
        # Pour la surveillance en direct : voir « app/activite.py ».
        requete.state.client_servi = nom
    return client


ClientCourant = Annotated[UUID, Depends(client_courant)]
"""À mettre dans les arguments d'une route qui a besoin du client lui-même."""


async def donnees_du_client(
    requete: Request, client: ClientCourant
) -> AsyncGenerator[AsyncSession | ClientEnSecours]:
    """Donne à une route la base du client, ou sa copie de secours si la base manque.

    Args:
        requete: La demande reçue.
        client: Client de la demande.

    Yields:
        La session de la base, validée quand la route a fini, ou défaite si la route lève
        une erreur. Pendant une panne, le client tel que sa copie le décrit.

    Raises:
        BaseIndisponibleError: La base manque, et la copie aussi : réponse 503.
    """
    base = cast("Base", requete.app.state.base)
    ouverte = False
    try:
        async with base.session(client) as session:
            ouverte = True
            yield session
    except BaseIndisponibleError:
        # Perdue au milieu du travail : trop tard pour prendre la copie.
        if ouverte or base.prete:
            raise
    finally:
        if ouverte:
            _tenir_la_copie(requete, client)
    if ouverte:
        return
    secours = cast("Secours", requete.app.state.secours).du_client(client)
    if secours is None:
        raise BaseIndisponibleError
    yield secours


def _tenir_la_copie(requete: Request, client: UUID) -> None:
    """Fait suivre un client par la copie de secours, et la refait si la demande a écrit.

    Args:
        requete: La demande, finie.
        client: Client de la demande.
    """
    tenue = cast("Tenue", requete.app.state.tenue)
    nom = nom_du_client(requete.headers, cast("Reglages", requete.app.state.reglages))
    tenue.suivre(client, nom or "")
    # Même après un refus : une route peut valider un travail, puis refuser. Relire pour
    # rien ne coûte qu'une requête.
    if requete.method not in LECTURES:
        tenue.noter(client)


# « function » : la session est validée avant l'envoi de la réponse. Sinon, le
# visiteur recevrait « c'est fait » avant de savoir si PostgreSQL accepte.
DonneesDuClient = Annotated[
    AsyncSession | ClientEnSecours, Depends(donnees_du_client, scope="function")
]
"""Pour une route qui répond aussi pendant une panne, comme celle qui dit qui est connecté.
Les autres prennent « SessionDuClient »."""


async def session_du_client(requete: Request, donnees: DonneesDuClient) -> AsyncSession:
    """Donne à une route une session où seules les données du client existent.

    Args:
        requete: La demande reçue.
        donnees: La base du client, ou sa copie.

    Returns:
        La session de la base.

    Raises:
        SecoursError: La base manque : réponse 503, que la page explique.
    """
    if isinstance(donnees, ClientEnSecours):
        raise SecoursError(ecriture=requete.method not in LECTURES)
    return donnees


SessionDuClient = Annotated[AsyncSession, Depends(session_du_client)]
"""À mettre dans les arguments d'une route qui lit ou écrit des données."""
