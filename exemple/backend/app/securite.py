"""Protection du navigateur : qui peut faire agir l'application, et ce qu'une page exécute.

- Une demande qui modifie quelque chose doit venir d'une page de l'application. Un
  autre site pourrait sinon faire agir une personne connectée à son insu. Le réglage
  « SameSite » du cookie ne suffit pas : deux clients en sous-domaines sont le même
  site pour un navigateur.
- Une page n'exécute que les scripts compilés avec elle, et ne parle qu'à son
  serveur : c'est sa politique de sécurité du contenu (CSP). Un script glissé dans
  une donnée ne s'exécute pas.

Pour autoriser un service extérieur, voir SOURCES_EXTERIEURES dans app/projet.py.

« python -m app.securite » écrit la politique de « kora dev », que Next.js applique
aux pages (frontend/next.config.ts).
"""

import base64
import hashlib
import logging
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import override

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.base.client import hote_demande
from app.contrats.commun import Probleme
from app.erreurs import nommer, repondre
from app.forme import ouvrir_les_champs
from app.front import est_de_l_api
from app.projet import SOURCES_EXTERIEURES
from app.reglages import Reglages

journal = logging.getLogger("app")

POLITIQUE_DE_L_API = "default-src 'none'; frame-ancestors 'none'"
"""L'API rend des données, jamais une page : rien ne doit s'y charger."""

POLITIQUE_D_UN_PDF = (
    "default-src 'none'; object-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'"
)
"""Un PDF ouvert à son adresse ne charge rien et n'exécute rien. « sandbox », plus strict, empêche
Chrome de le montrer."""

TAILLE_MAXIMALE = 1_048_576
"""Octets acceptés dans une demande : 1 Mio, bien plus qu'un formulaire. Sans limite,
quelques demandes énormes rempliraient la mémoire du serveur, sans même se connecter."""

LIMITE = "kora.taille_maximale"
"""Clé de la demande, au sens de la norme ASGI, où se trouve sa « Limite »."""

_LECTURES = ("GET", "HEAD")
"""Méthodes qui ne modifient rien. Une route « GET » qui écrit serait un défaut."""


@dataclass(slots=True)
class Limite:
    """Taille permise à une demande.

    Une route qui reçoit un fichier l'augmente avant de le lire (app/fichiers/envoi.py). Les autres
    n'y touchent pas : personne ne peut leur envoyer un énorme formulaire.

    Attributes:
        octets: Octets acceptés.
    """

    octets: int = TAILLE_MAXIMALE


def politique(empreintes: Iterable[str] = (), *, developpement: bool = False) -> str:
    """Écrit la politique de sécurité d'une page.

    Args:
        empreintes: Scripts écrits dans la page et permis, comme « 'sha256-…' ».
        developpement: Vrai sous « kora dev ». Next.js exécute alors des scripts
            changeants, et prévient la page par WebSocket quand le code change.

    Returns:
        La valeur de l'en-tête « Content-Security-Policy ».

    Raises:
        ValueError: SOURCES_EXTERIEURES contient une directive inconnue ou une
            adresse mal écrite.
    """
    directives = {
        "default-src": ["'self'"],
        "script-src": ["'self'", *empreintes],
        # Beaucoup de composants placent leurs éléments avec un style écrit dans la
        # page. Un style ne peut ni lire une donnée ni l'envoyer ailleurs.
        "style-src": ["'self'", "'unsafe-inline'"],
        "img-src": ["'self'", "data:", "blob:"],
        "font-src": ["'self'", "data:"],
        "connect-src": ["'self'"],
        "object-src": ["'none'"],
        "base-uri": ["'none'"],
        "form-action": ["'self'"],
        "frame-ancestors": ["'none'"],
    }
    if developpement:
        directives["script-src"] += ["'unsafe-inline'", "'unsafe-eval'"]
        directives["connect-src"].append("ws:")
    ajouts: Mapping[str, Iterable[str]] = SOURCES_EXTERIEURES
    for directive, sources in ajouts.items():
        if directive not in ("script-src", "style-src", "img-src", "font-src", "connect-src"):
            raise ValueError(
                f"SOURCES_EXTERIEURES : « {directive} » n'est pas une directive permise."
            )
        for source in sources:
            # Un espace ou un point-virgule changerait le reste de la politique.
            if any(c in source for c in " ;,\r\n"):
                raise ValueError(f"SOURCES_EXTERIEURES : « {source} » n'est pas une adresse.")
            directives[directive].append(source)
    return "; ".join(" ".join([nom, *valeurs]) for nom, valeurs in directives.items())


def politiques_des_pages(front: Path) -> dict[str, str]:
    """Calcule la politique de chaque page compilée, au démarrage.

    Args:
        front: Dossier que « pnpm build » a écrit.

    Returns:
        La politique de chaque page, par chemin depuis ce dossier, comme
        « exemple/index.html ».

    Raises:
        ValueError: SOURCES_EXTERIEURES est mal remplie.
    """
    return {
        page.relative_to(front).as_posix(): politique(
            empreintes_des_scripts(page.read_text(encoding="utf-8"))
        )
        for page in front.rglob("*.html")
    }


class _Scripts(HTMLParser):
    """Lecteur de page qui garde le contenu des scripts écrits dedans.

    Attributes:
        contenus: Contenu de chaque script, à l'octet près.
    """

    def __init__(self) -> None:
        """Prépare une lecture."""
        super().__init__(convert_charrefs=True)
        self.contenus: list[str] = []
        self._dans_un_script = False

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Voit s'ouvrir un élément.

        Args:
            tag: Nom de l'élément, en minuscules.
            attrs: Ses attributs.
        """
        # Un script qui a une adresse est couvert par « 'self' ».
        self._dans_un_script = tag == "script" and all(nom != "src" for nom, _ in attrs)
        if self._dans_un_script:
            self.contenus.append("")

    @override
    def handle_endtag(self, tag: str) -> None:
        """Voit se fermer un élément.

        Args:
            tag: Nom de l'élément.
        """
        self._dans_un_script = False

    @override
    def handle_data(self, data: str) -> None:
        """Reçoit un morceau de texte.

        Args:
            data: Le texte. Celui d'un script arrive tel quel, parfois en plusieurs fois.
        """
        if self._dans_un_script:
            self.contenus[-1] += data


def empreintes_des_scripts(page: str) -> list[str]:
    """Calcule l'empreinte de chaque script écrit dans une page.

    Args:
        page: Contenu HTML.

    Returns:
        Les empreintes, telles qu'elles s'écrivent dans une politique.
    """
    lecteur = _Scripts()
    lecteur.feed(page)
    lecteur.close()
    return sorted(
        {
            f"'sha256-{base64.b64encode(hashlib.sha256(contenu.encode()).digest()).decode()}'"
            for contenu in lecteur.contenus
        }
    )


def vient_de_l_application(entetes: Mapping[str, str], schema: str, reglages: Reglages) -> bool:
    """Dit si une demande vient d'une page de l'application elle-même.

    Args:
        entetes: En-têtes de la demande, aux noms en minuscules.
        schema: « http » ou « https », tel que le visiteur l'a employé.
        reglages: Réglages de l'application.

    Returns:
        Vrai si l'adresse d'origine est exactement l'adresse visitée : même nom de
        serveur et même port.
    """
    origine = entetes.get("origin")
    if origine is None:
        # Un navigateur l'envoie toujours avec une demande qui modifie quelque chose.
        # Au cas où : cet autre en-tête, lui non plus, ne se choisit pas dans une page.
        return entetes.get("sec-fetch-site") == "same-origin"
    hote = hote_demande(entetes, reglages)
    # Un relais peut recevoir en HTTPS et transmettre en HTTP : « https » est permis
    # dans les deux cas. L'inverse ne l'est pas : une page en HTTP se falsifie en route.
    return origine.lower() in (f"{schema}://{hote}", f"https://{hote}")


class Protection:
    """Application ASGI qui entoure toute l'application, API et pages.

    Elle refuse les demandes venues d'un autre site ou trop grandes (« Limite »),
    et ajoute à chaque réponse les en-têtes qui protègent le navigateur. Une route
    qui en écrit un elle-même garde le sien.

    Attributes:
        app: Application protégée.
        reglages: Réglages de l'application.
    """

    def __init__(self, app: ASGIApp, reglages: Reglages, pages: Mapping[str, str]) -> None:
        """Entoure l'application.

        Args:
            app: Application à protéger.
            reglages: Réglages de l'application.
            pages: Politique de chaque page, rendue par « politiques_des_pages ».
        """
        self.app = app
        self.reglages = reglages
        self._pages = pages
        self._sans_script = politique()
        self._communs = {"x-content-type-options": "nosniff", "referrer-policy": "no-referrer"}
        if reglages.domaine:
            # Un an. Les sous-domaines ne sont pas compris : tous ne sont pas à nous.
            self._communs["strict-transport-security"] = "max-age=31536000"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Contrôle une demande, puis la transmet.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        if scope["type"] != "lifespan":
            # Tant que la personne n'est pas connue, rien de réservé n'est montré.
            ouvrir_les_champs(frozenset())
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def proteger(message: Message) -> None:
            """Ajoute les en-têtes de sécurité au départ de la réponse.

            Args:
                message: Morceau de réponse, au sens de la norme ASGI.
            """
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                for nom, valeur in self._communs.items():
                    entetes.setdefault(nom, valeur)
                entetes.setdefault(
                    "content-security-policy", self._politique(scope["path"], message["status"])
                )
            await send(message)

        entetes = Headers(scope=scope)
        if scope["method"] not in _LECTURES and not vient_de_l_application(
            entetes, scope["scheme"], self.reglages
        ):
            journal.warning(
                "✗ %s refusé : la demande vient de %r, pas de l'application",
                nommer(scope),
                entetes.get("origin", "une adresse non précisée"),
            )
            refus = Probleme(
                type="about:blank",
                title="Accès refusé",
                status=403,
                detail="Cette demande ne vient pas d'une page de l'application.",
            )
            await repondre(refus)(scope, receive, proteger)
            return
        lus, limite = 0, Limite()
        scope[LIMITE] = limite

        async def mesurer() -> Message:
            """Lit la suite de la demande, tant qu'elle reste raisonnable.

            La taille annoncée ne suffirait pas : une demande peut ne pas la donner.

            Returns:
                Le morceau lu, au sens de la norme ASGI.

            Raises:
                HTTPException: La demande est trop grande : réponse 413.
            """
            nonlocal lus
            message = await receive()
            lus += len(message.get("body", b""))
            if lus > limite.octets:
                raise HTTPException(413, "Cette demande est trop grande.")
            return message

        await self.app(scope, mesurer, proteger)

    def _politique(self, chemin: str, code: int) -> str:
        """Choisit la politique d'une réponse.

        Args:
            chemin: Chemin demandé.
            code: Code HTTP de la réponse.

        Returns:
            Celle de l'API, celle de la page, ou une politique sans aucun script écrit
            dans la page.
        """
        if est_de_l_api(chemin):
            return POLITIQUE_DE_L_API
        relatif = chemin.strip("/")
        if code == 404:
            relatif = "404.html"
        # « /exemple/ » et « /exemple » rendent toutes deux exemple/index.html.
        for page in (relatif, f"{relatif}/index.html".lstrip("/")):
            if page in self._pages:
                return self._pages[page]
        return self._sans_script


if __name__ == "__main__":
    sys.stdout.write(politique(developpement=True))
