"""Commande des e-mails : « python -m app.courriel essayer <adresse> ».

Envoie un vrai message d'essai par la boîte que décrit KORA_COURRIEL, et dit s'il est parti.
« kora-wrapper courriel regler » s'en sert avant d'enregistrer la boîte : l'essai passe ainsi par
le même chemin que les messages de l'application.
"""

import os
import sys
from collections.abc import Mapping
from uuid import uuid7

from app import horloge, projet
from app.contacts import est_un_email
from app.courriel.boite import Boite, BoiteInvalideError
from app.courriel.expedition import demander_un_jeton, expedier
from app.courriel.message import Message, rediger
from app.travaux.travail import TravailRefuseError


def executer(arguments: list[str], environnement: Mapping[str, str]) -> str:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme.
        environnement: Variables d'environnement, d'ordinaire os.environ.

    Returns:
        Le texte à montrer.

    Raises:
        SystemExit: Les arguments ne conviennent pas, la boîte est mal réglée, ou le message n'est
            pas parti. Le texte dit pourquoi, sans aucun secret.
    """
    match arguments:
        case ["essayer", adresse]:
            pass
        case _:
            sys.exit(__doc__)
    try:
        boite = Boite.lire(environnement)
    except BoiteInvalideError as erreur:
        sys.exit(str(erreur))
    if boite is None:
        sys.exit("Aucune boîte d'envoi n'est réglée.")
    if not est_un_email(adresse):
        sys.exit(f"« {adresse} » n'est pas une adresse e-mail.")
    message = Message(
        numero=uuid7(),
        a=adresse,
        sujet=f"Essai de {projet.NOM}",
        texte="Bonjour,\n\nCe message vous parvient : la boîte d'envoi est bien réglée.\n\n"
        "Vous n'avez rien à faire.",
    )
    try:
        jeton = demander_un_jeton(boite.microsoft).texte if boite.microsoft else None
        expedier(boite, rediger(message, boite.expediteur, horloge.maintenant()), jeton=jeton)
    except TravailRefuseError as refus:
        sys.exit(str(refus))
    return "Message d'essai parti."


if __name__ == "__main__":
    sys.stdout.write(executer(sys.argv[1:], os.environ) + "\n")
