"""Pages du front compilé, servies à côté de l'API.

Next.js compile les pages en simples fichiers, dans frontend/out. Un seul
processus sert donc tout : les pages, et l'API sous /api/. En développement,
c'est Next.js qui sert les pages, et ce module ne donne que l'API.
"""

import sys
from pathlib import Path

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.base.isolation import IsolationIncompleteError

# Le nom de ces fichiers change avec leur contenu : le navigateur peut les
# garder sans jamais redemander s'ils ont changé.
FICHIERS_UNIQUES = "/_next/static/"


class FrontAbsentError(Exception):
    """Le front n'est pas compilé.

    Le message donne la commande qui le compile ; il peut être montré tel quel.
    """


def creer_front(dossier: Path) -> FastAPI:
    """Crée l'application qui sert les pages compilées.

    Args:
        dossier: Dossier que « pnpm build » a écrit, d'ordinaire frontend/out.

    Returns:
        Une application FastAPI sans aucune route d'API. Une adresse inconnue y
        rend la page 404 du front.

    Raises:
        FrontAbsentError: Le dossier manque ou n'est pas complet.
    """
    # 404.html est écrit par toute compilation réussie : son absence veut dire
    # que le front n'est pas compilé, ou pas en entier.
    if not (dossier / "404.html").is_file():
        raise FrontAbsentError(
            f"Le front n'est pas compilé ({dossier}). "
            "Lancez « kora pnpm --dir frontend build » depuis le dossier du projet."
        )
    # Une application à part : une page inconnue rend 404.html, alors qu'une
    # adresse inconnue de l'API rend une erreur en JSON.
    pages = FastAPI(openapi_url=None)
    pages.frontend("/", directory=dossier, fallback="404.html", check_dir=True)
    return pages


def est_de_l_api(chemin: str) -> bool:
    """Dit si une adresse appartient à l'API plutôt qu'aux pages.

    Args:
        chemin: Chemin de l'adresse, sans le serveur ni les paramètres.

    Returns:
        Vrai pour « /api » et tout ce qui est dessous. « /apiculture » est une
        page.
    """
    return chemin == "/api" or chemin.startswith("/api/")


def _abreger(send: Send) -> Send:
    """Remplace la trace d'un refus de démarrer par son seul message.

    Args:
        send: Fonction qui parle au serveur.

    Returns:
        La même, qui raccourcit ce que le serveur écrira si la base ne sépare pas
        les clients. Toute autre panne garde sa trace.
    """

    async def envoyer(message: Message) -> None:
        """Transmet un message au serveur.

        Args:
            message: Message, au sens de la norme ASGI.
        """
        # Starlette envoie ce message pendant qu'elle traite l'erreur.
        erreur = sys.exception()
        if message["type"] == "lifespan.startup.failed" and isinstance(
            erreur, IsolationIncompleteError
        ):
            message = {**message, "message": f"✗ L'application refuse de démarrer.\n{erreur}"}
        await send(message)

    return envoyer


class Aiguillage:
    """Application ASGI qui partage les demandes entre l'API et les pages.

    Elle règle aussi ce que le navigateur peut garder en mémoire :

    - une réponse de l'API : rien, sauf si la route en décide autrement ;
    - un fichier dont le nom change avec le contenu : un an ;
    - une page : gardée, mais revérifiée à chaque visite.

    Attributes:
        api: Application qui reçoit les adresses sous /api/.
        pages: Application qui reçoit toutes les autres.
    """

    def __init__(self, api: ASGIApp, pages: ASGIApp | None) -> None:
        """Réunit l'API et les pages.

        Args:
            api: Application de l'API.
            pages: Application des pages, ou None en développement : l'API répond
                alors à tout, donc « introuvable » hors de /api/.
        """
        self.api = api
        # Sans pages, en développement, l'API répond à tout, donc « introuvable ».
        self.pages = pages or api

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Envoie une demande à la bonne application.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        # Le démarrage, l'arrêt et les WebSockets ne concernent que l'API.
        if scope["type"] != "http":
            await self.api(scope, receive, _abreger(send))
            return
        chemin: str = scope["path"]
        vers_api = est_de_l_api(chemin)

        async def regler(message: Message) -> None:
            """Ajoute la règle de cache aux en-têtes, au départ de la réponse.

            Args:
                message: Morceau de réponse, au sens de la norme ASGI.
            """
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                if vers_api:
                    # Des données : jamais gardées, sauf si la route en décide autrement.
                    entetes.setdefault("cache-control", "no-store")
                elif chemin.startswith(FICHIERS_UNIQUES) and message["status"] < 400:
                    # Un an. Une erreur n'est pas concernée : elle resterait un an.
                    entetes["cache-control"] = "public, max-age=31536000, immutable"
                else:
                    # Gardées, mais revérifiées à chaque visite : une mise à jour
                    # se voit tout de suite.
                    # L'icône d'un client, servie parmi elles, garde sa règle.
                    entetes.setdefault("cache-control", "no-cache")
            await send(message)

        await (self.api if vers_api else self.pages)(scope, receive, regler)
