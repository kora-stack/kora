"""Prépare une base PostgreSQL pour les tests, sans « kora ».

L'intégration continue s'en sert. Sur un poste, « kora test » fait tout cela seul.

L'adresse d'un compte qui peut créer des bases se lit dans ADMINISTRATION, jamais dans la
commande : elle contient un mot de passe. Les adresses à donner aux tests s'écrivent une par
ligne, prêtes pour $GITHUB_ENV.

ADMINISTRATION=… uv run python -m outils.base_de_test
"""

import asyncio
import os
import secrets
import sys
from typing import Any, Protocol, cast
from urllib.parse import urlsplit, urlunsplit

import asyncpg  # pyright: ignore[reportMissingTypeStubs]

BASE = "kora_essai"
"""Nom de la base, et du compte de l'application."""

PROPRIETAIRE = "kora_essai_p"
"""Nom du compte qui possède les tables."""

ESSAIS = 60
"""Nombre d'essais pour joindre un serveur qui démarre."""

PAUSE = 0.5
"""Attente entre deux essais, en secondes."""


class PreparationError(Exception):
    """La base n'est pas prête. Le message dit pourquoi, sans mot de passe."""


class Connexion(Protocol):
    """Ce qui sert ici d'une connexion d'asyncpg, qui n'est pas typé."""

    async def execute(self, query: str) -> str:
        """Exécute un ordre.

        Args:
            query: L'ordre SQL.

        Returns:
            Ce que PostgreSQL en dit.
        """
        ...

    async def close(self) -> None:
        """Ferme la connexion."""


def adresse(administration: str, compte: str, secret: str) -> str:
    """Donne l'adresse de la base de test pour un compte.

    Args:
        administration: Adresse du compte qui crée la base, sur le même serveur.
        compte: Compte qui se connectera.
        secret: Son mot de passe, sans caractère à échapper.

    Returns:
        L'adresse, à donner aux tests.
    """
    lue = urlsplit(administration)
    serveur = lue.netloc.rpartition("@")[2]
    return urlunsplit(("postgresql", f"{compte}:{secret}@{serveur}", f"/{BASE}", lue.query, ""))


async def joindre(administration: str) -> Connexion:
    """Ouvre une connexion, en attendant un serveur qui démarre.

    Args:
        administration: Adresse du compte qui crée la base.

    Returns:
        La connexion, à fermer.

    Raises:
        PreparationError: L'adresse est mal écrite, le serveur refuse ce compte, ou ne
            répond toujours pas.
    """
    for _ in range(ESSAIS):
        try:
            return await cast("Any", asyncpg).connect(administration, timeout=5)
        except OSError, asyncpg.CannotConnectNowError, asyncpg.PostgresConnectionError:
            # Un serveur dans un conteneur accepte la connexion avant d'être prêt, puis la ferme.
            await asyncio.sleep(PAUSE)
        except asyncpg.PostgresError as refus:
            raise PreparationError(f"PostgreSQL refuse ce compte : {refus}") from refus
        except ValueError as refus:
            raise PreparationError("L'adresse donnée par ADMINISTRATION est mal écrite.") from refus
    raise PreparationError("PostgreSQL ne répond pas à l'adresse donnée par ADMINISTRATION.")


async def preparer(administration: str) -> dict[str, str]:
    """Crée la base et ses deux comptes, comme « kora-wrapper base preparer » sur un serveur.

    Args:
        administration: Adresse d'un compte qui peut créer des bases et des comptes.

    Returns:
        Les variables que lisent les tests, par nom.

    Raises:
        PreparationError: Le serveur ne répond pas, ou la base existe déjà : elle sert
            peut-être à autre chose, et les tests effacent tout.
    """
    secret_application, secret_proprietaire = secrets.token_hex(16), secrets.token_hex(16)
    adresses = {
        "KORA_BASE": adresse(administration, BASE, secret_application),
        "KORA_BASE_PROPRIETAIRE": adresse(administration, PROPRIETAIRE, secret_proprietaire),
    }
    connexion = await joindre(administration)
    try:
        # Ni l'un ni l'autre n'est administrateur : la séparation des clients ne
        # tiendrait pas, et l'application refuserait de démarrer.
        for ordre in (
            f"create role {BASE} login password '{secret_application}'",
            f"create role {PROPRIETAIRE} login password '{secret_proprietaire}'",
            f"grant {PROPRIETAIRE} to current_user with set true",
            f"create database {BASE} owner {PROPRIETAIRE} template template0 encoding 'UTF8' "
            "locale 'C' locale_provider icu icu_locale 'fr'",
            f"revoke all on database {BASE} from public",
            f"grant connect on database {BASE} to {BASE}",
        ):
            await connexion.execute(ordre)
    except (asyncpg.DuplicateObjectError, asyncpg.DuplicateDatabaseError) as refus:
        raise PreparationError(
            f"« {BASE} » existe déjà sur ce PostgreSQL. Rien n'y a été changé."
        ) from refus
    finally:
        await connexion.close()

    # Les tables à venir seront ouvertes au compte de l'application.
    connexion = await joindre(adresses["KORA_BASE_PROPRIETAIRE"])
    try:
        for ordre in (
            "grant select, insert, update, delete on tables",
            "grant usage on sequences",
        ):
            await connexion.execute(f"alter default privileges in schema public {ordre} to {BASE}")
    finally:
        await connexion.close()
    return adresses


def principal() -> int:
    """Exécute la commande.

    Returns:
        Le code de sortie : 0 si la base est prête, 1 sinon, 2 sans adresse.
    """
    administration = os.environ.get("ADMINISTRATION")
    if not administration:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        for nom, valeur in asyncio.run(preparer(administration)).items():
            print(f"{nom}={valeur}")
    except PreparationError as refus:
        print(refus, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(principal())
