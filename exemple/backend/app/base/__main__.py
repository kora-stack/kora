"""Commande des migrations : « python -m app.base ».

python -m app.base etat                 dit ce qui reste à appliquer
python -m app.base etat --json          le dit pour un programme
python -m app.base monter               applique tout ce qui reste
python -m app.base descendre <version>  défait jusqu'à cette version, ou « base »
python -m app.base controler --json     dit ce qui manque à la séparation des clients

L'adresse du compte propriétaire se lit dans KORA_BASE_PROPRIETAIRE. Elle ne passe
pas en argument : les arguments d'un programme se lisent dans la liste des
processus. « controler » se sert du compte de l'application, dans KORA_BASE : ce sont
ses pouvoirs qui comptent, et il ne change rien. Avec KORA_TRACE=1, une erreur est suivie
de sa trace complète.

« kora-wrapper » se sert de ces ordres chez le client, et lit la forme JSON :
{"version": "0001", "en_attente": [{"version": "0002", "titre": "…"}]}, où
« version » vaut null si la base est vide. Pour « controler », c'est
{"manques": ["la table public.factures n'a pas de sécurité par ligne (RLS)"]}, une
liste vide si la séparation est en place.
"""

import asyncio
import json
import os
import sys
import traceback
from collections.abc import Mapping
from dataclasses import asdict

from sqlalchemy.ext.asyncio import AsyncEngine

from app.base import isolation, migrer
from app.base.connexion import est_une_perte
from app.base.isolation import IsolationIncompleteError
from app.diagnostic import expliquer
from app.reglages import RACINE


async def executer(arguments: list[str], environnement: Mapping[str, str]) -> str:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme.
        environnement: Variables d'environnement, d'ordinaire os.environ.

    Returns:
        Le texte à montrer.

    Raises:
        SystemExit: Les arguments ne conviennent pas, l'adresse manque, la base ne
            répond pas ou une migration échoue. Le message dit quoi faire.
    """
    if arguments == ["controler", "--json"]:
        return json.dumps({"manques": await _controler(environnement.get("KORA_BASE", ""))})
    if arguments not in (["etat"], ["etat", "--json"], ["monter"]) and (
        len(arguments) != 2 or arguments[0] != "descendre"
    ):
        sys.exit(__doc__)
    adresse = environnement.get("KORA_BASE_PROPRIETAIRE")
    if not adresse:
        sys.exit(
            "✗ KORA_BASE_PROPRIETAIRE n'est pas réglé ; « kora dev » et « kora test » le font."
        )
    moteur = migrer.ouvrir(adresse)
    try:
        await _joindre(moteur)
        match arguments:
            case ["etat"]:
                attente = await migrer.en_attente(moteur)
                return _lister("À appliquer :", attente) or "La base est à jour."
            case ["etat", "--json"]:
                attente = await migrer.en_attente(moteur)
                return json.dumps(
                    {
                        "version": await migrer.version(moteur),
                        "en_attente": [asdict(migration) for migration in attente],
                    }
                )
            case ["monter"]:
                attente = await migrer.en_attente(moteur)
                await migrer.monter(moteur)
                return _lister("Base mise à jour :", attente) or "La base est à jour."
            case _:
                cible = arguments[1]
                await migrer.descendre(moteur, cible)
                return f"La base est revenue à la version {cible}."
    except (IsolationIncompleteError, migrer.VersionInconnueError) as erreur:
        sys.exit(f"✗ {erreur}\nLa base n'a pas changé.")
    except Exception as erreur:
        # Le fichier et la ligne de la migration, plutôt que cent lignes d'Alembic.
        lignes = ["✗ Une migration échoue", *expliquer(erreur, RACINE)]
        if environnement.get("KORA_TRACE") == "1":
            traceback.print_exception(erreur)
        else:
            lignes.append("Trace complète : ajoutez --trace à la commande")
        sys.exit("\n  ".join(lignes) + "\nLa base n'a pas changé.")
    finally:
        await moteur.dispose()


async def _controler(adresse: str) -> list[str]:
    """Cherche ce qui manque à la séparation des clients, sans rien changer.

    Args:
        adresse: Adresse du compte de l'application.

    Returns:
        Une phrase par défaut trouvé. Une liste vide si tout est en place.

    Raises:
        SystemExit: L'adresse manque, PostgreSQL ne répond pas, ou refuse le compte.
        Exception: Une erreur imprévue, telle quelle.
    """
    if not adresse:
        sys.exit("✗ KORA_BASE n'est pas réglé ; « kora-wrapper doctor » le fait.")
    moteur = migrer.ouvrir(adresse)
    try:
        async with moteur.connect() as connexion:
            manques = await connexion.run_sync(isolation.manques_du_compte)
            return manques + await connexion.run_sync(isolation.manques_des_tables)
    except Exception as erreur:
        if not est_une_perte(erreur):
            raise
        sys.exit("✗ PostgreSQL ne répond pas, ou refuse le compte de l'application.")
    finally:
        await moteur.dispose()


async def _joindre(moteur: AsyncEngine) -> None:
    """Vérifie que PostgreSQL répond, avant de lui demander quoi que ce soit.

    Fait à part, sinon un fichier absent dans le code d'une migration passerait pour
    une panne de PostgreSQL : pour Python, les deux sont de la même famille.

    Args:
        moteur: Moteur du compte propriétaire.

    Raises:
        SystemExit: PostgreSQL ne répond pas, ou refuse le compte.
        Exception: Une erreur imprévue, telle quelle.
    """
    try:
        await migrer.version(moteur)
    except Exception as erreur:
        if not est_une_perte(erreur):
            raise
        sys.exit("✗ PostgreSQL ne répond pas, ou refuse le compte. La base n'a pas changé.")


def _lister(titre: str, migrations: list[migrer.Migration]) -> str:
    """Rédige une liste de migrations.

    Args:
        titre: Ligne placée au-dessus.
        migrations: Migrations à nommer.

    Returns:
        Une ligne par migration, sous le titre. Vide s'il n'y en a aucune.
    """
    if not migrations:
        return ""
    return "\n".join([titre, *(f"  {m.version}  {m.titre}" for m in migrations)])


if __name__ == "__main__":
    sys.stdout.write(asyncio.run(executer(sys.argv[1:], os.environ)) + "\n")
