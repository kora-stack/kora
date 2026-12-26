"""Commande des comptes : « python -m app.comptes ».

python -m app.comptes inviter <e-mail>    crée un compte et donne son lien
python -m app.comptes depanner <e-mail>   rend l'accès : mot de passe et téléphone à refaire
python -m app.comptes premier <e-mail>    comme inviter, tant que personne n'a de mot de passe

  --client <nom>   client de la personne ; sans lui, le client par défaut
  --role <rôle>    administrateur (sans précision), membre, lecteur, ou le nom d'un rôle du
                   client ; à répéter pour en donner plusieurs
  --json           répond pour un programme

L'adresse du compte propriétaire se lit dans KORA_BASE_PROPRIETAIRE, comme pour
« python -m app.base ». Avec KORA_TRACE=1, une erreur est suivie de sa trace complète.

« kora-wrapper compte » et « kora dev » se servent de ces ordres, et lisent la forme
JSON : {"chemin": "/activer/#…", "email": "…", "client": "…", "role": "…", "heures": 24}.
« chemin » s'ajoute à l'adresse de l'application. « premier » rend null si quelqu'un a
déjà un mot de passe.
"""

import argparse
import asyncio
import json
import os
import sys
import traceback
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import NoReturn, override
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.base import migrer
from app.base.connexion import attacher, est_une_perte
from app.comptes import gestion, liens
from app.diagnostic import expliquer
from app.projet import CLIENT_PAR_DEFAUT
from app.reglages import RACINE


@dataclass(frozen=True, slots=True)
class LienDonne:
    """Réponse à un ordre, telle qu'elle est écrite en JSON.

    Attributes:
        chemin: Fin de l'adresse à ouvrir. Il contient le jeton.
        email: Adresse du compte, comme la base la garde.
        client: Nom court du client.
        role: Rôles du compte, séparés par une virgule : un rôle fourni, ou le nom de celui
            que le client a créé.
        heures: Durée de validité du lien.
    """

    chemin: str
    email: str
    client: str
    role: str
    heures: int


class _Arguments(argparse.ArgumentParser):
    """Lecteur d'arguments qui montre l'aide de ce fichier, en français."""

    @override
    def error(self, message: str) -> NoReturn:
        """Refuse les arguments.

        Args:
            message: Raison donnée par Python, en anglais ; l'aide la remplace.

        Raises:
            SystemExit: Toujours.
        """
        sys.exit(__doc__)


async def executer(arguments: list[str], environnement: Mapping[str, str]) -> str:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme.
        environnement: Variables d'environnement, d'ordinaire os.environ.

    Returns:
        Le texte à montrer.

    Raises:
        SystemExit: Les arguments ne conviennent pas, la base ne répond pas ou n'est
            pas à jour, ou le geste est refusé. Le message dit quoi faire.
    """
    lecteur = _Arguments(add_help=False, allow_abbrev=False)
    lecteur.add_argument("ordre", choices=["inviter", "depanner", "premier"])
    lecteur.add_argument("email")
    lecteur.add_argument("--client", default=CLIENT_PAR_DEFAUT)
    lecteur.add_argument("--role", action="append")
    lecteur.add_argument("--json", action="store_true")
    demande = lecteur.parse_args(arguments)
    if demande.ordre == "depanner" and demande.role is not None:
        sys.exit("✗ « depanner » ne change pas les rôles ; retirez --role.")
    adresse = environnement.get("KORA_BASE_PROPRIETAIRE")
    if not adresse:
        sys.exit("✗ KORA_BASE_PROPRIETAIRE n'est pas réglé ; « kora dev » le fait.")
    moteur = migrer.ouvrir(adresse)
    try:
        await _joindre(moteur)
        donne = await _donner(moteur, demande.ordre, demande.email, demande.client, demande.role)
    except gestion.GestionRefuseeError as refus:
        sys.exit(f"✗ {refus}")
    except Exception as erreur:
        if environnement.get("KORA_TRACE") == "1":
            traceback.print_exception(erreur)
        sys.exit("\n  ".join(["✗ Le compte n'a pas changé", *expliquer(erreur, RACINE)]))
    finally:
        await moteur.dispose()
    if demande.json:
        return json.dumps(asdict(donne) if donne else None)
    if donne is None:
        return "Quelqu'un a déjà un mot de passe chez ce client."
    return (
        f"Lien de {donne.email}, valable une fois pendant {donne.heures} heures :\n{donne.chemin}"
    )


async def _donner(
    moteur: AsyncEngine, ordre: str, email: str, client: str, roles: list[str] | None
) -> LienDonne | None:
    """Fait le geste demandé, en une transaction.

    Args:
        moteur: Moteur du compte propriétaire.
        ordre: « inviter », « depanner » ou « premier ».
        email: Adresse e-mail saisie.
        client: Nom court du client.
        roles: Rôles demandés, ou None.

    Returns:
        Le lien, ou None si « premier » n'a rien à faire.

    Raises:
        GestionRefuseeError: Le client ou le compte ne convient pas.
    """
    async with AsyncSession(moteur, expire_on_commit=False) as session:
        attacher(session, await _client(moteur, client))
        await gestion.reserver_les_droits(session)
        if ordre == "premier" and not await gestion.personne_n_est_entre(session):
            return None
        if ordre == "depanner":
            compte, jeton = await gestion.depanner(session, email)
        else:
            cles = [await gestion.trouver_le_role(session, role) for role in roles or ()]
            compte, jeton = await gestion.inviter(session, email, cles or None)
        noms = await gestion.nommer_les_roles(session, compte)
        await session.commit()
    heures = int(liens.DUREE.total_seconds()) // 3600
    return LienDonne(gestion.chemin(jeton), compte.email, client, noms, heures)


async def _client(moteur: AsyncEngine, nom: str) -> UUID:
    """Cherche un client par son nom court.

    Args:
        moteur: Moteur du compte propriétaire.
        nom: Nom court.

    Returns:
        L'identifiant du client.

    Raises:
        GestionRefuseeError: Il n'existe pas, ou il est suspendu : le lien ne
            s'ouvrirait pas.
    """
    async with moteur.connect() as connexion:
        ligne = (
            await connexion.execute(
                sa.text("select id, actif from kora.tenants where identifiant = :nom"), {"nom": nom}
            )
        ).one_or_none()
    if ligne is None:
        raise gestion.GestionRefuseeError(f"Le client « {nom} » n'existe pas.")
    if not ligne.actif:
        raise gestion.GestionRefuseeError(f"Le client « {nom} » est suspendu.")
    return ligne.id


async def _joindre(moteur: AsyncEngine) -> None:
    """Vérifie que la base répond et qu'elle a toutes ses tables.

    Args:
        moteur: Moteur du compte propriétaire.

    Raises:
        SystemExit: PostgreSQL ne répond pas, ou la base n'est pas à la version du code.
        Exception: Une erreur imprévue, telle quelle.
    """
    try:
        attente = await migrer.en_attente(moteur)
    except migrer.VersionInconnueError as erreur:
        sys.exit(f"✗ {erreur}")
    except Exception as erreur:
        if not est_une_perte(erreur):
            raise
        sys.exit("✗ PostgreSQL ne répond pas, ou refuse le compte.")
    if attente:
        sys.exit("✗ La base n'est pas à jour. Lancez d'abord « kora-wrapper base migrer ».")


if __name__ == "__main__":
    sys.stdout.write(asyncio.run(executer(sys.argv[1:], os.environ)) + "\n")
