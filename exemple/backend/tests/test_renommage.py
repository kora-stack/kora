"""Renommer une colonne : ce que la base sait d'elle suit, dans un vrai PostgreSQL."""

from collections.abc import Callable
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from app.base.audit import colonnes_a_revoir, tables_suivies, tenir_le_journal
from app.base.numeros import numeroter
from app.base.renommage import renommer_une_colonne
from app.base.tables import (
    ajouter_une_corbeille,
    chercher_dans,
    creer_table_du_client,
    relier,
    rendre_unique,
    reserver,
    suivre_les_changements,
)
from app.circuits.tables import suivre_un_circuit, verrouiller_avec
from tests.donnees import Adresses, creer_client, en_transaction, jouer, ouverte

SALLES, SEANCES, BILLETS = "essai_salles", "essai_seances", "essai_billets"


def creer_les_tables() -> None:
    """Crée des salles de cinéma, leurs séances avec un champ de chaque sorte, et leurs billets."""
    creer_table_du_client(SALLES, sa.Column("nom", sa.Text, nullable=False))
    creer_table_du_client(
        SEANCES,
        sa.Column("film", sa.Text, nullable=False),
        sa.Column("genre", sa.Text, nullable=False),
        sa.Column("recette", sa.Numeric(14, 2)),
        sa.Column("salle", sa.Uuid),
        sa.Column("projectionniste", sa.Text),
        sa.Column("affiche", sa.LargeBinary),
        sa.Column("visa", sa.Text),
        sa.Column("billetterie", sa.Text),
        sa.Column("duree", sa.BigInteger),
        sa.Column("debut", sa.DateTime),
        sa.Column("fin", sa.DateTime),
        sa.CheckConstraint(sa.column("genre").in_(["comedie", "drame"]), name="genre_connu"),
        sa.CheckConstraint('"duree" between 5 and 240', name="duree_bornes"),
        sa.CheckConstraint('"fin" > "debut"', name="fin_apres"),
    )
    relier(SEANCES, "salle", SALLES)
    chercher_dans(SEANCES, "film", "projectionniste")
    suivre_les_changements(SEANCES)
    reserver(SEANCES, "recette", droit="seances.recette")
    ajouter_une_corbeille(SEANCES)
    rendre_unique(SEANCES, "visa")
    numeroter(SEANCES, "billetterie", "AAAA-0000")
    tenir_le_journal(SEANCES, nom="film", personnels=("projectionniste",))
    suivre_un_circuit(SEANCES, libres=("recette", "genre"))
    creer_table_du_client(
        BILLETS,
        sa.Column("seance_id", sa.Uuid, nullable=False),
        sa.Column("siege", sa.Text, nullable=False),
    )
    relier(BILLETS, "seance_id", SEANCES)
    tenir_le_journal(BILLETS, nom="siege", element="seance_id")
    verrouiller_avec(BILLETS, SEANCES, colonne="seance_id")


@pytest.fixture
def seances(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec des séances de cinéma.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_les_tables)
    return base_a_jour


def renommer(ancien: str, nouveau: str, table: str = SEANCES) -> Callable[[], None]:
    """Prépare le renommage d'une colonne.

    Args:
        ancien: Son nom.
        nouveau: Celui qu'elle reçoit.
        table: Sa table, celle des séances si rien n'est dit.

    Returns:
        Ce qu'une migration ferait.
    """
    return lambda: renommer_une_colonne(table, ancien, nouveau)


def decrire(adresses: Adresses, table: str = SEANCES) -> dict[str, list[Any]]:
    """Lit tout ce que la base sait d'une table, pour comparer avant et après.

    Args:
        adresses: Adresses de la base.
        table: La table, celle des séances si rien n'est dit.

    Returns:
        Ses colonnes, ses contraintes, ses index et ses déclencheurs.
    """
    demandes = {
        "colonnes": "select attname::text, atttypid::regtype::text from pg_attribute"
        " where attrelid = to_regclass(:table) and attnum > 0 and not attisdropped",
        "contraintes": "select conname::text, pg_get_constraintdef(oid) from pg_constraint"
        " where conrelid = to_regclass(:table) and contype = 'c'",
        # Sans son nom, que PostgreSQL a choisi et que rien ne lit.
        "index": "select split_part(pg_get_indexdef(indexrelid), ' USING ', 2) from pg_index"
        " where indrelid = to_regclass(:table)",
        "declencheurs": "select pg_get_triggerdef(oid) from pg_trigger"
        " where tgrelid = to_regclass(:table) and not tgisinternal",
    }

    def lire(connexion: Connection) -> dict[str, list[Any]]:
        """Pose les questions.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les réponses, triées.
        """
        return {
            nom: sorted(
                tuple(ligne) for ligne in connexion.execute(sa.text(demande), {"table": table})
            )
            for nom, demande in demandes.items()
        }

    return en_transaction(adresses, lire)


@pytest.mark.parametrize(
    ("ancien", "nouveau"),
    [
        ("film", "oeuvre"),
        ("genre", "categorie"),
        ("recette", "encaisse"),
        ("salle", "lieu"),
        ("projectionniste", "operateur"),
        ("affiche", "image"),
        ("visa", "numero_de_visa"),
        ("billetterie", "numero"),
        ("duree", "longueur"),
        ("debut", "commence"),
        ("fin", "finit"),
        # Un mot de SQL, et un nom qui en contient un autre.
        ("genre", "order"),
        ("film", "film_projete"),
    ],
)
def test_tout_ce_que_la_base_sait_suit(seances: Adresses, ancien: str, nouveau: str) -> None:
    avant = decrire(seances)

    jouer(seances, renommer(ancien, nouveau))

    apres = decrire(seances)
    assert nouveau in dict(apres["colonnes"])
    assert ancien not in dict(apres["colonnes"])
    # Le droit garde son nom : les rôles des clients le désignent.
    textes = [
        str(ligne).replace("seances.recette", "")
        for nom in ("contraintes", "index", "declencheurs")
        for ligne in apres[nom]
    ]
    if nouveau != "film_projete":
        assert not [texte for texte in textes if ancien in texte.replace(nouveau, "")]
    assert en_transaction(seances, colonnes_a_revoir) == []
    # Revenir en arrière remet exactement la base d'avant.
    jouer(seances, renommer(nouveau, ancien))
    assert decrire(seances) == avant


@pytest.mark.parametrize(
    ("ancien", "nouveau"), [("siege", "place"), ("seance_id", "projection_id")]
)
def test_une_table_de_detail_suit_aussi(seances: Adresses, ancien: str, nouveau: str) -> None:
    avant = decrire(seances, BILLETS)

    jouer(seances, renommer(ancien, nouveau, BILLETS))

    apres = decrire(seances, BILLETS)
    assert not [ligne for ligne in apres["declencheurs"] if ancien in str(ligne)]
    assert any("kora_circuit_du_detail" in str(ligne) for ligne in apres["declencheurs"])
    jouer(seances, renommer(nouveau, ancien, BILLETS))
    assert decrire(seances, BILLETS) == avant


@pytest.mark.anyio
async def test_les_regles_tiennent_sous_le_nouveau_nom(seances: Adresses) -> None:
    client = creer_client(seances, "majestic")
    jouer(
        seances,
        renommer("genre", "categorie"),
        renommer("projectionniste", "operateur"),
        renommer("film", "oeuvre"),
    )
    ajouter = sa.text(
        f"insert into {SEANCES} (tenant_id, id, oeuvre, categorie, operateur)"  # noqa: S608
        " values (:client, gen_random_uuid(), 'Bal Poussière', :categorie, 'Awa')"
    )
    async with ouverte(seances.application) as base:
        with pytest.raises(DBAPIError, match="categorie_connu"):
            async with base.session(client) as session:
                await session.execute(ajouter, {"client": client, "categorie": "western"})
        async with base.session(client) as session:
            await session.execute(ajouter, {"client": client, "categorie": "comedie"})
        async with base.session(client) as session:
            trace = (
                await session.execute(
                    sa.text("select nom, apres::text from audit where source = :table"),
                    {"table": SEANCES},
                )
            ).one()
            suivie = (await tables_suivies(session))[SEANCES]
            cherche = await session.scalar(sa.text(f"select kora_recherche from {SEANCES}"))  # noqa: S608
    assert trace.nom == "Bal Poussière"
    assert '"categorie"' in trace.apres
    # Personnel avant, personnel après : sa valeur n'entre pas dans le journal.
    assert "Awa" not in trace.apres
    assert [*suivie.personnels] == ["operateur"]
    assert cherche == "bal poussiere\nawa"


def test_une_table_sans_rien_de_plus_se_renomme(seances: Adresses) -> None:
    jouer(seances, lambda: renommer_une_colonne(SALLES, "nom", "titre"))

    def lire(connexion: Connection) -> set[str]:
        """Lit les colonnes des salles.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Leurs noms.
        """
        return {colonne["name"] for colonne in sa.inspect(connexion).get_columns(SALLES)}

    assert "titre" in en_transaction(seances, lire)


@pytest.mark.parametrize(
    ("ancien", "nouveau", "dit"),
    [("absente", "titre", "pas de colonne « absente »"), ("film", "genre", "déjà une colonne")],
)
def test_un_renommage_impossible_se_dit(
    seances: Adresses, ancien: str, nouveau: str, dit: str
) -> None:
    avant = decrire(seances)
    with pytest.raises(ValueError, match=dit):
        jouer(seances, renommer(ancien, nouveau))
    assert decrire(seances) == avant


def test_un_nom_du_socle_ne_se_renomme_pas(seances: Adresses) -> None:
    for nom in ("id", "tenant_id", "ajoute_par", "kora_recherche"):
        with pytest.raises(ValueError, match="tenue par Kora"):
            jouer(seances, renommer(nom, "autre"))
    with pytest.raises(ValueError, match="tenue par Kora"):
        jouer(seances, renommer("film", "supprime_le"))
    # La table reste celle d'avant, et « op » n'a rien changé en route.
    jouer(seances, lambda: op.execute(f"select film from {SEANCES}"))  # noqa: S608
