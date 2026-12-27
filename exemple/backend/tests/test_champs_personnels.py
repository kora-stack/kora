"""Champs personnels : le journal dit qu'ils ont changé, jamais leur valeur.

Le journal ne s'efface pas. Un nom ou un téléphone écrit dedans y resterait, même après que la
personne a demandé qu'on l'oublie.
"""

import importlib
from collections.abc import Iterator
from types import ModuleType
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from app.audit.lecture import Filtre
from app.audit.lecture import lire as lire_le_journal
from app.base.audit import (
    TableSuivie,
    cacher_au_journal,
    colonnes_a_revoir,
    ne_plus_cacher_au_journal,
    noter,
    sans_journal,
    tables_suivies,
    tenir_le_journal,
)
from app.base.connexion import Base, agir_pour
from app.base.corbeille import jeter
from app.base.migrer import DOSSIER
from app.base.modeles import Jetable, Modele
from app.base.portees import dire_les_limites
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    suivre_les_changements,
)
from app.circuits.tables import suivre_un_circuit
from app.droits.modeles import ADMINISTRATEUR
from app.fichiers.champ import DECLARES
from app.fichiers.tables import Joint, creer_les_fichiers
from tests.donnees import en_transaction, executer, jouer
from tests.scene import Scene, connecter

CHEF = "chef@exemple.ci"
PATIENTS = "essai_patients"
VISITES = "essai_visites"

FATOU = "Fatou Diop"
NUMERO = "07 08 09 10 11"
ORDONNANCE = "ordonnance de Fatou.pdf"
SECRETS = ("Fatou", NUMERO)
"""Ce qu'aucune ligne du journal ne doit contenir."""

type Ligne = dict[str, Any]


class Patient(Jetable, Modele):
    """Un patient d'essai, dont le nom et le téléphone sont personnels.

    Attributes:
        nom: Son nom. C'est aussi celui de sa fiche.
        telephone: Son numéro.
        service: Le service qui le suit. Ce n'est pas personnel.
    """

    __tablename__ = PATIENTS

    nom: Mapped[str]
    telephone: Mapped[str | None]
    service: Mapped[str | None]


class FichierDePatient(Joint, Modele):
    """Un fichier joint à un patient d'essai."""

    __tablename__ = f"fichiers_de_{PATIENTS}"


def creer_les_patients() -> None:
    """Crée la table des patients, comme le fait la migration d'un module."""
    creer_table_du_client(
        PATIENTS,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("telephone", sa.Text),
        sa.Column("service", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(PATIENTS)
    ajouter_une_corbeille(PATIENTS)
    tenir_le_journal(PATIENTS, nom="nom", personnels=("nom", "telephone"), fichiers=("ordonnance",))
    creer_les_fichiers(PATIENTS)


def creer_les_visites() -> None:
    """Crée une table dont chaque ligne désigne un patient."""
    creer_table_du_client(
        VISITES,
        sa.Column("motif", sa.Text, nullable=False),
        sa.Column("patient_id", sa.Uuid),
        sa.ForeignKeyConstraint(
            ["tenant_id", "patient_id"], [f"{PATIENTS}.tenant_id", f"{PATIENTS}.id"]
        ),
    )
    tenir_le_journal(VISITES, nom="motif")


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Connecte une administratrice chez « acme », avec la table des patients.

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_les_patients)
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Mariam")
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite, CHEF)
        yield visite


def lire(visite: TestClient, **filtre: str) -> list[Ligne]:
    """Lit le journal comme la page le fait.

    Args:
        visite: Navigateur d'une administratrice.
        **filtre: Ce qu'elle veut voir.

    Returns:
        Les lignes, de la plus ancienne à la plus récente.
    """
    reponse = visite.get("/api/journal", params=filtre)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()["elements"][::-1]


def tout_le_journal(scene: Scene) -> str:
    """Donne tout ce que la base garde dans le journal.

    Args:
        scene: L'application.

    Returns:
        Les lignes de tous les clients, en texte.
    """

    def faire(connexion: Connection) -> str:
        """Lit le journal sans la règle des clients.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Son texte.
        """
        connexion.execute(sa.text("alter table audit no force row level security"))
        lignes = connexion.scalars(sa.text("select a::text from audit a")).all()
        connexion.execute(sa.text("alter table audit force row level security"))
        return "\n".join(lignes)

    return en_transaction(scene.adresses, faire)


def inscrire_fatou(scene: Scene) -> UUID:
    """Ajoute Fatou aux patients.

    Args:
        scene: L'application.

    Returns:
        L'identifiant de sa fiche.
    """

    async def ajouter(base: Base) -> UUID:
        """Ajoute la fiche.

        Args:
            base: La base ouverte.

        Returns:
            Son identifiant.
        """
        async with base.session(scene.acme) as session:
            fatou = Patient(nom=FATOU, telephone=NUMERO, service="Pédiatrie")
            session.add(fatou)
            await session.flush()
            return fatou.id

    return scene.faire(ajouter)


def changer(scene: Scene, ordre: str, **valeurs: object) -> None:
    """Joue un ordre SQL chez « acme », comme l'application.

    Args:
        scene: L'application.
        ordre: L'ordre.
        **valeurs: Ses paramètres.
    """

    async def faire(base: Base) -> None:
        """Joue l'ordre.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(sa.text(ordre), valeurs)

    scene.faire(faire)


def joindre(scene: Scene, fiche: UUID, champ: str, nom: str) -> None:
    """Joint un fichier à une fiche, sans passer par le rangement.

    Args:
        scene: L'application.
        fiche: La fiche.
        champ: Son champ.
        nom: Nom du fichier.
    """
    fichier = uuid7()
    changer(
        scene,
        "insert into fichiers_joints (id, champ, nom, genre, taille, empreinte, envoye_par,"
        " envoye_le) select :id, :champ, :nom, 'application/pdf', 1, 'e', c.id, now()"
        " from comptes c limit 1",
        id=fichier,
        champ=f"{PATIENTS}.{champ}",
        nom=nom,
    )
    changer(
        scene,
        f"insert into fichiers_de_{PATIENTS} (id, element_id, champ, rang, fichier_id, nom)"  # noqa: S608
        " values (:id, :fiche, :champ, 0, :fichier, :nom)",
        id=uuid7(),
        fiche=fiche,
        champ=champ,
        fichier=fichier,
        nom=nom,
    )


def test_le_journal_dit_ce_qui_change_sans_le_montrer(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire_fatou(scene)
    changer(scene, f"update {PATIENTS} set telephone = '01', service = 'Urgences'")  # noqa: S608

    ajout, change = lire(chef, source=PATIENTS)

    assert ajout["apres"] == {"service": "Pédiatrie"}
    assert ajout["caches"] == ["nom", "telephone"]
    assert (change["avant"], change["apres"]) == ({"service": "Pédiatrie"}, {"service": "Urgences"})
    assert change["caches"] == ["telephone"]
    # La page montre pourtant de qui il s'agit : elle le lit dans la fiche.
    assert [ligne["nom"] for ligne in (ajout, change)] == [FATOU] * 2
    assert ajout["element"] == str(fatou)
    assert not [secret for secret in SECRETS if secret in tout_le_journal(scene)]


def test_le_nom_suit_la_fiche_jusqu_a_sa_disparition(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire_fatou(scene)

    async def mettre_a_la_corbeille(base: Base) -> None:
        """Supprime la fiche.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await jeter(session, Patient, fatou, 1)

    scene.faire(mettre_a_la_corbeille)
    # Dans la corbeille, la fiche existe encore.
    assert [ligne["nom"] for ligne in lire(chef, source=PATIENTS)] == [FATOU] * 2

    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        "select set_config('kora.corbeille', 'ouverte', true)",
        f"update {PATIENTS} set nom = 'Effacé'",  # noqa: S608
    )
    # Vidée, elle ne dit plus rien, même pour ce qui s'est passé avant.
    assert {ligne["nom"] for ligne in lire(chef, source=PATIENTS)} == {"Effacé"}


def test_une_fiche_disparue_n_a_plus_de_nom(scene: Scene, chef: TestClient) -> None:
    inscrire_fatou(scene)
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        "select set_config('kora.corbeille', 'ouverte', true)",
        f"delete from {PATIENTS}",  # noqa: S608
    )
    # Pas même son identifiant : il ne dirait rien à personne.
    assert {ligne["nom"] for ligne in lire(chef, source=PATIENTS)} == {None}


def test_un_autre_module_nomme_le_patient(scene: Scene, chef: TestClient) -> None:
    jouer(scene.adresses, creer_les_visites)
    fatou = inscrire_fatou(scene)
    changer(
        scene,
        f"insert into {VISITES} (id, motif, patient_id) values (:id, 'Vaccin', :fatou)",  # noqa: S608
        id=uuid7(),
        fatou=fatou,
    )

    (visite,) = lire(chef, source=VISITES)

    assert (visite["nom"], visite["noms"]) == ("Vaccin", {str(fatou): FATOU})
    assert not [secret for secret in SECRETS if secret in tout_le_journal(scene)]


def test_le_nom_d_un_fichier_personnel_n_est_pas_garde(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire_fatou(scene)
    joindre(scene, fatou, "ordonnance", ORDONNANCE)
    joindre(scene, fatou, "plan", "plan du service.pdf")

    gardes = tout_le_journal(scene)
    # Le même module reçoit les deux : seul le champ coché est caché.
    assert not [secret for secret in SECRETS if secret in gardes]
    assert gardes.count("plan du service.pdf") > 0
    for source in ("fichiers_joints", f"fichiers_de_{PATIENTS}"):
        ordonnance, plan = lire(chef, source=source)
        assert (ordonnance["nom"], plan["nom"]) == (ORDONNANCE, "plan du service.pdf")
        assert ("nom" in ordonnance["caches"], "nom" in plan["caches"]) == (True, False)


@pytest.mark.usefixtures("chef")
def test_le_fichier_d_un_module_retire_garde_son_secret(scene: Scene) -> None:
    fatou = inscrire_fatou(scene)
    joindre(scene, fatou, "ordonnance", ORDONNANCE)

    def retirer() -> None:
        """Retire le module. Ses fichiers s'effacent plus tard, au ménage."""
        op.drop_table(f"fichiers_de_{PATIENTS}")
        op.drop_table(PATIENTS)

    jouer(scene.adresses, retirer)
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        "delete from fichiers_joints",
    )

    # Plus rien ne dit si ce champ était coché : dans le doute, son nom reste caché.
    assert "Fatou" not in tout_le_journal(scene)


def test_un_fait_note_ne_dit_pas_le_nom(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire_fatou(scene)
    joindre(scene, fatou, "ordonnance", ORDONNANCE)

    async def ouvrir(base: Base) -> None:
        """Note qu'on a lu la fiche et son ordonnance.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await noter(session, "Dossier ouvert", await _seul(session, Patient))
            await noter(session, "Ordonnance lue", await _seul(session, FichierDePatient))

    scene.faire(ouvrir)

    faits = {ligne["fait"]: ligne["nom"] for ligne in lire(chef, geste="fait")}
    assert faits.items() >= {("Dossier ouvert", FATOU), ("Ordonnance lue", ORDONNANCE)}
    assert not [secret for secret in SECRETS if secret in tout_le_journal(scene)]


async def _seul[Table: Modele](session: AsyncSession, modele: type[Table]) -> Table:
    """Lit la seule ligne d'une table.

    Args:
        session: Session de la base.
        modele: La table.

    Returns:
        La ligne.
    """
    return (await session.scalars(sa.select(modele))).one()


def test_un_champ_coche_plus_tard(scene: Scene, chef: TestClient) -> None:
    jouer(scene.adresses, lambda: ne_plus_cacher_au_journal(PATIENTS, "nom", "telephone"))
    inscrire_fatou(scene)
    (avant,) = lire(chef, source=PATIENTS)
    assert avant["apres"]["nom"] == FATOU

    def ajouter_une_adresse() -> None:
        """Ajoute une colonne personnelle, et coche celles d'avant."""
        op.add_column(PATIENTS, sa.Column("adresse", sa.Text))
        cacher_au_journal(PATIENTS, "adresse", "nom")

    jouer(scene.adresses, ajouter_une_adresse)
    changer(scene, f"update {PATIENTS} set adresse = 'Cocody', nom = 'Fatou D.'")  # noqa: S608
    _, change = lire(chef, source=PATIENTS)
    # « telephone » n'a pas été coché de nouveau : seul ce qui est nommé est caché.
    assert (change["nom"], change["caches"]) == ("Fatou D.", ["adresse", "nom"])

    jouer(scene.adresses, lambda: ne_plus_cacher_au_journal(PATIENTS, "adresse"))
    changer(scene, f"update {PATIENTS} set adresse = 'Yopougon'")  # noqa: S608
    *_, change = lire(chef, source=PATIENTS)
    assert (change["apres"], change["caches"]) == ({"adresse": "Yopougon"}, [])


def test_decocher_ne_montre_pas_un_secret(scene: Scene, chef: TestClient) -> None:
    def refaire() -> None:
        """Recrée le journal, où le téléphone est aussi un secret."""
        op.execute(f"drop trigger kora_journaliser on {PATIENTS}")
        tenir_le_journal(PATIENTS, nom="nom", caches=("telephone",), personnels=("telephone",))
        ne_plus_cacher_au_journal(PATIENTS, "telephone")

    jouer(scene.adresses, refaire)
    inscrire_fatou(scene)
    (ajout,) = lire(chef, source=PATIENTS)
    assert ajout["caches"] == ["telephone"]


def test_une_demande_de_validation_ne_garde_pas_le_nom(scene: Scene, chef: TestClient) -> None:
    jouer(scene.adresses, lambda: suivre_un_circuit(PATIENTS))
    fatou = inscrire_fatou(scene)
    circuit, demande = uuid7(), uuid7()
    changer(
        scene,
        "insert into circuits_de_validation (id, module, numero, regles)"
        " values (:id, :module, 1, '[]')",
        id=circuit,
        module=PATIENTS,
    )
    changer(
        scene,
        "insert into demandes_de_validation (id, module, element_id, nom, circuit_id, etapes,"
        " valeur) values (:id, :module, :fatou, :nom, :circuit, '[{}]', '1')",
        id=demande,
        module=PATIENTS,
        fatou=fatou,
        nom=FATOU,
        circuit=circuit,
    )
    changer(
        scene,
        "insert into decisions_de_validation (id, demande_id, etape, geste)"
        " values (:id, :demande, 1, 'valide')",
        id=uuid7(),
        demande=demande,
    )

    assert not [secret for secret in SECRETS if secret in tout_le_journal(scene)]
    for source in ("demandes_de_validation", "decisions_de_validation"):
        lignes = lire(chef, source=source)
        assert {ligne["nom"] for ligne in lignes} == {FATOU}
        # Au terminal, « nom : 0198… » ne dirait rien à personne.
        assert not [ligne for ligne in lignes if str(demande) in ligne["apres"].values()]


def la_migration() -> ModuleType:
    """Trouve la migration qui cache les copies d'un nom.

    Par la fin de son nom : « kora upgrade » change son numéro dans un projet qui a déjà ses propres
    migrations.

    Returns:
        Le module de la migration.
    """
    (fichier,) = (DOSSIER / "versions").glob("*_champs_personnels.py")
    return importlib.import_module(f"app.migrations.versions.{fichier.stem}")


def test_un_projet_deja_cree_cache_aussi_les_copies(scene: Scene, chef: TestClient) -> None:
    migration = la_migration()
    fatou = inscrire_fatou(scene)
    # Comme avant la mise à jour : la table des fichiers ne demande rien à celle des patients.
    jouer(scene.adresses, migration.downgrade)
    joindre(scene, fatou, "ordonnance", "avant.pdf")
    jouer(scene.adresses, migration.upgrade)
    joindre(scene, fatou, "ordonnance", ORDONNANCE)

    gardes = tout_le_journal(scene)
    assert "avant.pdf" in gardes
    assert not [secret for secret in SECRETS if secret in gardes]
    assert [ligne["nom"] for ligne in lire(chef, source="fichiers_joints")] == [
        "avant.pdf",
        ORDONNANCE,
    ]


def test_une_table_au_nom_trompeur_garde_son_journal(scene: Scene, chef: TestClient) -> None:
    migration = la_migration()
    jouer(scene.adresses, migration.downgrade)

    def creer() -> None:
        """Crée deux modules d'avant les fichiers joints, dont le nom commence comme les leurs."""
        for table in ("fichiers_de_paie", "fichiers_de_presse"):
            creer_table_du_client(table, sa.Column("titre", sa.Text, nullable=False))
        tenir_le_journal("fichiers_de_paie", nom="titre")
        sans_journal("fichiers_de_presse", "relus chaque matin")

    jouer(scene.adresses, creer)
    jouer(scene.adresses, migration.upgrade)
    changer(scene, "insert into fichiers_de_paie (id, titre) values (:id, 'Mars')", id=uuid7())
    changer(scene, "delete from fichiers_de_paie")
    assert [ligne["nom"] for ligne in lire(chef, source="fichiers_de_paie")] == ["Mars", "Mars"]
    jouer(scene.adresses, migration.downgrade)


def test_le_nom_reste_lisible_malgre_une_portee(scene: Scene, chef: TestClient) -> None:
    droits = {geste: f"patients.{geste}" for geste in ("lire", "modifier", "supprimer")}
    jouer(scene.adresses, lambda: limiter(PATIENTS, **droits))
    fatou = inscrire_fatou(scene)

    async def nom_lu(base: Base) -> str | None:
        """Lit le journal pour une personne qui ne voit que ses propres patients.

        Args:
            base: La base ouverte.

        Returns:
            Le nom de la dernière ligne sur Fatou, qu'une autre personne a inscrite.
        """
        async with base.session(scene.acme) as session:
            compte = await session.scalar(sa.text("select id from comptes limit 1"))
            await agir_pour(session, compte)
            await dire_les_limites(session, dict.fromkeys(droits.values(), "siennes"))
            page = await lire_le_journal(session, Filtre(element=fatou), None, {})
            return page.elements[0].nom

    # Le journal nomme de même un élément dont le nom n'est pas personnel.
    assert scene.faire(nom_lu) == FATOU

    async def mettre_a_la_corbeille(base: Base) -> None:
        """Supprime la fiche, sans que ce soit la personne limitée.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await jeter(session, Patient, fatou, 1)

    scene.faire(mettre_a_la_corbeille)
    assert scene.faire(nom_lu) == FATOU


@pytest.mark.parametrize(
    ("personnels", "phrase"),
    [(("telefone",), "n'a pas de colonne « telefone »"), (("id",), "« id » ne peut pas")],
)
def test_une_colonne_impossible_est_refusee(
    scene: Scene, personnels: tuple[str, ...], phrase: str
) -> None:
    jouer(scene.adresses, creer_les_patients)
    with pytest.raises(ValueError, match=phrase):
        jouer(scene.adresses, lambda: cacher_au_journal(PATIENTS, *personnels))


def test_une_colonne_personnelle_renommee_se_voit(scene: Scene) -> None:
    jouer(scene.adresses, creer_les_patients)
    jouer(scene.adresses, lambda: op.alter_column(PATIENTS, "nom", new_column_name="identite"))
    assert f"{PATIENTS}.nom" in en_transaction(scene.adresses, colonnes_a_revoir)


def test_les_fichiers_caches_existent(scene: Scene) -> None:
    async def suivies(base: Base) -> dict[str, TableSuivie]:
        """Lit comment chaque table tient son journal.

        Args:
            base: La base ouverte.

        Returns:
            Les tables, par nom.
        """
        async with base.session(scene.acme) as session:
            return await tables_suivies(session)

    inconnus = [
        f"{table}.{champ}"
        for table, suivie in scene.faire(suivies).items()
        for champ in suivie.fichiers
        if f"{table}.{champ}" not in DECLARES
    ]
    assert inconnus == [], (
        f"Champs de fichiers cochés dans une migration, et inconnus de l'application : {inconnus}."
        " Mal écrit, un champ n'est pas caché : le nom de ses fichiers entre dans le journal."
        " Retiré depuis, ne le décochez qu'une fois ses fichiers effacés du disque."
    )
