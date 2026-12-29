"""Route des personnes à choisir, décrite dans contrats/personnes_a_choisir.yaml."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.base.client import SessionDuClient
from app.base.listes import PAR_PAGE, Nombre, Page, compter_les_pages
from app.comptes import personnes
from app.comptes.acces import LesDroits, Moi, connecte
from app.comptes.connexion import exiger_du_texte
from app.contrats.personnes_a_choisir import PersonneAChoisir, PersonnesAChoisir
from app.erreurs import ProblemeError

routeur = APIRouter()


@routeur.get(
    "/api/personnes-a-choisir",
    operation_id="chercherLesPersonnesAChoisir",
    dependencies=[connecte()],
)
async def chercher(
    session: SessionDuClient,
    droits: LesDroits,
    moi: Moi,
    recherche: Annotated[str, Query(max_length=200)] = "",
    page: Page = 1,
    nombre: Nombre = PAR_PAGE,
) -> PersonnesAChoisir:
    """Cherche des personnes de l'application, pour en désigner une dans un champ.

    Args:
        session: Session de la base.
        droits: Droits des rôles du client.
        moi: Session de la personne.
        recherche: Mots du nom, avec ou sans accents.
        page: Numéro de la page.
        nombre: Nombre de personnes d'une page.

    Returns:
        La page des personnes trouvées. Jamais un compte désactivé.

    Raises:
        ProblemeError: La personne n'ajoute et ne modifie rien : réponse 403.
    """
    if not personnes.peut_choisir(droits.droits(moi.compte.roles)):
        raise ProblemeError(
            403, "Il faut pouvoir ajouter ou modifier dans un module pour choisir une personne."
        )
    exiger_du_texte("recherche", recherche, place="query")
    total, trouvees = await personnes.chercher(session, recherche, nombre, page)
    return PersonnesAChoisir(
        total=total,
        pages=compter_les_pages(total, nombre),
        elements=[
            PersonneAChoisir(id=compte.id, nom=compte.nom, precision=precision)
            for compte, precision in trouvees
        ],
    )
