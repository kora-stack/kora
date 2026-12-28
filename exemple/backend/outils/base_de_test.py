"""Prépare une base PostgreSQL pour les tests, sans « kora ».

L'intégration continue s'en sert. Sur un poste, « kora test » fait tout cela seul.

L'adresse d'un compte qui peut créer des bases se lit dans ADMINISTRATION, jamais dans la
commande : elle contient un mot de passe. Les adresses à donner aux tests s'écrivent une par
ligne, prêtes pour $GITHUB_ENV.

Un nombre après la commande prépare autant de bases, une par ouvrier : « pytest -n 4 » en
demande 4. Chaque base a ses propres comptes, et ses adresses finissent par son rang.

ADMINISTRATION=… uv run python -m outils.base_de_test [nombre]
"""

import asyncio
import os
import secrets
import sys
from typing import Any, Protocol, cast
from urllib.parse import urlsplit, urlunsplit

import asyncpg  # pyright: ignore[reportMissingTypeStubs]

BASE = "kora_essai"
"""Nom de la base, et du compte de l'application. Le rang d'un ouvrier s'y ajoute."""

SECONDE = "__essai"
"""Fin du nom de la seconde base de chaque ouvrier. Les tests qui remettent une sauvegarde y rangent
la sauvegarde ouverte, comme « kora-wrapper » sur un serveur. « kora test » crée la même."""

OUVRIERS_AU_PLUS = 32
"""Nombre de bases à ne pas dépasser : PostgreSQL n'admet que 100 connexions au départ."""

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


def adresse(administration: str, base: str, compte: str, secret: str) -> str:
    """Donne l'adresse d'une base de test pour un compte.

    Args:
        administration: Adresse du compte qui crée la base, sur le même serveur.
        base: Nom de la base.
        compte: Compte qui se connectera.
        secret: Son mot de passe, sans caractère à échapper.

    Returns:
        L'adresse, à donner aux tests.
    """
    lue = urlsplit(administration)
    serveur = lue.netloc.rpartition("@")[2]
    return urlunsplit(("postgresql", f"{compte}:{secret}@{serveur}", f"/{base}", lue.query, ""))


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


async def preparer(administration: str, base: str = BASE) -> tuple[str, str]:
    """Crée une base et ses deux comptes, comme « kora-wrapper base preparer » sur un serveur.

    Une seconde base, avec les mêmes comptes, suit la première : voir SECONDE.

    Args:
        administration: Adresse d'un compte qui peut créer des bases et des comptes.
        base: Nom de la base, et du compte de l'application.

    Returns:
        L'adresse pour le compte de l'application, puis pour celui qui possède les tables.

    Raises:
        PreparationError: Le serveur ne répond pas, ou la base existe déjà : elle sert
            peut-être à autre chose, et les tests effacent tout.
    """
    secret_application, secret_proprietaire = secrets.token_hex(16), secrets.token_hex(16)
    proprietaire = f"{base}_p"
    pour_application = adresse(administration, base, base, secret_application)
    pour_proprietaire = adresse(administration, base, proprietaire, secret_proprietaire)
    bases = (base, f"{base}{SECONDE}")
    connexion = await joindre(administration)
    try:
        # Ni l'un ni l'autre n'est administrateur : la séparation des clients ne
        # tiendrait pas, et l'application refuserait de démarrer.
        for ordre in (
            f"create role {base} login password '{secret_application}'",
            # Les tests recopient une base prête : voir « ouvrir_a_jour », dans tests/donnees.py.
            f"create role {proprietaire} login createdb password '{secret_proprietaire}'",
            f"grant {proprietaire} to current_user with set true",
        ):
            await connexion.execute(ordre)
        for nom in bases:
            for ordre in (
                f"create database {nom} owner {proprietaire} template template0 encoding 'UTF8' "
                "locale 'C' locale_provider icu icu_locale 'fr'",
                f"revoke all on database {nom} from public",
                f"grant connect on database {nom} to {base}",
            ):
                await connexion.execute(ordre)
    except (asyncpg.DuplicateObjectError, asyncpg.DuplicateDatabaseError) as refus:
        raise PreparationError(
            f"« {base} » existe déjà sur ce PostgreSQL. Rien n'y a été changé."
        ) from refus
    finally:
        await connexion.close()

    # Les tables à venir seront ouvertes au compte de l'application.
    for nom in bases:
        connexion = await joindre(adresse(administration, nom, proprietaire, secret_proprietaire))
        try:
            for ordre in (
                "grant select, insert, update, delete on tables",
                "grant usage on sequences",
            ):
                await connexion.execute(
                    f"alter default privileges in schema public {ordre} to {base}"
                )
        finally:
            await connexion.close()
    return pour_application, pour_proprietaire


async def preparer_tout(administration: str, ouvriers: int) -> dict[str, str]:
    """Prépare une base, ou une par ouvrier.

    Args:
        administration: Adresse d'un compte qui peut créer des bases et des comptes.
        ouvriers: Nombre de tests lancés à la fois.

    Returns:
        Les variables que lit « tests/conftest.py », par nom. Celles sans rang mènent à la
        première base : un test lancé seul s'en sert.
    """
    noms = [BASE] if ouvriers == 1 else [f"{BASE}_{rang}" for rang in range(ouvriers)]
    variables: dict[str, str] = {}
    for rang, base in enumerate(noms):
        application, proprietaire = await preparer(administration, base)
        for fin in [""] * (rang == 0) + [f"_{rang}"] * (ouvriers > 1):
            variables[f"KORA_BASE{fin}"] = application
            variables[f"KORA_BASE_PROPRIETAIRE{fin}"] = proprietaire
    return variables


def principal(nombre: str = "1", *trop: str) -> int:
    """Exécute la commande.

    Args:
        nombre: Nombre d'ouvriers, donc de bases.
        *trop: Ce qui suit, et que la commande n'attend pas.

    Returns:
        Le code de sortie : 0 si tout est prêt, 1 sinon, 2 si la commande est mal écrite.
    """
    administration = os.environ.get("ADMINISTRATION")
    ouvriers = int(nombre) if nombre.isdecimal() else 0
    if not administration or trop or not 1 <= ouvriers <= OUVRIERS_AU_PLUS:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        for nom, valeur in asyncio.run(preparer_tout(administration, ouvriers)).items():
            print(f"{nom}={valeur}")
    except PreparationError as refus:
        print(refus, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(principal(*sys.argv[1:]))
