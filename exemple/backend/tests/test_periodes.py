"""Périodes qui ne se chevauchent pas, tenues par un vrai PostgreSQL."""

import asyncio
import datetime
import io
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Annotated, Any, cast
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, Query
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import Field, NaiveDatetime
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]

from app.base import corbeille
from app.base.client import SessionDuClient
from app.base.connexion import Base, TravailArreteError, agir_pour
from app.base.modeles import Jetable, Modele
from app.base.periodes import (
    Essai,
    Periode,
    dire_le_chevauchement,
    interdire_les_chevauchements,
    lire_les_periodes,
    lire_les_periodes_prises,
    nom_de_la_periode,
    periodes,
    permettre_les_chevauchements,
)
from app.base.portees import dire_les_limites
from app.base.renommage import renommer_une_colonne
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    suivre_les_changements,
)
from app.base.unicite import DejaPrisError
from app.comptes.acces import droit
from app.contrats.commun import ControleDImport, ImportFait
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from app.tableur.classeur import Classeur, Colonne
from app.tableur.entree import EntreeExcel
from app.tableur.importation import Import
from tests.donnees import attendre_en_base, attendre_un_bloque, jouer
from tests.scene import Scene, connecter

TABLE = "projections_de_test"
LIRE = "projections.lire"
MODIFIER = "projections.modifier"
ADRESSE = "/api/projections-de-test"
OCCUPEE = "Cette salle est déjà prise."
SOIREE = f"{OCCUPEE[:-1]}, le 12/03/2027 de 20\u00a0h\u00a000 à 22\u00a0h\u00a000."
CHAMBRE = "Cette chambre est déjà réservée."
SIEGE = "Ce siège est déjà loué."


class Projection(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        film: Ce qui passe.
        salle: Où. Une projection la prend du début à la fin.
        debut: Quand elle commence.
        fin: Quand elle finit.
        etat: « annulee » rend la salle.
        siege: Loué pour quelques minutes, à partir de « loue_le ».
        loue_le: Début de cette location.
        minutes: Sa durée.
        chambre: Celle de l'acteur invité.
        arrivee: Son jour d'arrivée.
        depart: Son jour de départ. La chambre est libre ce jour-là.
    """

    __tablename__ = TABLE

    film: Mapped[str]
    salle: Mapped[str | None]
    debut: Mapped[datetime.datetime | None] = mapped_column(
        sa.DateTime,
        info=periodes(Periode(("salle",), OCCUPEE, fin="fin", sauf=("etat", "annulee"))),
    )
    fin: Mapped[datetime.datetime | None] = mapped_column(sa.DateTime)
    etat: Mapped[str | None]
    siege: Mapped[int | None]
    loue_le: Mapped[datetime.datetime | None] = mapped_column(
        sa.DateTime, info=periodes(Periode(("salle", "siege"), SIEGE, duree="minutes"))
    )
    minutes: Mapped[int | None] = mapped_column(sa.BigInteger)
    chambre: Mapped[UUID | None]
    arrivee: Mapped[datetime.date | None] = mapped_column(
        info=periodes(Periode(("chambre",), CHAMBRE, fin="depart"))
    )
    depart: Mapped[datetime.date | None]


class ProjectionSaisie(Forme):
    """Ce qu'une personne remplit."""

    film: str = Field(min_length=1)
    salle: str | None = None
    debut: NaiveDatetime | None = None
    fin: NaiveDatetime | None = None
    etat: str | None = None
    siege: int | None = None
    loue_le: NaiveDatetime | None = None
    minutes: int | None = None
    chambre: UUID | None = None
    arrivee: datetime.date | None = None
    depart: datetime.date | None = None


class ProjectionLue(ProjectionSaisie):
    """Une projection."""

    id: UUID
    version: int


DROITS = (Droit(LIRE, "Voir les projections", membre=True),)
routeur = APIRouter(prefix=ADRESSE)


def rendre(ligne: Projection) -> ProjectionLue:
    """Met une ligne dans la forme de l'API.

    Args:
        ligne: La ligne.

    Returns:
        La projection.
    """
    champs = {nom: getattr(ligne, nom) for nom in ProjectionLue.model_fields}
    return ProjectionLue.model_validate(champs)


async def ajouter(session: SessionDuClient, saisie: ProjectionSaisie) -> ProjectionLue:
    """Ajoute une projection, sans penser à sa salle.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        La projection.
    """
    ligne = Projection(**saisie.model_dump())
    session.add(ligne)
    await session.flush()
    return rendre(ligne)


async def modifier(session: SessionDuClient, id: UUID, saisie: ProjectionSaisie) -> ProjectionLue:
    """Remplace les champs d'une projection.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses champs.

    Returns:
        La projection.
    """
    ordre = sa.update(Projection).where(Projection.id == id).values(**saisie.model_dump())
    return rendre((await session.scalars(ordre.returning(Projection))).one())


async def jeter(session: SessionDuClient, id: UUID, version: Annotated[int, Query()]) -> None:
    """Met une projection dans la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.
        version: Version que la personne a lue.
    """
    assert await corbeille.jeter(session, Projection, id, version)


async def remettre(session: SessionDuClient, id: UUID) -> ProjectionLue:
    """Sort une projection de la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        La projection.
    """
    ligne = await corbeille.remettre(session, Projection, id)
    assert ligne
    return rendre(ligne)


IMPORT = Import(
    Classeur(
        "Projections",
        ProjectionLue,
        (
            Colonne("Film", "film"),
            Colonne("Salle", "salle"),
            Colonne("Début", "debut"),
            Colonne("Fin", "fin"),
            Colonne("État", "etat"),
            Colonne("Siège", "siege"),
            Colonne("Loué le", "loue_le"),
            Colonne("Minutes", "minutes"),
        ),
    ),
    ProjectionSaisie,
    lambda saisie: saisie,
    uniques=Projection,
)


async def controler(entree: EntreeExcel) -> ControleDImport:
    """Dit ce que donnerait un fichier.

    Args:
        entree: Le fichier.

    Returns:
        Ce qui ne va pas.
    """
    return await entree.controler(IMPORT)


async def importer_tout(session: SessionDuClient, entree: EntreeExcel) -> ImportFait:
    """Ajoute tout un fichier, ou rien.

    Args:
        session: Session de la base.
        entree: Le fichier.

    Returns:
        Le nombre de projections ajoutées.
    """
    return await entree.ajouter(IMPORT, lambda saisie: ajouter(session, saisie))


_ACCES = [droit(LIRE)]
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=_ACCES, status_code=201)
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=_ACCES)
routeur.add_api_route("/{id}", jeter, methods=["DELETE"], dependencies=_ACCES, status_code=204)
routeur.add_api_route("/corbeille/{id}", remettre, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/import/controle", controler, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/import", importer_tout, methods=["POST"], dependencies=_ACCES)

MODULES = (Module("Projections", DROITS, routeur),)


def creer_la_table() -> None:
    """Crée la table des projections, sans encore de règle."""
    creer_table_du_client(
        TABLE,
        sa.Column("film", sa.Text, nullable=False),
        sa.Column("salle", sa.Text),
        sa.Column("debut", sa.DateTime),
        sa.Column("fin", sa.DateTime),
        sa.Column("etat", sa.Text),
        sa.Column("siege", sa.Integer),
        sa.Column("loue_le", sa.DateTime),
        sa.Column("minutes", sa.BigInteger),
        sa.Column("chambre", sa.Uuid),
        sa.Column("arrivee", sa.Date),
        sa.Column("depart", sa.Date),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)


def creer_les_regles() -> None:
    """Interdit deux films ensemble, et de louer deux fois un siège ou une chambre."""
    interdire_les_chevauchements(TABLE, "salle", debut="debut", fin="fin", sauf=("etat", "annulee"))
    interdire_les_chevauchements(TABLE, "salle", "siege", debut="loue_le", duree="minutes")
    interdire_les_chevauchements(TABLE, "chambre", debut="arrivee", fin="depart")


@pytest.fixture
def awa(scene: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui tient le cinéma.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_la_table, creer_les_regles)
    scene.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    with scene.ouvrir(modules=MODULES, developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


def soir(heure: str, jour: int = 12) -> str:
    """Écrit un moment de mars 2027.

    Args:
        heure: L'heure, comme « 20:00 ».
        jour: Le jour.

    Returns:
        Le moment, tel que l'API le reçoit.
    """
    return f"2027-03-{jour}T{heure}"


def film(salle: str | None, de: str | None, a: str | None, **champs: object) -> dict[str, object]:
    """Prépare une projection, le soir du 12 mars.

    Args:
        salle: Sa salle.
        de: Son heure de début.
        a: Son heure de fin.
        **champs: Ses autres champs.

    Returns:
        La saisie.
    """
    dates = {"debut": de and soir(de), "fin": a and soir(a)}
    return {"film": "Yeelen", "salle": salle} | dates | champs


@pytest.mark.parametrize(
    ("de", "a", "passe"),
    [
        ("20:30", "21:00", False),
        ("19:00", "23:00", False),
        ("19:00", "20:01", False),
        ("21:59", "23:00", False),
        ("20:00", "22:00", False),
        # La fin est libre pour la suivante, et le début pour celle d'avant.
        ("22:00", "23:59", True),
        ("18:00", "20:00", True),
    ],
)
def test_deux_films_ne_se_chevauchent_pas(awa: TestClient, de: str, a: str, *, passe: bool) -> None:
    assert awa.post(ADRESSE, json=film("Salle 1", "20:00", "22:00")).status_code == 201
    assert awa.post(ADRESSE, json=film("Salle 2", de, a)).status_code == 201
    # Les majuscules ne comptent pas.
    reponse = awa.post(ADRESSE, json=film("SALLE 1", de, a))
    if passe:
        assert reponse.status_code == 201, reponse.text
        return
    assert (reponse.status_code, reponse.json()["type"]) == (409, "kora:deja-pris")
    assert reponse.json()["erreurs"] == [{"champ": "body.debut", "message": SOIREE}]
    assert reponse.json()["detail"] == OCCUPEE


def test_une_projection_se_deplace_sans_se_gener(awa: TestClient) -> None:
    premiere = awa.post(ADRESSE, json=film("Salle 1", "20:00", "22:00")).json()
    adresse = f"{ADRESSE}/{premiere['id']}"
    assert awa.put(adresse, json=film("Salle 1", "20:30", "22:30")).status_code == 200
    assert awa.post(ADRESSE, json=film("Salle 1", "22:30", "23:30")).status_code == 201
    refus = awa.put(adresse, json=film("Salle 1", "21:00", "23:00"))
    assert "de 22\u00a0h\u00a030 à 23\u00a0h\u00a030." in refus.json()["erreurs"][0]["message"]


def test_la_periode_de_nuit_dit_ses_deux_jours(awa: TestClient) -> None:
    nuit = film("Salle 1", "23:00", None) | {"fin": soir("01:00", 13)}
    assert awa.post(ADRESSE, json=nuit).status_code == 201
    refus = awa.post(ADRESSE, json=film("Salle 1", "23:30", "23:45")).json()["erreurs"][0]
    assert refus["message"] == (
        f"{OCCUPEE[:-1]}, du 12/03/2027 à 23\u00a0h\u00a000 au 13/03/2027 à 1\u00a0h\u00a000."
    )


@pytest.mark.parametrize(
    ("salle", "de", "a"),
    [(None, "20:00", "22:00"), ("Salle 1", None, "22:00"), ("Salle 1", "20:00", None)],
)
def test_une_valeur_vide_ne_compare_rien(
    awa: TestClient, salle: str | None, de: str | None, a: str | None
) -> None:
    for _ in range(2):
        assert awa.post(ADRESSE, json=film(salle, de, a)).status_code == 201


def test_une_duree_a_la_place_de_la_fin(awa: TestClient) -> None:
    def louer(siege: int, heure: str, minutes: int) -> Any:  # noqa: ANN401
        """Loue un siège de la salle 1.

        Args:
            siege: Son numéro.
            heure: À partir de quand.
            minutes: Combien de temps.

        Returns:
            La réponse de l'API.
        """
        location = {"siege": siege, "loue_le": soir(heure), "minutes": minutes}
        return awa.post(ADRESSE, json=film("Salle 1", None, None, **location))

    assert louer(4, "14:30", 45).status_code == 201
    assert louer(5, "14:30", 45).status_code == 201
    refus = louer(4, "15:00", 30)
    assert refus.json()["erreurs"] == [
        {
            "champ": "body.loue_le",
            "message": f"{SIEGE[:-1]}, le 12/03/2027 de 14\u00a0h\u00a030 à 15\u00a0h\u00a015.",
        }
    ]
    assert louer(4, "15:15", 30).status_code == 201


def test_une_chambre_se_libere_le_jour_du_depart(awa: TestClient) -> None:
    def loger(arrivee: str, depart: str) -> Any:  # noqa: ANN401
        """Loge un acteur, toujours dans la même chambre.

        Args:
            arrivee: Son jour d'arrivée.
            depart: Son jour de départ.

        Returns:
            La réponse de l'API.
        """
        dates = {"arrivee": arrivee, "depart": depart}
        return awa.post(ADRESSE, json={"film": "Tilaï", "chambre": str(UUID(int=7))} | dates)

    assert loger("2027-03-12", "2027-03-15").status_code == 201
    assert loger("2027-03-15", "2027-03-16").status_code == 201
    refus = loger("2027-03-14", "2027-03-15").json()["erreurs"][0]
    assert refus["message"] == f"{CHAMBRE[:-1]}, du 12/03/2027 au 15/03/2027."


@pytest.mark.parametrize("fin", ["21:00", "20:30"])
def test_une_periode_vide_ou_a_l_envers_n_en_cache_pas_une_autre(awa: TestClient, fin: str) -> None:
    assert awa.post(ADRESSE, json=film("S", "20:00", "22:00")).status_code == 201
    # Ici, aucune contrainte ne dit que la fin vient après le début : elle n'occupe rien.
    assert awa.post(ADRESSE, json=film("S", "21:00", fin)).status_code == 201
    refus = awa.post(ADRESSE, json=film("S", "21:30", "23:00"))
    assert refus.status_code == 409, refus.text
    assert refus.json()["erreurs"] == [{"champ": "body.debut", "message": SOIREE}]
    # Le contrôle d'un fichier voit la même chose, et ces lignes n'y gênent pas non plus.
    jour = "12/03/2027"
    dit = importer(
        awa,
        ("Yeelen", "S", f"{jour} 21:30", f"{jour} 23:00"),
        ("Tilaï", "T", f"{jour} 20:00", f"{jour} 22:00"),
        ("Yaaba", "T", f"{jour} 21:00", f"{jour} {fin}"),
        ("Samba", "T", f"{jour} 21:30", f"{jour} 23:00"),
        ("Finyè", "S", f"{jour} 21:00", f"{jour} {fin}"),
    )
    assert [(r["ligne"], r["raison"]) for r in dit["refus"]] == [
        (2, SOIREE),
        (5, f"{OCCUPEE} Voyez la ligne 3."),
    ]


def test_une_duree_nulle_n_en_cache_pas_une_autre(awa: TestClient) -> None:
    for heure, minutes, statut in (("14:00", 60, 201), ("14:30", 0, 201), ("14:40", 60, 409)):
        louer = film("S", None, None, siege=4, loue_le=soir(heure), minutes=minutes)
        assert awa.post(ADRESSE, json=louer).status_code == statut, heure


def test_ce_qui_est_annule_ou_supprime_rend_la_salle(awa: TestClient) -> None:
    premiere = awa.post(ADRESSE, json=film("Salle 1", "20:00", "22:00")).json()
    adresse = f"{ADRESSE}/{premiere['id']}"
    annulee = film("Salle 1", "20:00", "22:00", etat="annulee")
    assert awa.put(adresse, json=annulee).status_code == 200
    seconde = awa.post(ADRESSE, json=film("Salle 1", "21:00", "23:00")).json()
    # Une annulée de plus n'a besoin de rien.
    assert awa.post(ADRESSE, json=annulee).status_code == 201
    # Confirmée de nouveau, elle reprend la salle : quelqu'un l'a.
    assert awa.put(adresse, json=film("Salle 1", "20:00", "22:00")).status_code == 409
    jete = awa.delete(f"{ADRESSE}/{seconde['id']}", params={"version": 1})
    assert jete.status_code == 204
    assert awa.put(adresse, json=film("Salle 1", "20:00", "22:00")).status_code == 200
    # Sa fiche n'est pas ouverte : ni champ, ni période.
    refus = awa.post(f"{ADRESSE}/corbeille/{seconde['id']}")
    assert (refus.status_code, refus.json()["detail"]) == (409, OCCUPEE)
    assert "2027" not in refus.text


def test_deux_clients_ne_se_genent_pas(scene: Scene, awa: TestClient) -> None:
    scene.inscrire("ama@exemple.ci", role=ADMINISTRATEUR, client=scene.globex)
    with scene.ouvrir("globex", modules=MODULES, developpement=True) as ama:
        connecter(ama, "ama@exemple.ci")
        assert ama.post(ADRESSE, json=film("Salle 1", "19:00", "21:00")).status_code == 201
        assert awa.post(ADRESSE, json=film("Salle 1", "20:00", "22:00")).status_code == 201
        # La phrase donne la période du sien, pas celle de l'autre client.
        refus = ama.post(ADRESSE, json=film("Salle 1", "20:30", "21:30"))
        assert "de 19\u00a0h\u00a000 à 21\u00a0h\u00a000." in refus.text


def test_a_la_meme_seconde_une_seule_passe(awa: TestClient) -> None:
    heures = [("20:00", "22:00"), ("20:30", "21:00"), ("21:00", "23:00")] * 2
    # Toutes se chevauchent, sauf les deux dernières entre elles.
    with ThreadPoolExecutor() as ensemble:
        envois = [ensemble.submit(awa.post, ADRESSE, json=film("S", *h)) for h in heures]
    codes = [envoi.result().status_code for envoi in envois]
    assert set(codes) == {201, 409}
    passees = sorted(h for h, code in zip(heures, codes, strict=True) if code == 201)
    assert passees in ([("20:00", "22:00")], [("20:30", "21:00"), ("21:00", "23:00")])


def envoyer(visite: TestClient, chemin: str, *lignes: tuple[object, ...]) -> Response:
    """Envoie un fichier Excel.

    Args:
        visite: Navigateur de qui l'envoie.
        chemin: La fin de la route.
        *lignes: Les cases de chaque projection, dans l'ordre des colonnes.

    Returns:
        La réponse.
    """
    titres = ("Film", "Salle", "Début", "Fin", "État", "Siège", "Loué le", "Minutes")
    sortie = io.BytesIO()
    with cast("Any", Workbook(sortie, {"in_memory": True})) as classeur:
        feuille = classeur.add_worksheet("Projections")
        for rang, ligne in enumerate([titres, *lignes]):
            feuille.write_row(rang, 0, ligne)
    genre = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return visite.post(
        f"{ADRESSE}/{chemin}",
        content=sortie.getvalue(),
        headers={"Content-Type": genre, "Idempotency-Key": str(uuid7())},
    )


def importer(visite: TestClient, *lignes: tuple[object, ...]) -> Any:  # noqa: ANN401
    """Fait contrôler un fichier Excel.

    Args:
        visite: Navigateur de qui l'envoie.
        *lignes: Les cases de chaque projection, dans l'ordre des colonnes.

    Returns:
        Ce que l'API en dit.
    """
    reponse = envoyer(visite, "import/controle", *lignes)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_un_fichier_dit_la_ligne_a_corriger(awa: TestClient) -> None:
    assert awa.post(ADRESSE, json=film("Salle 1", "20:00", "22:00")).status_code == 201
    jour = "12/03/2027"
    dit = importer(
        awa,
        ("Yeelen", "salle 1", f"{jour} 21:00", f"{jour} 23:00"),
        ("Tilaï", "Salle 2", f"{jour} 20:00", f"{jour} 22:00"),
        ("Yaaba", "Salle 2", f"{jour} 18:00", f"{jour} 20:00"),
        ("Samba", "SALLE 2", f"{jour} 19:00", f"{jour} 19:30"),
        ("Buud Yam", "Salle 2", f"{jour} 20:00", f"{jour} 22:00", "annulee"),
        ("Finyè", "Salle 2", f"{jour} 21:30", f"{jour} 22:30"),
        ("Finyè", "Salle 2", f"{jour} 22:00", f"{jour} 22:30"),
        ("Finyè", "Salle 2", "", "", "", 4, f"{jour} 14:30", 45),
        ("Finyè", "Salle 2", "", "", "", 4, f"{jour} 15:00", 45),
    )
    refus = [(r["ligne"], r["colonne"], r["raison"]) for r in dit["refus"]]
    assert refus == [
        (2, "Début", SOIREE),
        (5, "Début", f"{OCCUPEE} Voyez la ligne 4."),
        (7, "Début", f"{OCCUPEE} Voyez la ligne 3."),
        (10, "Loué le", f"{SIEGE} Voyez la ligne 9."),
    ]
    assert dit["prets"] == 5


def test_une_personne_limitee_se_heurte_a_ce_qu_elle_ne_voit_pas(scene: Scene) -> None:
    """La base regarde tout, dit la seule période, et rend à la personne ses limites d'avant."""

    def limiter_la_table() -> None:
        """Fait suivre à la table la portée de ses droits, comme la migration d'un module."""
        limiter(TABLE, lire=LIRE, modifier=MODIFIER, supprimer=MODIFIER)

    jouer(scene.adresses, creer_la_table, creer_les_regles, limiter_la_table)
    awa, koffi = (scene.inscrire(f"{nom}@exemple.ci") for nom in ("awa", "koffi"))
    huit, dix = (datetime.datetime.fromisoformat(soir(h)) for h in ("20:00", "22:00"))
    limites = sa.select(sa.func.current_setting("kora.limites", True))

    async def essayer(base: Base) -> tuple[str, str]:
        """Laisse Koffi prendre la salle, puis Awa la vouloir.

        Args:
            base: La base ouverte.

        Returns:
            Les deux phrases du refus d'Awa.
        """

        async def voir(session: AsyncSession) -> list[str]:
            """Lit les films, avec une requête qui ne pense pas aux portées.

            Args:
                session: Session de la base.

            Returns:
                Leurs noms.
            """
            return list(await session.scalars(sa.select(Projection.film)))

        async def prendre_au_milieu(session: AsyncSession) -> None:
            """Veut la salle de Koffi, sans perdre le reste du travail si elle est prise.

            Args:
                session: Session d'Awa.
            """
            async with session.begin_nested():
                session.add(Projection(film="Trop tard", salle="S", debut=huit, fin=dix))
                await session.flush()

        async def prendre() -> None:
            """Veut la salle de Koffi, dans un travail à part."""
            async with base.session(scene.acme) as session:
                await agir_pour(session, awa.id)
                await dire_les_limites(session, {LIRE: "siennes"})
                session.add(Projection(film="Trop tard", salle="S", debut=huit, fin=dix))

        async with base.session(scene.acme) as session:
            await agir_pour(session, koffi.id)
            await dire_les_limites(session, {LIRE: "siennes"})
            session.add(Projection(film="Secret de Koffi", salle="S", debut=huit, fin=dix))
        async with base.session(scene.acme) as session:
            await agir_pour(session, awa.id)
            await dire_les_limites(session, {LIRE: "siennes", MODIFIER: "siennes"})
            avant = await session.scalar(limites)
            # Un contrôle qui passe ne laisse rien voir de plus.
            session.add(Projection(film="Celui d'Awa", salle="T", debut=huit, fin=dix))
            await session.flush()
            assert await session.scalar(limites) == avant
            assert await voir(session) == ["Celui d'Awa"]
            # Un refus rattrapé par un point de reprise non plus.
            with pytest.raises(DBAPIError, match="période déjà prise") as brut:
                await prendre_au_milieu(session)
            assert await session.scalar(limites) == avant
            assert await voir(session) == ["Celui d'Awa"]
            assert "Koffi" not in str(brut.value)
            assert str(koffi.id) not in str(brut.value)
        with pytest.raises(DejaPrisError) as refus:
            await prendre()
        return str(refus.value), refus.value.phrase

    assert scene.faire(essayer) == (OCCUPEE, SOIREE)


@pytest.mark.parametrize("minutes", [2_147_483_647, 10**12])
def test_une_duree_demesuree_ne_casse_rien(awa: TestClient, minutes: int) -> None:
    """PostgreSQL compte au-delà de l'an 9999. Python, non : la période s'arrête là."""
    location = {"siege": 4, "loue_le": soir("14:30"), "minutes": minutes}
    longue = film("Salle 1", None, None, **location | {"loue_le": "9000-01-01T00:00"})
    assert awa.post(ADRESSE, json=longue).status_code == 201
    courte = location | {"loue_le": "9001-01-01T00:00", "minutes": 5}
    refus = awa.post(ADRESSE, json=film("Salle 1", None, None, **courte))
    assert refus.status_code == 409
    assert refus.json()["erreurs"][0]["message"].endswith("au 31/12/9999 à 23\u00a0h\u00a059.")
    dit = importer(awa, ("Yaaba", "Salle 1", "", "", "", 4, "01/01/9001 00:00", minutes))
    assert [r["colonne"] for r in dit["refus"]] == ["Loué le"]


def test_la_phrase_garde_son_ton() -> None:
    prise = "le 12/03/2027 de 9\u00a0h\u00a000 à 10\u00a0h\u00a000"
    assert dire_le_chevauchement("Déjà pris", prise) == f"Déjà pris, {prise}."
    assert dire_le_chevauchement("Déjà pris\u00a0!", prise) == f"Déjà pris\u00a0! L{prise[1:]}."


def test_deux_travaux_qui_s_attendent_ne_bloquent_personne(scene: Scene) -> None:
    """L'un des deux est arrêté tout de suite, et rien de lui ne reste."""
    jouer(scene.adresses, creer_la_table, creer_les_regles)
    huit, dix = (datetime.datetime.fromisoformat(soir(h)) for h in ("20:00", "22:00"))

    async def croiser(base: Base) -> tuple[list[object], set[str]]:
        """Fait prendre les deux mêmes salles à deux travaux, dans l'ordre inverse.

        Args:
            base: La base ouverte.

        Returns:
            Comment chacun finit, et les films enregistrés.
        """
        prets = asyncio.Barrier(2)

        async def remplir(nom: str, *salles: str) -> None:
            """Prend une salle, attend l'autre travail, puis prend la seconde.

            Args:
                nom: Le film.
                *salles: Les salles, dans l'ordre.
            """
            async with base.session(scene.acme) as session:
                for salle in salles:
                    session.add(Projection(film=nom, salle=salle, debut=huit, fin=dix))
                    await session.flush()
                    if salle == salles[0]:
                        await prets.wait()

        finis = await asyncio.gather(
            remplir("Yeelen", "S", "T"), remplir("Tilaï", "T", "S"), return_exceptions=True
        )
        async with base.session(scene.acme) as session:
            films = list(await session.scalars(sa.select(Projection.film)))
        assert len(films) == 2
        return list(finis), set(films)

    finis, films = scene.faire(croiser)
    arret = next(fini for fini in finis if fini is not None)
    assert isinstance(arret, TravailArreteError)
    assert arret.occupe
    assert films == {("Yeelen", "Tilaï")[finis.index(None)]}


def test_un_import_pris_dans_une_attente_croisee_ne_laisse_rien(
    scene: Scene, awa: TestClient
) -> None:
    """Le fichier prend la salle S et attend la T, que tient quelqu'un qui demande la S.

    PostgreSQL cherche une seule fois par attente si elle se croise avec une autre, une seconde
    après son début (« deadlock_timeout »), et arrête celui qui trouve. L'import doit donc être le
    dernier à attendre. Pour cela, un troisième travail le retient sur la salle U, entre la S et
    la T, jusqu'à ce que l'autre ait attendu la S trois fois ce délai, et donc cherché sans rien
    trouver. Une machine lente allonge le test, sans changer celui qui est arrêté.
    """
    huit, dix = (datetime.datetime.fromisoformat(soir(h)) for h in ("20:00", "22:00"))
    jour = "12/03/2027"
    lignes = [(f"Fichier {s}", s, f"{jour} 20:00", f"{jour} 22:00") for s in ("R", "S", "U", "T")]

    async def croiser(base: Base) -> tuple[Response, list[str]]:
        """Tient les salles U et T, lance l'import, demande la S, puis rend la U.

        Args:
            base: La base ouverte.

        Returns:
            Ce que l'import répond, et les films enregistrés.
        """
        async with (
            base.session(scene.acme) as retenue,
            base.session(scene.acme) as session,
            asyncio.TaskGroup() as groupe,
        ):
            for travail, salle in ((retenue, "U"), (session, "T")):
                travail.add(Projection(film="À la page", salle=salle, debut=huit, fin=dix))
                await travail.flush()
            autre = await session.scalar(sa.text("select pg_backend_pid()"))
            envoi = groupe.create_task(asyncio.to_thread(envoyer, awa, "import", *lignes))
            await attendre_un_bloque(retenue)
            session.add(Projection(film="À la page", salle="S", debut=huit, fin=dix))
            groupe.create_task(session.flush())
            await attendre_en_base(
                retenue,
                "select clock_timestamp() - waitstart"
                " > 3 * cast(current_setting('deadlock_timeout') as interval)"
                " from pg_locks where pid = :autre and not granted",
                autre=autre,
            )
            await retenue.rollback()
        async with base.session(scene.acme) as session:
            return envoi.result(), list(await session.scalars(sa.select(Projection.film)))

    reponse, films = scene.faire(croiser)
    assert reponse.status_code == 503, reponse.text
    assert reponse.json()["detail"] == (
        "Quelqu'un d'autre est en train de changer la même chose. Rien n'a été enregistré : "
        "réessayez dans un instant."
    )
    assert films == ["À la page", "À la page"]


@pytest.mark.parametrize(
    ("debut", "fin", "pris"),
    [("arrivee", "depart", {"chambre": UUID(int=7)}), ("debut", "fin", {"salle": "Bleue"})],
)
def test_une_salle_de_dix_ans_ne_coute_pas_plus_qu_une_neuve(
    scene: Scene, awa: TestClient, debut: str, fin: str, pris: dict[str, object]
) -> None:
    (champ, valeur) = next(iter(pris.items()))
    remplir = f"""
        insert into {TABLE} (id, film, {champ}, {debut}, {fin})
        select gen_random_uuid(), 'Film', :valeur, date '2010-01-01' + n, date '2010-01-02' + n
        from generate_series(cast(:de as int), cast(:a as int)) n
    """  # noqa: S608
    # Les lignes que cette transaction a lues dans la table, par un index ou non.
    lues = sa.text(
        "select coalesce(seq_tup_read, 0) + coalesce(idx_tup_fetch, 0)"
        " from pg_stat_xact_user_tables where relname = :table"
    )

    async def compter(base: Base) -> int:
        """Remplit la salle, puis y ajoute une période.

        Args:
            base: La base ouverte.

        Returns:
            Les lignes lues pour cette seule période.
        """
        async with base.session(scene.acme) as session:
            await session.execute(sa.text(remplir), {"valeur": valeur, "de": 1, "a": 1500})
            avant = await session.scalar(lues, {"table": TABLE})
            await session.execute(sa.text(remplir), {"valeur": valeur, "de": 1501, "a": 1501})
            return (await session.scalar(lues, {"table": TABLE}) or 0) - (avant or 0)

    assert scene.faire(compter) < 20


def test_des_periodes_a_essayer(scene: Scene, awa: TestClient) -> None:
    assert awa.post(ADRESSE, json=film("a, b", "20:00", "22:00")).status_code == 201
    debut, periode = lire_les_periodes(Projection)[0]
    huit, neuf, dix = (
        datetime.datetime.fromisoformat(soir(h)) for h in ("20:00", "21:00", "22:00")
    )

    async def lire(base: Base) -> list[bool]:
        """Essaie quatre périodes.

        Args:
            base: La base ouverte.

        Returns:
            Pour chacune, si elle est prise.
        """
        async with base.session(scene.acme) as session:
            voulus = [
                Essai(("A, b",), huit, neuf),
                Essai(("a",), huit, neuf),
                Essai(("a, b",), dix, dix + datetime.timedelta(hours=1)),
                Essai(("a, b",), neuf, dix),
            ]
            dites = await lire_les_periodes_prises(session, Projection, debut, periode, voulus)
            assert await lire_les_periodes_prises(session, Projection, debut, periode, []) == []
            assert dites[0].cle == dites[2].cle == dites[3].cle != dites[1].cle
            return [dite.prise is not None for dite in dites]

    assert scene.faire(lire) == [True, False, False, True]


def test_la_regle_se_pose_et_se_retire(scene: Scene) -> None:
    def remplir() -> None:
        """Ajoute trois projections, dont deux se gênent, comme le propriétaire de la table."""
        # Ce que fait « app/migrations/env.py » le temps d'une migration.
        op.execute(f"alter table {TABLE} no force row level security")
        for de, a in (("18:00", "23:00"), ("19:00", "20:00"), ("21:00", "22:00")):
            op.execute(
                f"insert into {TABLE} (tenant_id, id, film, salle, debut, fin) "  # noqa: S608
                f"values ('{scene.acme}', '{uuid7()}', 'Yeelen', 'S', '{soir(de)}', '{soir(a)}')"
            )

    jouer(scene.adresses, creer_la_table, remplir)
    with pytest.raises(RuntimeError, match="2 périodes en gênent une autre"):
        jouer(scene.adresses, creer_les_regles)

    def corriger() -> None:
        """Annule la plus longue, puis pose, retire et repose la règle."""
        longue = f"update {TABLE} set etat = 'annulee' where debut = '{soir('18:00')}'"  # noqa: S608
        op.execute(longue)
        creer_les_regles()
        # L'ordre des colonnes ne compte pas.
        permettre_les_chevauchements(TABLE, "siege", "salle", debut="loue_le")
        interdire_les_chevauchements(TABLE, "siege", "salle", debut="loue_le", duree="minutes")

    jouer(scene.adresses, corriger)


def test_personne_ne_peut_appeler_la_regle(scene: Scene) -> None:
    jouer(scene.adresses, creer_la_table, creer_les_regles)

    def controler_les_droits() -> None:
        """Lit les droits de la fonction."""
        lue = op.get_bind().execute(
            sa.text(
                "select prosecdef, proconfig, (select count(*) from aclexplode(proacl)"
                " where grantee <> proowner) as autres from pg_proc"
                " where oid = to_regproc('public.kora_periode')"
            )
        )
        definie, reglee, autres = lue.one()
        assert (definie, reglee, autres) == (False, ["search_path=pg_catalog, pg_temp"], 0)

    jouer(scene.adresses, controler_les_droits)


def test_une_regle_demande_une_fin_ou_une_duree(scene: Scene) -> None:
    jouer(scene.adresses, creer_la_table)

    def poser(fin: str | None, duree: str | None) -> None:
        """Pose une règle mal décrite.

        Args:
            fin: Sa colonne de fin.
            duree: Sa colonne de durée.
        """
        interdire_les_chevauchements(TABLE, "salle", debut="debut", fin=fin, duree=duree)

    for bouts in ((None, None), ("fin", "minutes")):
        with pytest.raises(ValueError, match="pas les deux"):
            jouer(scene.adresses, partial(poser, *bouts))


def test_une_colonne_renommee_garde_ses_regles(scene: Scene) -> None:
    def lire(*voulues: tuple[str, str]) -> Callable[[], None]:
        """Prépare la lecture des règles.

        Args:
            *voulues: Le début et les lieux de chacune, séparés par des espaces.

        Returns:
            Ce qui les compare.
        """

        def comparer() -> None:
            """Compare les noms des déclencheurs et des index."""
            attendus = sorted(nom_de_la_periode(TABLE, de, ou.split()) for de, ou in voulues)
            for source in (TABLE, "demandes_de_validation"):
                noms = op.get_bind().scalars(
                    sa.text(
                        "select tgname::text from pg_trigger where tgrelid = to_regclass(:source)"
                        " and tgfoid = to_regproc('public.kora_periode')"
                    ),
                    {"source": source},
                )
                # Les modules du projet ont peut-être aussi les leurs.
                assert sorted(nom for nom in noms if nom.startswith(TABLE)) == attendus
            index = {str(i["name"]) for i in sa.inspect(op.get_bind()).get_indexes(TABLE)}
            assert index.issuperset(attendus)

        return comparer

    def deranger() -> None:
        """Essaie la règle sous le nouveau nom des colonnes."""
        op.execute(f"alter table {TABLE} no force row level security")
        for _ in range(2):
            op.execute(
                f"insert into {TABLE} (tenant_id, id, film, lieu, debut, terme) "  # noqa: S608
                f"values ('{scene.acme}', '{uuid7()}', 'Yeelen', 'S', '{soir('20:00')}',"
                f" '{soir('22:00')}')"
            )

    jouer(
        scene.adresses,
        creer_la_table,
        creer_les_regles,
        lambda: renommer_une_colonne(TABLE, "salle", "lieu"),
        lambda: renommer_une_colonne(TABLE, "fin", "terme"),
        lambda: renommer_une_colonne(TABLE, "etat", "statut"),
        lire(("debut", "lieu"), ("loue_le", "lieu siege"), ("arrivee", "chambre")),
    )
    with pytest.raises(DBAPIError, match="période déjà prise"):
        jouer(scene.adresses, deranger)
    jouer(
        scene.adresses,
        lambda: renommer_une_colonne(TABLE, "lieu", "salle"),
        lire(("debut", "salle"), ("loue_le", "salle siege"), ("arrivee", "chambre")),
    )
