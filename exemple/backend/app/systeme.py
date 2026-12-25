"""État de l'application : la route « GET /api/etat ».

La page d'accueil et « kora dev » s'en servent pour savoir si l'API est prête.

La forme de la réponse vient de contrats/systeme.yaml. Pour la changer, on
modifie le contrat, puis on régénère les types ; un test compare les deux.
"""

from typing import cast

from fastapi import APIRouter, Request

from app import horloge
from app.base.connexion import Base
from app.comptes.acces import publique
from app.contrats.systeme import Etat, EtatDeLaBase
from app.reglages import Reglages

routeur = APIRouter()


# « operation_id » reprend l'operationId du contrat.
@routeur.get("/api/etat", operation_id="lireEtat", dependencies=[publique()])
async def lire_etat(requete: Request) -> Etat:
    """Dit que l'application est en marche, et si ses données sont disponibles.

    Route publique : elle ne donne ni version ni détail technique. Une base
    absente n'y est pas une erreur : l'application, elle, répond.

    Args:
        requete: La demande reçue, par laquelle on atteint la base.

    Returns:
        L'état, toujours « pret », celui de la base, et l'heure du serveur en temps
        universel.
    """
    base = cast("Base", requete.app.state.base)
    reglages = cast("Reglages", requete.app.state.reglages)
    # La page de bienvenue de « kora dev » ne se sert pas de la base : sans question, elle
    # la dirait prête après son arrêt. En production, une route publique n'en pose pas.
    prete = await base.sonder() if reglages.developpement else base.prete
    return Etat(
        etat="pret",
        base=EtatDeLaBase.prete if prete else EtatDeLaBase.indisponible,
        # En temps universel : la page l'affiche à l'heure du visiteur.
        heure=horloge.maintenant(),
    )
