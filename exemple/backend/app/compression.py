"""Pages envoyées compressées, pour s'ouvrir vite sur une connexion lente.

« pnpm build » écrit, à côté de chaque fichier de texte, ses versions compressées :
index.html.br et index.html.gz à côté de index.html (frontend/outils/compression.ts). Ce
module envoie celle que le navigateur accepte. Rien n'est compressé pendant une visite.

Les réponses de l'API ne passent pas par ici, et c'est voulu : la taille d'une réponse
compressée qui mêle un secret et un texte choisi par un attaquant peut révéler le
secret (attaque BREACH).
"""

import re
from pathlib import Path

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_FORMATS = {"br": ".br", "gzip": ".gz"}
"""Fin du nom de fichier de chaque compression, la plus légère d'abord. Un navigateur
n'accepte « br » qu'en HTTPS : « gzip » sert sur un réseau de bureau en HTTP."""

_REFUS = re.compile(r"q\s*=\s*(?!0*\.?0*[1-9])", re.IGNORECASE)
"""Poids nul ou illisible, comme « q=0.0 » : le navigateur ne veut pas de ce format."""


def formats_acceptes(entete: str) -> set[str]:
    """Lit les compressions qu'un navigateur accepte.

    Args:
        entete: Valeur de l'en-tête « Accept-Encoding ».

    Returns:
        Leurs noms, en minuscules, sans celles qu'il refuse par un poids nul.

    Example:
        >>> sorted(formats_acceptes("gzip, br;q=0"))
        ['gzip']
    """
    acceptes: set[str] = set()
    for morceau in entete.split(","):
        nom, _, poids = morceau.partition(";")
        if not _REFUS.match(poids.strip()):
            acceptes.add(nom.strip().lower())
    return acceptes


class PagesCompressees:
    """Application ASGI qui remplace un fichier demandé par sa version compressée.

    Elle ne fait que changer l'adresse transmise : c'est l'application des pages qui lit
    le fichier, contrôle le chemin et répond « inchangé ».

    Attributes:
        pages: Application qui sert les fichiers.
    """

    def __init__(self, pages: ASGIApp, dossier: Path) -> None:
        """Relève les fichiers compressés.

        Args:
            pages: Application rendue par « creer_front ».
            dossier: Le dossier qu'elle sert. Il est lu une fois : une nouvelle
                compilation demande de relancer l'application.
        """
        self.pages = pages
        # Une adresse absente de cette table suit son chemin habituel : ce qu'écrit un
        # visiteur ne sert jamais à former un nom de fichier.
        self._versions: dict[str, dict[str, str]] = {}
        for nom, fin in _FORMATS.items():
            for fichier in dossier.rglob(f"*{fin}"):
                compresse = f"/{fichier.relative_to(dossier).as_posix()}"
                original = compresse.removesuffix(fin)
                self._versions.setdefault(original, {})[nom] = compresse
                if original.endswith("/index.html"):
                    adresse = original.removesuffix("index.html")
                    self._versions.setdefault(adresse, {})[nom] = compresse

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Répond à une demande de page.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        versions = self._versions.get(scope["path"])
        if versions is None:
            await self.pages(scope, receive, send)
            return
        acceptes = formats_acceptes(Headers(scope=scope).get("accept-encoding", ""))
        choisi = next((nom for nom in versions if nom in acceptes), None)

        async def annoncer(message: Message) -> None:
            """Dit au navigateur comment lire la réponse.

            Args:
                message: Morceau de réponse, au sens de la norme ASGI.
            """
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                # Même pour l'original : un cache intermédiaire le donnerait sinon à tous.
                entetes.add_vary_header("Accept-Encoding")
                # Un fichier retiré depuis le démarrage rend la page 404, qui est lisible.
                if choisi and message["status"] < 400:
                    entetes["content-encoding"] = choisi
            await send(message)

        if choisi:
            chemin = versions[choisi]
            scope = {**scope, "path": chemin, "raw_path": chemin.encode()}
        await self.pages(scope, receive, annoncer)
