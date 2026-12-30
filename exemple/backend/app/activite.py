"""Ce que l'application dit au wrapper de chaque demande, pour la surveillance en direct.

Le wrapper de Kora mesure lui-même chaque demande : son heure, sa durée, son code. Il ne sait pas
ce qu'elle vise : « /api/consultations/7 » est une adresse, pas un nom. Cette application le lui
dit par des en-têtes, qu'il retire avant d'envoyer la réponse :

- « x-kora-route », le modèle de la route, comme « /api/consultations/{id} ». Il ne contient
  jamais le numéro d'un élément ;
- « x-kora-page », le nom que les gens connaissent, comme « Consultations » ;
- « x-kora-client-servi », le client, si l'application en sert plusieurs et que la base le connaît ;
- « x-kora-base », les millisecondes passées à attendre la base de données. Absent si la demande
  ne lui a rien demandé.

Une adresse que l'application ne connaît pas n'a ni route, ni page, ni client.
"""

import html
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

from fastapi.routing import iter_route_contexts
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.base import duree
from app.front import est_de_l_api
from app.module import Module

ENTETE_ROUTE, ENTETE_PAGE, ENTETE_BASE = "x-kora-route", "x-kora-page", "x-kora-base"
ENTETE_CLIENT = "x-kora-client-servi"

FICHIER = "fichier"
"""Route d'un morceau de page, comme une image ou un script. Le wrapper ne le compte pas."""

DU_SOCLE = {
    "alertes": "Alertes",
    "compte": "Mon compte",
    "donnees-personnelles": "Données personnelles",
    "droits": "Rôles",
    "equipes": "Équipes",
    "etat": "État de l'application",
    "installable": "Application installée",
    "journal": "Journal",
    "liens": "Liens de connexion",
    "personnes-a-choisir": "Choix d'une personne",
    "recherche-rapide": "Recherche",
    "roles": "Rôles",
    "session": "Connexion",
    "travaux": "Travaux",
    "utilisateurs": "Utilisateurs",
    "validation": "Validation",
}
"""Nom de chaque partie du socle, par le mot qui suit « /api/ » dans ses adresses."""

_TITRE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def partie(chemin: str) -> str:
    """Trouve la partie de l'API à laquelle appartient une adresse.

    Args:
        chemin: Adresse ou modèle de route, comme « /api/consultations/{id} ».

    Returns:
        Le mot qui suit « /api/ », comme « consultations », ou une chaîne vide.
    """
    return chemin.removeprefix("/api").strip("/").partition("/")[0]


def titres_de_l_api(modules: Sequence[Module]) -> dict[str, str]:
    """Donne le nom de chaque partie de l'API.

    Args:
        modules: Modules de l'application.

    Returns:
        Le nom de chaque partie, par le mot qui suit « /api/ » : celles du socle, puis celles des
        modules, qui portent leur titre.
    """
    titres = dict(DU_SOCLE)
    for module in modules:
        for route in iter_route_contexts(module.routeur.routes):
            titres.setdefault(partie(route.path or ""), module.titre)
    return titres


def titres_des_pages(front: Path) -> dict[str, str]:
    """Lit le nom de chaque page compilée, au démarrage.

    Args:
        front: Dossier que « pnpm build » a écrit.

    Returns:
        Le titre de chaque page, par son adresse sans barre à la fin, comme « /consultations ».
        L'accueil, dont l'adresse est vide, s'appelle « Accueil ».
    """
    titres: dict[str, str] = {}
    for page in front.rglob("index.html"):
        adresse = page.parent.relative_to(front).as_posix()
        trouve = _TITRE.search(page.read_text(encoding="utf-8"))
        titres[f"/{adresse}"] = html.unescape(trouve[1]).strip() if trouve else adresse
    titres.pop("/.", None)
    return {"": "Accueil", **titres}


class Activite:
    """Application ASGI qui dit au wrapper ce que vise chaque demande.

    Elle entoure toutes les autres, et n'est là que si le wrapper le demande : sans lui, personne
    ne retirerait ses en-têtes.

    Attributes:
        app: Application entourée.
    """

    def __init__(self, app: ASGIApp, api: Mapping[str, str], pages: Mapping[str, str]) -> None:
        """Entoure l'application.

        Args:
            app: Application à entourer.
            api: Nom de chaque partie de l'API, rendu par « titres_de_l_api ».
            pages: Nom de chaque page, rendu par « titres_des_pages ».
        """
        self.app = app
        self._api, self._pages = api, pages

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Transmet une demande, et ajoute à sa réponse ce qu'elle visait.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        mesure = duree.suivre(scope)

        async def nommer(message: Message) -> None:
            """Ajoute les en-têtes au départ de la réponse.

            Args:
                message: Morceau de réponse, au sens de la norme ASGI.
            """
            if message["type"] == "http.response.start":
                route, page = self._viser(scope, message["status"])
                entetes = MutableHeaders(scope=message)
                if route:
                    entetes[ENTETE_ROUTE] = quote(route, safe="/{}:")
                if page:
                    entetes[ENTETE_PAGE] = quote(page)
                if mesure.secondes:
                    entetes[ENTETE_BASE] = f"{mesure.secondes * 1000:.1f}"
                # Posé par « client_courant », une fois le client trouvé.
                if client := scope.get("state", {}).get("client_servi"):
                    entetes[ENTETE_CLIENT] = client
            await send(message)

        await self.app(scope, receive, nommer)

    def _viser(self, scope: Scope, statut: int) -> tuple[str, str]:
        """Dit ce que visait une demande.

        Args:
            scope: Description de la demande, complétée par la route qui y a répondu.
            statut: Code de la réponse.

        Returns:
            La route, puis le nom de la page. Les deux sont vides si l'application ne connaît pas
            cette adresse.
        """
        chemin: str = scope["path"]
        if est_de_l_api(chemin):
            # Absente si aucune route ne convient, ou si la demande est refusée avant.
            route: str = getattr(scope.get("route"), "path", "")
            return route, self._api.get(partie(route), "") if route else ""
        adresse = chemin.rstrip("/")
        if adresse in self._pages:
            return adresse or "/", self._pages[adresse]
        return (FICHIER, "") if statut < 400 else ("", "")
