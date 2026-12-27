"""Recherche sans accents ni majuscules, dans une colonne que tient un vrai PostgreSQL."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped

from app.base.audit import tenir_le_journal
from app.base.connexion import Base, agir_pour
from app.base.modeles import Cherchable, Jetable, Modele
from app.base.recherche import contient, sans_accent
from app.base.tables import (
    REGLAGE,
    ajouter_une_corbeille,
    chercher_dans,
    creer_table_du_client,
    ne_plus_chercher_dans,
    reserver,
    suivre_les_changements,
)
from tests.donnees import Adresses, creer_client, creer_compte, en_transaction, jouer, ouverte

TABLE = "essai_recherches"
BILA = "\u0181\u0269la d\u02bcAya"
"""« Bila d'Aya », avec la première lettre, la voyelle et l'apostrophe de langues d'ici."""


class Patient(Cherchable, Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        nom: Son nom.
        ville: Sa ville, facultative.
        note: Un champ où l'on ne cherche pas.
    """

    __tablename__ = TABLE

    nom: Mapped[str]
    ville: Mapped[str | None]
    note: Mapped[str | None]


def creer_la_table() -> None:
    """Crée la table de « Patient », comme le fait la migration d'un module."""
    creer_table_du_client(
        TABLE,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("ville", sa.Text),
        sa.Column("note", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    chercher_dans(TABLE, "nom", "ville")
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)
    tenir_le_journal(TABLE, nom="nom")


@pytest.fixture
def patients(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec une table où l'on cherche.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_la_table)
    return base_a_jour


async def trouver(base: Base, client: UUID, recherche: str) -> list[str]:
    """Cherche des patients.

    Args:
        base: La base ouverte.
        client: Leur client.
        recherche: Ce qui est tapé.

    Returns:
        Leurs noms, triés.
    """
    async with base.session(client) as session:
        voulus = sa.select(Patient.nom).where(contient(recherche, Patient.kora_recherche))
        return sorted(await session.scalars(voulus))


def lire(adresses: Adresses, client: UUID, demande: str) -> list[Any]:
    """Lit la base d'un client.

    Args:
        adresses: Les adresses de la base.
        client: Le client.
        demande: Une requête SQL.

    Returns:
        Ses lignes.
    """

    def faire(connexion: Connection) -> list[Any]:
        """Choisit le client, puis lit.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les lignes, chacune en « tuple ».
        """
        connexion.execute(sa.select(sa.func.set_config(REGLAGE, str(client), True)))
        return [tuple(ligne) for ligne in connexion.execute(sa.text(demande))]

    return en_transaction(adresses, faire)


@pytest.mark.anyio
async def test_un_accent_ou_une_majuscule_ne_cache_rien(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")
    async with ouverte(patients.application) as base:
        async with base.session(acme) as session:
            session.add_all(
                [
                    Patient(nom="Thérèse Koné", ville="Bouaké", note="diabète"),
                    Patient(nom="CŒUR Aya", ville=None),
                    Patient(nom="N’Guessan 100 %_a", ville="Straße"),
                    Patient(nom=BILA, ville="Saint\u2013\u0194\u028bvu"),
                ]
            )
        for recherche, attendus in {
            "therese": ["Thérèse Koné"],
            "THÉRÈSE": ["Thérèse Koné"],
            # « é » écrit en deux caractères, comme dans un nom de fichier de macOS.
            "the\u0301re": ["Thérèse Koné"],
            # Chaque mot compte, dans n'importe quel ordre et n'importe quel champ.
            "bouake kone": ["Thérèse Koné"],
            "bouake aya": [],
            "coeur": ["CŒUR Aya"],
            "cœur": ["CŒUR Aya"],
            "strasse": ["N’Guessan 100 %_a"],
            "n'guessan": ["N’Guessan 100 %_a"],
            # Aucun de ces signes ne veut dire « n'importe quoi ».
            "%_A": ["N’Guessan 100 %_a"],
            "1_0": [],
            "\\": [],
            "diabete": [],
            # Les lettres d'ici tapées sur un clavier français, et un tiret de traitement de texte.
            "bila d'aya": [BILA],
            "saint-guvu": [BILA],
        }.items():
            assert await trouver(base, acme, recherche) == attendus, recherche
        assert len(await trouver(base, acme, "  ")) == 4


def test_un_mot_n_est_prepare_qu_une_fois(patients: Adresses) -> None:
    """Refait pour chaque ligne, il rendrait la recherche dix fois plus lente.

    PostgreSQL le fait à la sixième recherche d'une même connexion : il garde alors un plan qui ne
    connaît pas les mots. « force_generic_plan » demande ce plan tout de suite.
    """
    voulus = sa.select(Patient.id).where(contient("awa man", Patient.kora_recherche))
    demande = voulus.compile(dialect=postgresql.asyncpg.dialect())
    valeurs = ", ".join(f"'{demande.params[nom]}'" for nom in demande.positiontup or ())

    def expliquer(connexion: Connection) -> list[str]:
        """Demande à PostgreSQL comment il compte chercher.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les lignes de son plan.
        """
        connexion.execute(sa.text("set local plan_cache_mode = force_generic_plan"))
        connexion.exec_driver_sql(f"prepare essai as {demande}")
        plan = list(connexion.exec_driver_sql(f"explain (costs off) execute essai({valeurs})"))
        connexion.exec_driver_sql("deallocate essai")
        return [ligne[0] for ligne in plan]

    filtres = [ligne for ligne in en_transaction(patients, expliquer) if "strpos" in ligne]
    assert filtres
    assert not [ligne for ligne in filtres if "kora_sans_accent" in ligne]


@pytest.mark.anyio
async def test_la_base_tient_le_texte_a_jour_sans_le_dire_au_journal(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")
    async with ouverte(patients.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            patient = Patient(nom="Éric", ville="Man")
            session.add(patient)
            await session.flush()
            patient.nom = "Zoé"
        assert await trouver(base, acme, "zoe man") == ["Zoé"]
        assert await trouver(base, acme, "eric") == []
    ecrites = f"select avant, apres from audit where source = '{TABLE}' order by le"  # noqa: S608
    assert lire(patients, acme, ecrites) == [
        (None, {"nom": "Éric", "ville": "Man"}),
        ({"nom": "Éric"}, {"nom": "Zoé"}),
    ]


@pytest.mark.anyio
async def test_un_champ_de_plus_et_un_champ_de_moins(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")
    async with ouverte(patients.application) as base:
        async with base.session(acme) as session:
            session.add(Patient(nom="Awa", ville="Man", note="Diabète"))
        # Les lignes déjà là en profitent, et rien de ce qui se cherchait n'est oublié.
        jouer(patients, lambda: chercher_dans(TABLE, "note"))
        assert await trouver(base, acme, "diabete man awa") == ["Awa"]
        jouer(patients, lambda: ne_plus_chercher_dans(TABLE, "note", "ville"))
        assert lire(patients, acme, f"select kora_recherche from {TABLE}") == [("awa",)]  # noqa: S608


@pytest.mark.anyio
async def test_le_nom_reste_en_tete_quand_un_champ_s_ajoute(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")

    def reprendre() -> None:
        """Cherche d'abord dans le dernier champ de la table, puis dans les autres."""
        ne_plus_chercher_dans(TABLE, "nom", "ville")
        # PostgreSQL écrit aussi ce mot dans le calcul de la colonne : « ''::text ».
        op.alter_column(TABLE, "note", new_column_name="text")
        chercher_dans(TABLE, "text", "nom")
        chercher_dans(TABLE, "ville")

    async with ouverte(patients.application) as base, base.session(acme) as session:
        session.add(Patient(nom="N", ville="V", note="T"))
    jouer(patients, reprendre)
    # La recherche rapide lit le nom d'un élément sur la première ligne.
    assert lire(patients, acme, f"select kora_recherche from {TABLE}") == [("t\nn\nv",)]  # noqa: S608


def test_retirer_une_colonne_ou_l_on_cherchait(patients: Adresses) -> None:
    def retirer() -> None:
        """Retire un champ, comme le « downgrade » de la migration qui l'a ajouté."""
        ne_plus_chercher_dans(TABLE, "ville")
        op.drop_column(TABLE, "ville")

    jouer(patients, retirer)
    # Le dernier champ parti, la colonne n'a plus rien à garder.
    jouer(patients, lambda: ne_plus_chercher_dans(TABLE, "nom"))
    colonnes = f"select column_name from information_schema.columns where table_name = '{TABLE}'"  # noqa: S608
    assert ("kora_recherche",) not in lire(patients, creer_client(patients, "acme"), colonnes)


@pytest.mark.parametrize(
    "ordres",
    [
        (
            lambda: reserver(TABLE, "note", droit="patients.note"),
            lambda: chercher_dans(TABLE, "note"),
        ),
        (lambda: reserver(TABLE, "ville", droit="patients.ville"),),
    ],
    ids=["réservé puis cherché", "cherché puis réservé"],
)
def test_un_champ_reserve_ne_se_cherche_pas(
    patients: Adresses, ordres: tuple[Callable[[], None], ...]
) -> None:
    # Le trouver par sa valeur la dirait à qui ne peut pas la voir.
    with pytest.raises(ValueError, match="réservé"):
        jouer(patients, *ordres)


@pytest.mark.anyio
async def test_chercher_sans_colonne(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")
    async with ouverte(patients.application) as base, base.session(acme) as session:
        session.add(Patient(nom="Éric", note="Été"))
        await session.flush()
        texte = sans_accent(Patient.nom, Patient.ville, Patient.note)
        for recherche, combien in {"ete eric": 1, "hiver": 0, "": 1}.items():
            voulus = sa.select(Patient).where(contient(recherche, texte))
            assert len(list(await session.scalars(voulus))) == combien
