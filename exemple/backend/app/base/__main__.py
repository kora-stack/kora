"""Commande des migrations : « python -m app.base ».

python -m app.base etat                 dit ce qui reste à appliquer
python -m app.base etat --json          le dit pour un programme
python -m app.base monter               applique tout ce qui reste
python -m app.base descendre <version>  défait jusqu'à cette version, ou « base »
python -m app.base controler --json     dit ce qui manque à la séparation des clients
python -m app.base remettre <client> <date>
                                        remet les données d'un client comme elles étaient

L'adresse du compte propriétaire se lit dans KORA_BASE_PROPRIETAIRE. Elle ne passe
pas en argument : les arguments d'un programme se lisent dans la liste des
processus. « controler » se sert du compte de l'application, dans KORA_BASE : ce sont
ses pouvoirs qui comptent, et il ne change rien. « remettre » lit les anciennes données dans la base
que désigne KORA_BASE_ESSAI (app/base/remise.py), et la date s'écrit au journal d'audit. Une fois le
client fermé, il écrit la ligne {"ferme": true} et attend une ligne en retour : c'est le moment de
sauvegarder la base. Si l'entrée se ferme sans rien dire, il abandonne. KORA_FUSEAU donne le fuseau
horaire du lieu aux migrations. Avec KORA_TRACE=1, une erreur est suivie de sa trace complète.

« kora-wrapper » se sert de ces ordres chez le client, et lit la forme JSON :
{"version": "0001", "en_attente": [{"version": "0002", "titre": "…"}]}, où
« version » vaut null si la base est vide. Pour « controler », c'est
{"manques": ["la table public.factures n'a pas de sécurité par ligne (RLS)"]}, une
liste vide si la séparation est en place. Pour « remettre », c'est
{"lignes": 1204, "effacees": 1, "administrateur": true} : le nombre de lignes remises, celui des
fiches effacées de nouveau, et si un administrateur de ce client peut encore se connecter.
"""

import asyncio
import json
import os
import sys
import traceback
from collections.abc import Mapping
from dataclasses import asdict

from sqlalchemy.ext.asyncio import AsyncEngine

from app import horloge
from app.base import isolation, migrer, remise
from app.base.connexion import est_une_perte
from app.base.isolation import IsolationIncompleteError
from app.diagnostic import expliquer
from app.reglages import RACINE, ReglageInvalideError, lire_le_fuseau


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
    if len(arguments) == 3 and arguments[0] == "remettre":
        return await _remettre(arguments[1], arguments[2], environnement)
    if arguments not in (["etat"], ["etat", "--json"], ["monter"]) and (
        len(arguments) != 2 or arguments[0] != "descendre"
    ):
        sys.exit(__doc__)
    adresse = environnement.get("KORA_BASE_PROPRIETAIRE")
    if not adresse:
        sys.exit(
            "✗ KORA_BASE_PROPRIETAIRE n'est pas réglé ; « kora dev » et « kora test » le font."
        )
    try:
        # Une migration qui numérote d'anciennes fiches lit l'année de leur ajout à l'heure du lieu.
        horloge.regler_le_lieu(lire_le_fuseau(environnement.get("KORA_FUSEAU", "")))
    except ReglageInvalideError as erreur:
        sys.exit(f"✗ {erreur}")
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


async def _remettre(client: str, date: str, environnement: Mapping[str, str]) -> str:
    """Remet les données d'un client, et ne touche à celles d'aucun autre.

    Args:
        client: Son nom court.
        date: Date de la sauvegarde, telle qu'elle doit se lire.
        environnement: Variables d'environnement.

    Returns:
        Ce qui a été fait, en JSON.

    Raises:
        SystemExit: Une adresse manque, une base ne répond pas, ou la remise ne se fait pas. Rien
            n'a alors changé, sauf si PostgreSQL s'est arrêté au dernier moment : le message le dit.
    """
    adresses = [environnement.get(nom) for nom in ("KORA_BASE_PROPRIETAIRE", "KORA_BASE_ESSAI")]
    if not all(adresses):
        sys.exit("✗ KORA_BASE_PROPRIETAIRE ou KORA_BASE_ESSAI n'est pas réglé.")
    vivante, essai = (migrer.ouvrir(adresse or "") for adresse in adresses)
    try:
        await _joindre(vivante)
        await _joindre(essai)
        return json.dumps(asdict(await remise.remettre(vivante, essai, client, date, _attendre)))
    except (IsolationIncompleteError, migrer.VersionInconnueError, remise.RefusError) as erreur:
        sys.exit(f"✗ {erreur}\nRien n'a changé.")
    except Exception as erreur:
        lignes = ["✗ Les données ne se remettent pas", *expliquer(erreur, RACINE)]
        if environnement.get("KORA_TRACE") == "1":
            traceback.print_exception(erreur)
        if est_une_perte(erreur):
            # Pendant la validation, on ne sait pas si PostgreSQL l'a finie.
            sys.exit(
                "✗ La connexion à PostgreSQL s'est coupée pendant la remise. Elle change tout ou"
                " rien : si le journal d'audit de ce client dit « Données remises », elle avait"
                " fini."
            )
        sys.exit("\n  ".join(lignes) + "\nRien n'a changé.")
    finally:
        await vivante.dispose()
        await essai.dispose()


async def _attendre() -> None:
    """Dit que le client est fermé, et attend que le programme qui a lancé celui-ci réponde.

    Raises:
        RefusError: Il s'est arrêté, ou il renonce.
    """
    sys.stdout.write('{"ferme": true}\n')
    sys.stdout.flush()
    if not await asyncio.to_thread(sys.stdin.readline):
        raise remise.RefusError("la remise est abandonnée")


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
