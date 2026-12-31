"""Trouve sur ce poste un navigateur pour les parcours : « python -m outils.navigateur ».

« kora test --navigateur » lance cette commande avant les parcours, pour demander l'accord
d'en télécharger un s'il n'y en a pas. Le navigateur s'ouvre sans fenêtre.

Example:
    ::

        $ python -m outils.navigateur
        Google Chrome
"""

import json
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from playwright.sync_api import Browser, Error, Playwright, sync_playwright

NAVIGATEURS = (("Chromium", None), ("Google Chrome", "chrome"), ("Microsoft Edge", "msedge"))
"""Navigateurs essayés, dans l'ordre : celui que Playwright télécharge, à la version prévue
pour lui, puis ceux du poste. Windows a toujours Edge : rien n'est alors à télécharger."""

ARGUMENTS = (
    # Tout nom mène à l'application du test : aucune demande ne sort du poste.
    "--host-resolver-rules=MAP * 127.0.0.1",
    # Le relais d'une entreprise ne connaît pas cette application.
    "--no-proxy-server",
    # « ignore_https_errors » ne vaut que pour les pages. Sans ceci, le navigateur refuserait le
    # programme qui montre « Pas de connexion » : personne ne connaît le certificat du test.
    "--ignore-certificate-errors",
)
"""Réglages donnés à chaque navigateur."""

PROFIL = {
    "password_manager": {
        "os_password_blank": False,
        # Le 1er janvier 2100, compté comme Chromium : en microsecondes depuis 1601. C'est une date,
        # que « kora doctor » prendrait pour un mot de passe à cause de son nom.
        "os_password_last_changed": "15746918400000000",  # kora: pas-un-secret
    }
}
"""Ce que le navigateur croit avoir déjà noté dans son profil neuf.

À sa première ouverture sous Windows, il essaie d'entrer dans le compte de la personne avec un mot
de passe vide, pour savoir si elle en a un, puis note la réponse et la date de ce mot de passe. Un
profil neuf n'a pas cette note : chaque ouverture comptait alors pour un mot de passe faux. Au
dixième en dix minutes, Windows verrouille le compte. La date, lointaine, dit que la réponse vaut
encore. Un navigateur qui ne connaît pas cette note l'ignore."""

ABSENT, EN_PANNE = 3, 4
"""Codes de sortie quand aucun navigateur ne s'ouvre. Avec ABSENT, en télécharger un suffit ;
avec EN_PANNE, celui qui a été téléchargé ne s'ouvre pas."""


class NavigateurAbsentError(Exception):
    """Aucun navigateur de ce poste ne s'ouvre.

    Le message dit pourquoi ; il peut être montré tel quel.

    Attributes:
        code: ABSENT ou EN_PANNE.
    """

    def __init__(self, raison: str, code: int) -> None:
        """Retient la raison.

        Args:
            raison: Pourquoi aucun ne s'ouvre.
            code: ABSENT ou EN_PANNE.
        """
        super().__init__(raison)
        self.code = code


@contextmanager
def ouvrir(playwright: Playwright) -> Generator[tuple[str, Browser]]:
    """Ouvre le premier navigateur qui marche sur ce poste, et le ferme à la fin du bloc.

    Son profil est neuf, et effacé avec lui. Un contexte ouvert dedans n'y garde rien.

    Args:
        playwright: Playwright, déjà lancé.

    Yields:
        Le nom du navigateur, et le navigateur.

    Raises:
        NavigateurAbsentError: Aucun ne s'ouvre.

    Example:
        ::

            with sync_playwright() as playwright, ouvrir(playwright) as (nom, navigateur):
                navigateur.new_page().goto("https://acme.exemple.ci/")
    """
    raison, code = "aucun navigateur sur ce poste", ABSENT
    for nom, canal in NAVIGATEURS:
        # Windows garde parfois un fichier un instant de trop : ce reste ne doit rien faire échouer.
        with tempfile.TemporaryDirectory(
            prefix="kora-navigateur-", ignore_cleanup_errors=True
        ) as profil:
            Path(profil, "Local State").write_text(json.dumps(PROFIL), encoding="utf-8")
            try:
                # « launch » choisirait lui-même un profil vide, sans la note.
                contexte = playwright.chromium.launch_persistent_context(
                    profil, channel=canal, args=ARGUMENTS
                )
            except Error as erreur:
                if _absent(erreur.message):
                    continue
                # La première panne est gardée : c'est celle du navigateur prévu, s'il est là.
                if code == ABSENT:
                    raison = f"{nom} ne s'ouvre pas : {_resumer(erreur.message)}"
                if canal is None:
                    code = EN_PANNE
                continue
            with contexte:
                # Playwright ne répond « rien » que pour un téléphone Android.
                yield nom, cast("Browser", contexte.browser)
            return
    raise NavigateurAbsentError(raison, code)


def _absent(message: str) -> bool:
    """Dit si un navigateur n'est pas installé, d'après l'erreur de Playwright.

    Args:
        message: Le message de l'erreur.

    Returns:
        Vrai s'il manque, faux s'il est là et ne s'ouvre pas.
    """
    return "Executable doesn't exist" in message or "is not found at" in message


def _resumer(message: str) -> str:
    """Garde d'un message de Playwright ce qui sert.

    Args:
        message: Le message, souvent long et encadré.

    Returns:
        Une seule ligne.
    """
    lignes = [ligne.strip(" ║╔╗╚╝═") for ligne in message.splitlines()]
    utiles = [ligne for ligne in lignes if ligne and "Browser logs" not in ligne]
    return " ".join(utiles)[:300]


def principal() -> int:
    """Écrit le nom du navigateur trouvé, ou pourquoi il n'y en a pas.

    Returns:
        Le code de sortie : 0, ABSENT ou EN_PANNE.
    """
    try:
        with sync_playwright() as playwright, ouvrir(playwright) as (nom, _):
            print(nom)
    except NavigateurAbsentError as erreur:
        print(erreur)
        return erreur.code
    return 0


if __name__ == "__main__":
    sys.exit(principal())
