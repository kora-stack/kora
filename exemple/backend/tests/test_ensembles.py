"""Valeurs uniques à plusieurs colonnes : une salle ne passe pas deux films à la même heure."""

import datetime
import io
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Annotated, Any, cast
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter, Query
from fastapi.testclient import TestClient
from pydantic import Field, NaiveDatetime
from sqlalchemy.orm import Mapped, mapped_column
from xlsxwriter import Workbook  # pyright: ignore[reportMissingTypeStubs]

from app.base import corbeille
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.modeles import Jetable, Modele
from app.base.renommage import renommer_une_colonne
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    index_unique,
    ne_plus_rendre_unique,
    rendre_unique,
    suivre_les_changements,
)
from app.base.unicite import Ensemble, ensembles, lire_les_ensembles, lire_les_ensembles_pris
from app.comptes.acces import droit
from app.contrats.commun import ControleDImport
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from app.tableur.classeur import Classeur, Colonne
from app.tableur.entree import EntreeExcel
from app.tableur.importation import Import
from tests.donnees import jouer
from tests.scene import Scene, connecter

TABLE = "seances_de_test"
LIRE = "seances.lire"
ADRESSE = "/api/seances-de-test"
OCCUPEE = "Cette salle a déjà une séance à cette heure."
APPELE = "Mobile et Jour : une autre séance a déjà les deux."
SOIR = "2027-03-12T20:00"


class Seance(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        film: Ce qui passe.
        salle: Où. Deux séances peuvent avoir la même salle, ou la même heure, mais pas les deux.
        debut: Quand.
        mobile: Téléphone de qui a réservé la salle : une fois par jour.
        jour: Le jour où cette personne a appelé.
    """

    __tablename__ = TABLE
    __table_args__ = ensembles(
        Ensemble(("salle", "debut"), OCCUPEE),
        Ensemble(("mobile", "jour"), APPELE, chiffres=frozenset({"mobile"})),
    )

    film: Mapped[str]
    salle: Mapped[str | None]
    debut: Mapped[datetime.datetime | None] = mapped_column(sa.DateTime)
    mobile: Mapped[str | None]
    jour: Mapped[datetime.date | None]


class SeanceSaisie(Forme):
    """Ce qu'une personne remplit."""

    film: str = Field(min_length=1)
    salle: str | None = None
    debut: NaiveDatetime | None = None
    mobile: str | None = None
    jour: datetime.date | None = None


class SeanceLue(SeanceSaisie):
    """Une séance."""

    id: UUID
    version: int


DROITS = (Droit(LIRE, "Voir les séances", membre=True),)
routeur = APIRouter(prefix=ADRESSE)


def rendre(ligne: Seance) -> SeanceLue:
    """Met une ligne dans la forme de l'API.

    Args:
        ligne: La ligne.

    Returns:
        La séance.
    """
    champs = {nom: getattr(ligne, nom) for nom in SeanceLue.model_fields}
    return SeanceLue.model_validate(champs)


async def ajouter(session: SessionDuClient, saisie: SeanceSaisie) -> SeanceLue:
    """Ajoute une séance, sans penser à sa salle.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        La séance.
    """
    ligne = Seance(**saisie.model_dump())
    session.add(ligne)
    await session.flush()
    return rendre(ligne)


async def modifier(session: SessionDuClient, id: UUID, saisie: SeanceSaisie) -> SeanceLue:
    """Remplace les champs d'une séance.

    Args:
        session: Session de la base.
        id: Son identifiant.
        saisie: Ses champs.

    Returns:
        La séance.
    """
    ordre = sa.update(Seance).where(Seance.id == id).values(**saisie.model_dump())
    return rendre((await session.scalars(ordre.returning(Seance))).one())


async def jeter(session: SessionDuClient, id: UUID, version: Annotated[int, Query()]) -> None:
    """Met une séance dans la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.
        version: Version que la personne a lue.
    """
    assert await corbeille.jeter(session, Seance, id, version)


async def remettre(session: SessionDuClient, id: UUID) -> SeanceLue:
    """Sort une séance de la corbeille.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        La séance.
    """
    ligne = await corbeille.remettre(session, Seance, id)
    assert ligne
    return rendre(ligne)


IMPORT = Import(
    Classeur(
        "Séances",
        SeanceLue,
        (
            Colonne("Film", "film"),
            Colonne("Salle", "salle"),
            Colonne("Début", "debut"),
            Colonne("Mobile", "mobile"),
            Colonne("Jour", "jour"),
        ),
    ),
    SeanceSaisie,
    lambda saisie: saisie,
    uniques=Seance,
)


async def controler(entree: EntreeExcel) -> ControleDImport:
    """Dit ce que donnerait un fichier.

    Args:
        entree: Le fichier.

    Returns:
        Ce qui ne va pas.
    """
    return await entree.controler(IMPORT)


_ACCES = [droit(LIRE)]
routeur.add_api_route("", ajouter, methods=["POST"], dependencies=_ACCES, status_code=201)
routeur.add_api_route("/{id}", modifier, methods=["PUT"], dependencies=_ACCES)
routeur.add_api_route("/{id}", jeter, methods=["DELETE"], dependencies=_ACCES, status_code=204)
routeur.add_api_route("/corbeille/{id}", remettre, methods=["POST"], dependencies=_ACCES)
routeur.add_api_route("/import/controle", controler, methods=["POST"], dependencies=_ACCES)

MODULES = (Module("Séances", DROITS, routeur),)


def creer_la_table() -> None:
    """Crée la table des séances, sans encore de règle."""
    creer_table_du_client(
        TABLE,
        sa.Column("film", sa.Text, nullable=False),
        sa.Column("salle", sa.Text),
        sa.Column("debut", sa.DateTime),
        sa.Column("mobile", sa.Text),
        sa.Column("jour", sa.Date),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)


def creer_les_regles() -> None:
    """Interdit deux séances dans une salle à la même heure, et deux appels le même jour."""
    rendre_unique(TABLE, "salle", "debut")
    rendre_unique(TABLE, "mobile", "jour", chiffres={"mobile"})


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


def poser(visite: TestClient, salle: str | None, debut: str | None, **champs: object) -> Any:  # noqa: ANN401
    """Ajoute une séance.

    Args:
        visite: Navigateur de qui l'ajoute.
        salle: Sa salle.
        debut: Son heure.
        **champs: Ses autres champs.

    Returns:
        La réponse de l'API.
    """
    saisie = {"film": "Yeelen", "salle": salle, "debut": debut} | champs
    return visite.post(ADRESSE, json=saisie)


def test_une_salle_ou_une_heure_revient_mais_pas_les_deux(awa: TestClient) -> None:
    assert poser(awa, "Salle 1", SOIR).status_code == 201
    assert poser(awa, "Salle 1", "2027-03-12T22:00").status_code == 201
    autre = poser(awa, "Salle 2", SOIR).json()
    en_double = {"film": "Yeelen", "salle": "SALLE 1", "debut": SOIR}
    for refus in (
        poser(awa, "Salle 1", SOIR),
        # Les majuscules ne comptent pas, comme pour une valeur unique seule.
        awa.put(f"{ADRESSE}/{autre['id']}", json=en_double),
    ):
        assert (refus.status_code, refus.json()["type"]) == (409, "kora:deja-pris")
        assert refus.json()["detail"] == OCCUPEE
        assert refus.json()["erreurs"] == [{"champ": "body.debut", "message": OCCUPEE}]
    # Garder les siennes n'est pas les prendre à une autre.
    siennes = {"film": "Bal poussière", "salle": "Salle 2", "debut": SOIR}
    assert awa.put(f"{ADRESSE}/{autre['id']}", json=siennes).status_code == 200


@pytest.mark.parametrize(("salle", "debut"), [(None, SOIR), ("Salle 1", None), (None, None)])
def test_une_valeur_vide_ne_compare_rien(
    awa: TestClient, salle: str | None, debut: str | None
) -> None:
    for _ in range(2):
        assert poser(awa, salle, debut).status_code == 201


def test_d_un_telephone_seuls_les_chiffres_comptent(awa: TestClient) -> None:
    assert poser(awa, None, None, mobile="07 00 00 00 01", jour="2027-03-12").status_code == 201
    refus = poser(awa, None, None, mobile="07.00.00.00.01", jour="2027-03-12")
    assert refus.json()["erreurs"] == [{"champ": "body.jour", "message": APPELE}]
    assert poser(awa, None, None, mobile="07 00 00 00 01", jour="2027-03-13").status_code == 201


def test_une_seance_supprimee_libere_la_salle(awa: TestClient) -> None:
    premiere = poser(awa, "Salle 1", SOIR).json()
    assert awa.delete(f"{ADRESSE}/{premiere['id']}", params={"version": 1}).status_code == 204
    assert poser(awa, "Salle 1", SOIR).status_code == 201
    # Elle ne revient pas tant que la place est prise. Sa fiche n'est pas ouverte : pas de champ.
    refus = awa.post(f"{ADRESSE}/corbeille/{premiere['id']}")
    assert (refus.status_code, refus.json()["detail"]) == (409, OCCUPEE)
    assert "erreurs" not in refus.json()


def test_deux_clients_ne_se_genent_pas(scene: Scene, awa: TestClient) -> None:
    assert poser(awa, "Salle 1", SOIR).status_code == 201
    scene.inscrire("ama@exemple.ci", role=ADMINISTRATEUR, client=scene.globex)
    with scene.ouvrir("globex", modules=MODULES, developpement=True) as ama:
        connecter(ama, "ama@exemple.ci")
        assert poser(ama, "Salle 1", SOIR).status_code == 201


def test_a_la_meme_seconde_une_seule_passe(awa: TestClient) -> None:
    with ThreadPoolExecutor() as ensemble:
        envois = [ensemble.submit(poser, awa, "Salle 1", SOIR) for _ in range(6)]
    codes = sorted(envoi.result().status_code for envoi in envois)
    assert codes == [201, *[409] * 5]


def importer(visite: TestClient, *lignes: tuple[object, ...]) -> Any:  # noqa: ANN401
    """Fait contrôler un fichier Excel.

    Args:
        visite: Navigateur de qui l'envoie.
        *lignes: Le film, la salle, le début, le mobile et le jour de chaque séance.

    Returns:
        Ce que l'API en dit.
    """
    sortie = io.BytesIO()
    with cast("Any", Workbook(sortie, {"in_memory": True})) as classeur:
        feuille = classeur.add_worksheet("Séances")
        for rang, ligne in enumerate([("Film", "Salle", "Début", "Mobile", "Jour"), *lignes]):
            feuille.write_row(rang, 0, ligne)
    genre = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    reponse = visite.post(
        f"{ADRESSE}/import/controle",
        content=sortie.getvalue(),
        headers={"Content-Type": genre, "Idempotency-Key": str(uuid7())},
    )
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_une_phrase_sans_point_n_est_pas_collee_a_la_suivante(
    awa: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sans_point = tuple(replace(regle, phrase="Salle prise") for regle in lire_les_ensembles(Seance))
    table = cast("sa.Table", Seance.__table__)
    monkeypatch.setattr(table, "info", table.info | ensembles(*sans_point)["info"])
    seance = ("Yaaba", "Salle 2", "12/03/2027 20:00")
    (refus,) = importer(awa, seance, ("Tilaï", *seance[1:]))["refus"]
    assert refus["raison"] == "Salle prise. Voyez la ligne 2."


def test_un_fichier_dit_la_ligne_a_corriger(awa: TestClient) -> None:
    assert poser(awa, "Salle 1", SOIR).status_code == 201
    dit = importer(
        awa,
        ("Yeelen", "salle 1", "12/03/2027 20:00"),
        ("Yeelen", "Salle 1", "12/03/2027 22:00"),
        ("Tilaï", "Salle 2", "12/03/2027 20:00"),
        ("Yaaba", "Salle 2", "12/03/2027 20:00"),
        ("Wend Kuuni", "", "12/03/2027 20:00"),
        ("Wend Kuuni", "", "12/03/2027 20:00"),
    )
    refus = [(r["ligne"], r["colonne"], r["raison"]) for r in dit["refus"]]
    assert refus == [(2, "Début", OCCUPEE), (5, "Début", f"{OCCUPEE} Voyez la ligne 4.")]
    assert (dit["prets"], dit["a_corriger"]) == (4, 2)


def test_deux_valeurs_ne_se_melangent_pas(scene: Scene, awa: TestClient) -> None:
    poser(awa, "a, b", SOIR)
    salle = lire_les_ensembles(Seance)[0]
    soir = datetime.datetime.fromisoformat(SOIR)

    async def lire(base: Base) -> list[tuple[str, bool]]:
        """Essaie trois groupes de valeurs.

        Args:
            base: La base ouverte.

        Returns:
            Ce que chacun vaut.
        """
        async with base.session(scene.acme) as session:
            essais = [("A, b", soir), ("a", soir), ("a, b", soir)]
            pris = await lire_les_ensembles_pris(session, Seance, salle, essais)
            assert await lire_les_ensembles_pris(session, Seance, salle, []) == {}
            return [(pris[essai].cle, pris[essai].prise) for essai in essais]

    premier, seul, dernier = scene.faire(lire)
    assert premier == dernier
    assert (premier[1], seul[1]) == (True, False)
    assert premier[0] != seul[0]


def test_la_regle_se_pose_et_se_retire(scene: Scene) -> None:
    jouer(scene.adresses, creer_la_table)

    def remplir() -> None:
        """Ajoute deux séances identiques, comme le propriétaire de la table."""
        # Ce que fait « app/migrations/env.py » le temps d'une migration.
        op.execute(f"alter table {TABLE} no force row level security")
        for _ in range(2):
            op.execute(
                f"insert into {TABLE} (tenant_id, id, film, salle, debut) "  # noqa: S608
                f"values ('{scene.acme}', '{uuid7()}', 'Yeelen', 'Salle 1', '{SOIR}')"
            )

    jouer(scene.adresses, remplir)
    with pytest.raises(RuntimeError, match="salle, debut ne peuvent pas devenir uniques ensemble"):
        jouer(scene.adresses, creer_les_regles)

    def corriger() -> None:
        """Change la salle de l'une des deux, puis pose, retire et repose la règle."""
        une = f"select id from {TABLE} limit 1"  # noqa: S608
        op.execute(f"update {TABLE} set salle = 'Salle 2' where id = ({une})")  # noqa: S608
        creer_les_regles()
        # L'ordre des colonnes ne compte pas.
        ne_plus_rendre_unique(TABLE, "debut", "salle")
        rendre_unique(TABLE, "debut", "salle")

    jouer(scene.adresses, corriger)


def test_une_colonne_renommee_garde_ses_regles(scene: Scene) -> None:
    def lire(voulus: list[str]) -> Callable[[], None]:
        """Prépare la lecture des règles de la table.

        Args:
            voulus: Les noms attendus.

        Returns:
            Ce qui les compare.
        """

        def comparer() -> None:
            """Compare les noms."""
            regles = sa.inspect(op.get_bind()).get_indexes(TABLE)
            assert sorted(str(r["name"]) for r in regles if r["unique"]) == sorted(voulus)

        return comparer

    def ecrire_une_regle() -> None:
        """Ajoute une règle écrite à la main, avec un nom à elle."""
        op.execute(f"create unique index a_la_main on {TABLE} (tenant_id, salle, film)")

    appels = index_unique(TABLE, "mobile", "jour")
    jouer(
        scene.adresses,
        creer_la_table,
        creer_les_regles,
        ecrire_une_regle,
        lambda: renommer_une_colonne(TABLE, "salle", "lieu"),
        lire([appels, "a_la_main", index_unique(TABLE, "lieu", "debut")]),
        lambda: renommer_une_colonne(TABLE, "lieu", "salle"),
        lire([appels, "a_la_main", index_unique(TABLE, "salle", "debut")]),
    )


def test_le_nom_d_une_regle() -> None:
    assert index_unique("livres", "code") == "livres__code_unique"
    assert index_unique("seances", "salle", "debut") == "seances__debut__salle_unique"
    assert index_unique("seances", "debut", "salle") == index_unique("seances", "salle", "debut")
    longue = index_unique("reservations_de_salles", "salle_de_projection", "debut_de_la_seance")
    assert len(longue) <= 63
    assert longue.endswith("_unique")
