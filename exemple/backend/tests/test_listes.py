"""Lecture d'une liste page par page, sur un vrai PostgreSQL : ne compter que si besoin."""

from decimal import Decimal
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy import event

from app.base.connexion import Base
from app.base.listes import lire_page
from tests.donnees import Adresses, Facture, creer_client, creer_factures, ouverte

TAILLE = 3


async def feuilleter(
    base: Base, client: UUID, page: int, recherche: str = "F"
) -> tuple[int, list[str], int]:
    """Lit une page des factures d'un client, en comptant les requêtes de lecture.

    Args:
        base: La base ouverte.
        client: Client qui regarde.
        page: Numéro de la page.
        recherche: Début du numéro des factures voulues.

    Returns:
        Le total, les numéros de la page, et combien de requêtes ont lu les factures.
    """
    requetes: list[str] = []

    def noter(*details: object) -> None:
        """Garde une requête qui lit les factures.

        Args:
            *details: Ce que donne SQLAlchemy ; le texte de la requête est le troisième.
        """
        if "FROM factures_de_test" in str(details[2]):
            requetes.append(str(details[2]))

    async with base.session(client) as session:
        connexion = (await session.connection()).sync_connection
        assert connexion is not None
        event.listen(connexion, "before_cursor_execute", noter)
        voulues = sa.select(Facture).where(Facture.numero.startswith(recherche))
        total, lignes = await lire_page(session, voulues.order_by(Facture.numero), TAILLE, page)
        return total, [ligne.numero for ligne in lignes], len(requetes)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("nombre", "page", "lues", "requetes"),
    [
        pytest.param(0, 1, [], 1, id="aucune ligne"),
        pytest.param(2, 1, ["F1", "F2"], 1, id="première page incomplète"),
        pytest.param(3, 1, ["F1", "F2", "F3"], 2, id="page exactement pleine"),
        pytest.param(5, 1, ["F1", "F2", "F3"], 2, id="première page pleine"),
        pytest.param(5, 2, ["F4", "F5"], 1, id="dernière page incomplète"),
        pytest.param(5, 3, [], 2, id="page au-delà de la dernière"),
    ],
)
async def test_le_total_est_juste_et_n_est_compte_que_si_besoin(
    base_a_jour: Adresses, nombre: int, page: int, lues: list[str], requetes: int
) -> None:
    creer_factures(base_a_jour)
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))

    async with ouverte(base_a_jour.application) as base:
        for client, combien in ((acme, nombre), (globex, 7)):
            async with base.session(client) as session:
                session.add_all(
                    Facture(numero=f"F{rang}", montant=Decimal(1)) for rang in range(1, combien + 1)
                )
                # Écartée par la recherche : elle ne doit pas être comptée.
                session.add(Facture(numero="autre", montant=Decimal(1)))
        assert await feuilleter(base, acme, page) == (nombre, lues, requetes)
