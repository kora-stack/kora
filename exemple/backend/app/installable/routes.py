"""Routes de l'application installée. Leur forme vient de contrats/installable.yaml.

Celles de la page « Application » sont dans gestion.py. Celles-ci sont publiques : un navigateur les
demande sans dire qui est connecté. Leurs réponses ne sont jamais gardées en route, comme toutes
celles de l'API : à la même adresse, un autre client recevrait sinon le nom et l'icône du précédent.
"""

import asyncio
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.comptes.acces import publique
from app.contrats.installable import Display, FormeDIcone, Icone, Manifeste, Purpose
from app.courriel.message import COULEUR
from app.installable import icone, veilleur
from app.installable.choix import CHOIX
from app.installable.identite import NOM_DU_FICHIER, Apparence, adresse_de_l_icone, du_visiteur

routeur = APIRouter()

LApparence = Annotated[Apparence, Depends(du_visiteur)]

_ICONES = (
    (FormeDIcone.petite, "192x192", Purpose.any),
    (FormeDIcone.grande, "512x512", Purpose.any),
    (FormeDIcone.pleine, "512x512", Purpose.maskable),
)
"""Icônes annoncées dans le manifeste : leur forme, leur taille et leur usage."""


@routeur.get(
    "/api/installable/manifeste",
    operation_id="lireLeManifeste",
    response_class=Response,
    dependencies=[publique()],
)
async def lire_le_manifeste(apparence: LApparence) -> Response:
    """Dit à un appareil comment l'application s'appelle et s'ouvre.

    Args:
        apparence: Nom et icône du client de cette adresse.

    Returns:
        Le manifeste. Si la fonction est éteinte, il demande une page ordinaire, sans installation.
    """
    installable = CHOIX.installable
    manifeste = Manifeste(
        id="/",
        name=apparence.nom,
        short_name=apparence.nom,
        lang="fr",
        start_url="/",
        scope="/",
        display=Display.standalone if installable else Display.browser,
        background_color="#ffffff",
        theme_color=COULEUR,
        icons=[
            Icone(
                src=adresse_de_l_icone(forme, apparence),
                sizes=taille,
                type="image/png",
                purpose=usage,
            )
            for forme, taille, usage in _ICONES
        ]
        if installable
        else [],
    )
    return JSONResponse(manifeste.model_dump(mode="json"), media_type="application/manifest+json")


@routeur.get(
    "/api/installable/icones/{forme}",
    operation_id="lireUneIcone",
    response_class=Response,
    dependencies=[publique()],
)
async def lire_une_icone(forme: Annotated[FormeDIcone, Path()], apparence: LApparence) -> Response:
    """Donne l'icône du client de cette adresse, ou celle du projet.

    Args:
        forme: Son usage.
        apparence: Nom et icône du client.

    Returns:
        Un PNG, écrit par l'application elle-même.
    """
    contenu = await asyncio.to_thread(icone.decliner, apparence.icone, forme)
    # Dit ici : « /apple-icon.png », servie parmi les pages, serait sinon gardée comme elles.
    return Response(contenu, media_type="image/png", headers={"cache-control": "no-store"})


@routeur.get(
    veilleur.ADRESSE,
    operation_id="lireLeVeilleur",
    response_class=Response,
    dependencies=[publique()],
)
async def lire_le_veilleur() -> Response:
    """Donne le programme de la page « Pas de connexion ».

    Il est le même pour tous les clients, et ne demande rien à la base.

    Returns:
        Le programme, ou celui qui le retire si la fonction est éteinte.
    """
    return Response(
        veilleur.programme(installable=CHOIX.installable),
        media_type="text/javascript",
        headers=veilleur.EN_TETES,
    )


class IconeDuClient:
    """Application ASGI qui donne à un iPhone l'icône du client, et non celle du projet.

    Un iPhone préfère au manifeste « /apple-icon.png », que Next.js annonce dans chaque page.
    Ce fichier est le même pour tous. Sa demande est donc menée à la route des icônes. Il ne sert
    plus qu'à une adresse sans client actif : la page s'y affiche, et son icône n'est à personne.

    Attributes:
        pages: Application qui sert les pages.
        api: Application de l'API.
    """

    def __init__(self, pages: ASGIApp, api: ASGIApp) -> None:
        """Entoure les pages.

        Args:
            pages: Application à entourer.
            api: Application de l'API.
        """
        self.pages, self.api = pages, api

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Sert une page, ou l'icône.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        nom, _, extension = scope["path"].removeprefix("/").partition(".")
        if CHOIX.installable and nom == NOM_DU_FICHIER and extension in ("png", "jpg", "jpeg"):
            chemin = f"/api/installable/icones/{FormeDIcone.apple.value}"
            menee = {**scope, "path": chemin, "raw_path": chemin.encode()}
            sans_client = False

            async def garder(message: Message) -> None:
                """Envoie l'icône du client, ou retient le refus « aucun client ici ».

                Args:
                    message: Morceau de réponse, au sens de la norme ASGI.
                """
                nonlocal sans_client
                if message["type"] == "http.response.start":
                    sans_client = message["status"] == HTTPStatus.NOT_FOUND
                if not sans_client:
                    await send(message)

            await self.api(menee, receive, garder)
            # Base arrêtée, le 503 part tel quel : ce client a peut-être la sienne.
            if not sans_client:
                return
        await self.pages(scope, receive, send)
