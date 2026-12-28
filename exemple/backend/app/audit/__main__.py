"""Commande du journal d'audit : « python -m app.audit ».

python -m app.audit lire --client=<id>       donne les dernières lignes d'un client
python -m app.audit verifier --client=<id>   dit si quelqu'un a retouché son journal

  --client <id>        identifiant du client, un UUID ; plusieurs pour « verifier »

  Pour « lire » :
  --nombre <n>         combien de lignes, de 1 à 1000 ; 20 sans précision
  --module <nom>       un module, ou le nom d'une table
  --depuis <moment>    premier moment, avec son fuseau : 2026-12-01T00:00:00+00:00
  --jusqu-a <moment>   moment où s'arrêter, exclu
  --personne <e-mail>  qui a agi

  Pour « verifier », avec un seul client :
  --repere <n>:<empreinte>   ce que ce contrôle avait rendu un autre jour

L'adresse du compte de l'application se lit dans KORA_BASE : il ne peut pas changer le journal.
Avec KORA_TRACE=1, une erreur est suivie de sa trace complète.

« kora audit » et « kora-wrapper audit » se servent de ces ordres, et lisent la réponse, en JSON.
Pour « lire », c'est une page du journal, comme dans contrats/journal.yaml. Pour « verifier »,
c'est {"clients": […]}, avec un « Controle » (app/audit/controle.py) par client.
"""

import argparse
import asyncio
import json
import os
import sys
import traceback
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime
from typing import Any, NoReturn, cast, override
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.audit import lecture
from app.audit.controle import controler
from app.audit.lecture import Filtre
from app.base import migrer
from app.base.audit import Trace, tables_suivies
from app.base.connexion import attacher, est_une_perte
from app.base.modeles import Modele
from app.comptes.modeles import Compte, normaliser_email
from app.diagnostic import expliquer
from app.droits.catalogue import catalogue_de
from app.principal import creer_api
from app.reglages import RACINE, Reglages

NOMBRE_MAXIMAL = 1000


class DemandeRefuseeError(Exception):
    """La demande ne peut pas être servie. Le message dit pourquoi."""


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


def _nombre(texte: str) -> int:
    """Lit un nombre de lignes.

    Args:
        texte: Ce qui a été donné.

    Returns:
        Le nombre.

    Raises:
        ValueError: Il ne convient pas.
    """
    if not 1 <= (nombre := int(texte)) <= NOMBRE_MAXIMAL:
        raise ValueError(texte)
    return nombre


def _moment(texte: str) -> datetime:
    """Lit un moment.

    Args:
        texte: Ce qui a été donné.

    Returns:
        Le moment.

    Raises:
        ValueError: Il ne se lit pas, ou n'a pas de fuseau : deux machines le liraient autrement.
    """
    if (moment := datetime.fromisoformat(texte)).tzinfo is None:
        raise ValueError(texte)
    return moment


def _repere(texte: str) -> tuple[int, bytes]:
    """Lit un repère noté plus tôt.

    Args:
        texte: « 1204:3fa9… ».

    Returns:
        Le numéro et l'empreinte.

    Raises:
        ValueError: Il ne se lit pas.
    """
    numero, _, empreinte = texte.partition(":")
    if len(octets := bytes.fromhex(empreinte)) != 32 or not 0 < int(numero) < 2**63:
        raise ValueError(texte)
    return int(numero), octets


async def executer(arguments: list[str], environnement: Mapping[str, str]) -> str:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme.
        environnement: Variables d'environnement, d'ordinaire os.environ.

    Returns:
        La réponse, en JSON.

    Raises:
        SystemExit: Les arguments ne conviennent pas, la base ne répond pas ou n'a pas de
            journal, ou la demande est refusée. Le message dit quoi faire.
    """
    ordres = _Arguments(add_help=False, allow_abbrev=False)
    choix = ordres.add_subparsers(dest="ordre", required=True, parser_class=_Arguments)
    lire = choix.add_parser("lire", add_help=False, allow_abbrev=False)
    lire.add_argument("--nombre", type=_nombre, default=20)
    lire.add_argument("--module")
    lire.add_argument("--depuis", type=_moment)
    lire.add_argument("--jusqu-a", type=_moment)
    lire.add_argument("--personne")
    verifier = choix.add_parser("verifier", add_help=False, allow_abbrev=False)
    verifier.add_argument("--repere", type=_repere)
    for lecteur in (lire, verifier):
        lecteur.add_argument("--client", type=UUID, action="append", required=True)
    demande = ordres.parse_args(arguments)
    if len(demande.client) > 1 and (demande.ordre == "lire" or demande.repere):
        sys.exit(__doc__)
    adresse = environnement.get("KORA_BASE")
    if not adresse:
        sys.exit("✗ KORA_BASE n'est pas réglé ; « kora audit » le fait.")
    moteur = migrer.ouvrir(adresse)
    try:
        await _joindre(moteur)
        if demande.ordre == "lire":
            return await _lire(moteur, demande)
        return json.dumps(
            {"clients": [await _verifier(moteur, c, demande.repere) for c in demande.client]}
        )
    except DemandeRefuseeError as refus:
        sys.exit(f"✗ {refus}")
    except Exception as erreur:
        if environnement.get("KORA_TRACE") == "1":
            traceback.print_exception(erreur)
        sys.exit("\n  ".join(["✗ Le journal ne se lit pas", *expliquer(erreur, RACINE)]))
    finally:
        await moteur.dispose()


async def _joindre(moteur: AsyncEngine) -> None:
    """Vérifie que la base répond et qu'elle tient un journal.

    Args:
        moteur: Moteur du compte de l'application.

    Raises:
        DemandeRefuseeError: PostgreSQL ne répond pas, ou la base n'a pas de journal.
        Exception: Une erreur imprévue, telle quelle.
    """
    try:
        async with moteur.connect() as connexion:
            present = await connexion.scalar(sa.text("select to_regclass('public.audit')::text"))
    except Exception as erreur:
        if not est_une_perte(erreur):
            raise
        raise DemandeRefuseeError(
            "PostgreSQL ne répond pas, ou refuse le compte de l'application."
        ) from None
    if present is None:
        raise DemandeRefuseeError(
            "Cette base n'a pas de journal d'audit. S'il reste des migrations, appliquez-les :"
            " « kora dev » le fait à son lancement, et « kora-wrapper base migrer » sur un"
            " serveur.\n  Pour un projet créé avant le journal, voir dans le manuel « Un nouveau"
            " module dans un projet déjà créé »."
        )


async def _verifier(
    moteur: AsyncEngine, client: UUID, repere: tuple[int, bytes] | None
) -> dict[str, Any]:
    """Contrôle le journal d'un client.

    Args:
        moteur: Moteur du compte de l'application.
        client: Le client.
        repere: Numéro et empreinte notés plus tôt.

    Returns:
        Le résultat, avec l'identifiant du client.
    """
    async with AsyncSession(moteur) as session:
        attacher(session, client, meme_ferme=True)
        vu = asdict(await controler(session, repere))
    if (premier := vu["premier"]) and premier["le"]:
        premier["le"] = premier["le"].isoformat()
    return {"client": str(client), **vu}


async def _lire(moteur: AsyncEngine, demande: argparse.Namespace) -> str:
    """Lit les dernières lignes d'un client.

    Args:
        moteur: Moteur du compte de l'application.
        demande: Les arguments lus.

    Returns:
        La page du journal, en JSON.

    Raises:
        DemandeRefuseeError: La personne ou le module n'existe pas.
    """
    # Jamais servie : elle connaît les tables de chaque module, et la phrase de chaque droit.
    api = creer_api(Reglages(hote="127.0.0.1", port=1, secret=""))
    phrases = {declare.nom: declare.phrase for declare in catalogue_de(api).values()}
    async with AsyncSession(moteur) as session:
        attacher(session, demande.client[0], meme_ferme=True)
        personne = None
        if demande.personne is not None:
            personne = await _chercher_la_personne(session, demande.personne)
        sources = () if demande.module is None else await _tables_de(session, demande.module)
        filtre = Filtre(
            personne=personne, sources=sources, depuis=demande.depuis, jusqu_a=demande.jusqu_a
        )
        page = await lecture.lire(session, filtre, None, phrases, demande.nombre)
    return page.model_dump_json()


async def _chercher_la_personne(session: AsyncSession, email: str) -> UUID:
    """Cherche un compte par son adresse, même s'il ne peut plus entrer.

    Args:
        session: Session de la base.
        email: Adresse saisie.

    Returns:
        Son identifiant.

    Raises:
        DemandeRefuseeError: Personne n'a cette adresse chez ce client.
    """
    email = normaliser_email(email)
    trouve = await session.scalar(sa.select(Compte.id).where(Compte.email == email))
    if trouve is None:
        raise DemandeRefuseeError(f"Personne n'a l'adresse « {email} » chez ce client.")
    return trouve


async def _tables_de(session: AsyncSession, nom: str) -> list[str]:
    """Trouve les tables d'un module.

    Args:
        session: Session de la base.
        nom: Nom court du module, comme « factures » ou « lots-10 », ou nom d'une table. Le socle
            n'est pas un module, et un module retiré n'a plus de code.

    Returns:
        Les tables.

    Raises:
        DemandeRefuseeError: Aucune table ne convient.
    """
    dossier = f"app.modules.{nom.replace('-', '_')}."
    du_module = [
        cast("type[Modele]", lie.class_).__tablename__
        for lie in Modele.registry.mappers
        if lie.class_.__module__.startswith(dossier)
    ]
    if du_module:
        return du_module
    suivies = await tables_suivies(session)
    if nom in suivies:
        return [nom]
    if await session.scalar(sa.select(sa.exists().where(Trace.source == nom))):
        return [nom]
    connues = "\n    ".join(sorted(suivies))
    raise DemandeRefuseeError(
        f"Aucun module et aucune table ne s'appelle « {nom} ». Le journal suit :\n    {connues}"
    )


if __name__ == "__main__":
    sys.stdout.write(asyncio.run(executer(sys.argv[1:], os.environ)) + "\n")
