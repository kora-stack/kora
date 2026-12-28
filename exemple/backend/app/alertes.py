"""Bandeau des alertes du serveur : qui le voit, et la route qui l'ouvre.

Le wrapper de Kora surveille le serveur : disque presque plein, sauvegarde ratée, base muette… Il
prévient par e-mail, et aussi en haut des pages, chez ceux qui ont le droit « VOIR ». La route est
décrite dans contrats/alertes.yaml, et le canal dans app/direct.py.

Avec plusieurs clients, ce droit ne suffit pas : les ennuis du serveur ne regardent que ceux qui le
tiennent. Le réglage « alertes.client » du serveur dit lequel, et c'est le wrapper qui le contrôle.
"""

from typing import cast

from fastapi import APIRouter, Request

from app import direct
from app.base.client import nom_du_client
from app.comptes.acces import droit
from app.contrats.alertes import AccesAuDirect
from app.droits.catalogue import Droit
from app.reglages import Reglages

VOIR = "alertes.voir"

DROITS = (Droit(VOIR, "Voir les alertes du serveur en haut des pages"),)
"""Seul l'administrateur l'a au départ : les autres n'y peuvent rien."""

routeur = APIRouter()


@routeur.get("/api/alertes/acces", operation_id="suivreLesAlertes", dependencies=[droit(VOIR)])
async def suivre_les_alertes(requete: Request) -> AccesAuDirect:
    """Donne de quoi suivre les alertes du serveur.

    Elle répond aussi quand la base est arrêtée : c'est là que le bandeau sert le plus.

    Args:
        requete: La demande reçue.

    Returns:
        L'accès. Son jeton est vide si le wrapper n'a pas donné de clé, comme sous « kora dev ».
    """
    reglages = cast("Reglages", requete.app.state.reglages)
    client = nom_du_client(requete.headers, reglages)
    if reglages.direct is None or client is None:
        return AccesAuDirect(jeton=None)
    plusieurs = reglages.resolution != "aucune"
    return AccesAuDirect(
        jeton=direct.signer(reglages.direct, direct.ALERTES, client, plusieurs=plusieurs)
    )
