"""Dates qui se suivent : ce que la base refuse, et ce que la personne en lit."""

import datetime
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.modeles import Jetable, Modele
from app.base.suites import TROP_TARD, TROP_TOT, suit
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    suivre_les_changements,
)
from app.comptes.acces import droit
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from tests.donnees import jouer
from tests.scene import Scene, connecter

TABLE = "sejours_de_test"
ADRESSE = "/api/sejours-de-test"
LIRE = "sejours.lire"


class Sejour(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        arrivee: Le jour où l'on arrive.
        depart: Un autre jour, plus tard.
        menage: Le jour du ménage : celui de l'arrivée, ou plus tard. Le champ est réservé.
        cle: Le jour où la clé est rendue. Le modèle ne dit rien de sa règle.
    """

    __tablename__ = TABLE

    arrivee: Mapped[datetime.date | None]
    depart: Mapped[datetime.date | None] = mapped_column(info=suit("arrivee"))
    menage: Mapped[datetime.date | None] = mapped_column(info=suit("arrivee", sous_l_autre=True))
    cle: Mapped[datetime.date | None]


class SejourSaisi(Forme):
    """Ce qu'une personne remplit."""

    arrivee: datetime.date | None = None
    depart: datetime.date | None = None
    menage: datetime.date | None = None
    cle: datetime.date | None = None


routeur = APIRouter(prefix=ADRESSE)


async def ajouter(session: SessionDuClient, saisie: SejourSaisi) -> None:
    """Ajoute un séjour, sans contrôler ses dates.

    Args:
        session: Session de la base.
        saisie: Ses champs.
    """
    session.add(Sejour(**saisie.model_dump()))


routeur.add_api_route("", ajouter, methods=["POST"], dependencies=[droit(LIRE)], status_code=204)
MODULE = Module("Séjours", (Droit(LIRE, "Voir les séjours", membre=True),), routeur)


def creer_la_table() -> None:
    """Crée la table des séjours et ses trois règles."""
    creer_table_du_client(
        TABLE,
        *(sa.Column(nom, sa.Date) for nom in ("arrivee", "depart", "menage", "cle")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.CheckConstraint('"depart" > "arrivee"', name="depart_apres"),
        sa.CheckConstraint('"menage" >= "arrivee"', name="menage_apres"),
        sa.CheckConstraint('"cle" >= "depart"', name="cle_apres"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)


@pytest.fixture
def awa(scene: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui tient l'hôtel.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table)
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=[MODULE], developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


@pytest.mark.parametrize(
    ("dates", "attendu"),
    [
        ({"arrivee": "2027-03-12", "depart": "2027-03-13"}, None),
        ({"arrivee": "2027-03-12", "depart": "2027-03-12"}, ("depart", TROP_TOT)),
        ({"arrivee": "2027-03-12", "menage": "2027-03-12"}, None),
        ({"arrivee": "2027-03-12", "menage": "2027-03-11"}, ("arrivee", TROP_TARD)),
        # La règle attend l'autre date.
        ({"depart": "2027-03-12"}, None),
        ({"arrivee": "2027-03-12"}, None),
    ],
)
def test_le_refus_de_la_base_devient_une_phrase(
    awa: TestClient, dates: dict[str, str], attendu: tuple[str, str] | None
) -> None:
    reponse = awa.post(ADRESSE, json=dates)
    if attendu is None:
        assert reponse.status_code == 204, reponse.text
        return
    champ, phrase = attendu
    assert reponse.status_code == 422, reponse.text
    assert reponse.json()["erreurs"] == [{"champ": f"body.{champ}", "message": phrase}]
    # Une date réservée ne se devine pas à la phrase.
    assert "2027" not in reponse.text


@pytest.mark.usefixtures("awa")
def test_une_regle_que_le_modele_ne_dit_pas_reste_une_erreur_du_code(scene: Scene) -> None:
    async def ecrire(base: Base) -> None:
        """Rend la clé avant de partir.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            jour = datetime.date(2027, 3, 12)
            session.add(Sejour(depart=jour, cle=jour - datetime.timedelta(days=1)))

    with pytest.raises(IntegrityError) as erreur:
        scene.faire(ecrire)
    # PostgreSQL joint d'habitude la ligne entière à ce refus. Pas sous l'isolation des clients : la
    # trace, qui va au journal, ne montre donc aucune date.
    assert "cle_apres" in str(erreur.value)
    assert "2027" not in str(erreur.value)
