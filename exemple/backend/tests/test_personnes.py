"""Page « Données personnelles » : trouver ce que l'application sait d'une personne."""

import errno
import io
import json
import os
import zipfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import Field
from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped

from app.base.audit import tenir_le_journal
from app.base.connexion import Base
from app.base.corbeille import jeter
from app.base.modeles import Jetable, Modele
from app.base.portees import Limites
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    limiter,
    reserver,
    suivre_les_changements,
)
from app.comptes.acces import droit
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.fichiers.rangement import RangementIndisponibleError
from app.fichiers.tables import creer_les_fichiers
from app.forme import Forme
from app.module import Module
from app.personnes import mots, recherche
from app.personnes.dossier import SANS_LE_COMPTE
from app.personnes.droits import CHERCHER
from app.personnes.routes import _place  # pyright: ignore[reportPrivateUsage]
from tests.donnees import creer_role, en_transaction, jouer
from tests.scene import Scene, connecter

CHEF = "chef@exemple.ci"
PATIENTS = "essai_personnes"
FACTURES = "essai_factures"
CHERCHE = "/api/donnees-personnelles/recherche"
DOSSIER = "/api/donnees-personnelles/dossier"


class PatientLu(Forme):
    """Un patient, tel que son module le rend. L'avis y est réservé, comme « kora gen » l'écrit."""

    avis: Annotated[str | None, Field(json_schema_extra={"x-droit": "essai.avis"})]


def lire_un_patient() -> PatientLu:
    """Tient lieu de la page des patients.

    Returns:
        Un patient sans rien.
    """
    return PatientLu(avis=None)


ROUTEUR = APIRouter()
ROUTEUR.add_api_route("/api/patients-d-essai", lire_un_patient, dependencies=[droit("essai.lire")])

MODULE = Module(
    "Patients",
    (
        Droit("essai.lire", "Voir les patients", portee=True),
        Droit("essai.modifier", "Modifier les patients", portee=True),
        Droit("essai.supprimer", "Supprimer les patients", portee=True),
        Droit("essai.avis", "Voir et changer « Avis »", champ=f"{PATIENTS}.avis"),
    ),
    ROUTEUR,
)

type Reponse = dict[str, Any]


class Patient(Jetable, Modele):
    """Un patient d'essai.

    Attributes:
        nom: Son nom, personnel.
        telephone: Son numéro, personnel.
        naissance: Sa date de naissance, personnelle.
        service: Le service qui le suit. Ce n'est pas personnel.
        avis: Ce qu'en pense le médecin. Personnel, et réservé à un droit.
    """

    __tablename__ = PATIENTS

    nom: Mapped[str]
    telephone: Mapped[str | None]
    naissance: Mapped[date | None]
    service: Mapped[str | None]
    avis: Mapped[str | None]


def creer_les_tables() -> None:
    """Crée des patients, et des factures qui recopient leur nom."""
    creer_table_du_client(
        PATIENTS,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("telephone", sa.Text),
        sa.Column("naissance", sa.Date),
        sa.Column("service", sa.Text),
        sa.Column("avis", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(PATIENTS)
    ajouter_une_corbeille(PATIENTS)
    limiter(PATIENTS, lire="essai.lire", modifier="essai.modifier", supprimer="essai.supprimer")
    tenir_le_journal(
        PATIENTS,
        nom="nom",
        personnels=("nom", "telephone", "naissance", "avis"),
        fichiers=("ordonnance",),
    )
    reserver(PATIENTS, "avis", droit="essai.avis")
    creer_les_fichiers(PATIENTS)
    creer_table_du_client(
        FACTURES,
        sa.Column("numero", sa.Text, nullable=False),
        sa.Column("payeur", sa.Text),
        sa.Column("montant", sa.Numeric(14, 2)),
    )
    tenir_le_journal(FACTURES, nom="numero", personnels=("payeur",))


@pytest.fixture
def chef(scene: Scene) -> Iterator[TestClient]:
    """Connecte une administratrice chez « acme ».

    Args:
        scene: L'application.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_les_tables)
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Mariam")
    with scene.ouvrir(modules=(MODULE,), developpement=True) as visite:
        connecter(visite, CHEF)
        yield visite


def inscrire(scene: Scene, nom: str, **champs: object) -> UUID:
    """Ajoute un patient.

    Args:
        scene: L'application.
        nom: Son nom.
        **champs: Ses autres champs.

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
            patient = Patient(nom=nom, **champs)
            session.add(patient)
            await session.flush()
            return patient.id

    return scene.faire(ajouter)


def facturer(scene: Scene, numero: str, payeur: str, *, client: UUID | None = None) -> None:
    """Ajoute une facture.

    Args:
        scene: L'application.
        numero: Son numéro.
        payeur: Qui la paie.
        client: Client à qui elle est. « acme » par défaut.
    """

    async def ajouter(base: Base) -> None:
        """L'ajoute.

        Args:
            base: La base ouverte.
        """
        async with base.session(client or scene.acme) as session:
            await session.execute(
                sa.text(
                    f"insert into {FACTURES} (id, numero, payeur, montant)"  # noqa: S608
                    " values (:id, :numero, :payeur, 5000)"
                ),
                {"id": uuid7(), "numero": numero, "payeur": payeur},
            )

    scene.faire(ajouter)


def joindre(scene: Scene, fiche: UUID, champ: str, nom: str, contenu: bytes | None) -> None:
    """Joint un fichier à une fiche.

    Args:
        scene: L'application, ouverte.
        fiche: La fiche.
        champ: Son champ.
        nom: Nom du fichier.
        contenu: Ce qu'il contient. None : le serveur ne l'a plus.
    """
    fichier = uuid7()

    async def ajouter(base: Base) -> None:
        """Écrit ses deux lignes.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            for ordre in (
                "insert into fichiers_joints (id, champ, nom, genre, taille, empreinte, envoye_par,"
                " envoye_le) select :fichier, :de, :nom, 'application/pdf', 1, 'e', c.id, now()"
                " from comptes c limit 1",
                f"insert into fichiers_de_{PATIENTS} (id, element_id, champ, rang, fichier_id, nom)"  # noqa: S608
                " values (:id, :fiche, :champ, 0, :fichier, :nom)",
            ):
                valeurs = {
                    "id": uuid7(),
                    "fiche": fiche,
                    "champ": champ,
                    "fichier": fichier,
                    "nom": nom,
                    "de": f"{PATIENTS}.{champ}",
                }
                await session.execute(
                    sa.text(ordre), {c: v for c, v in valeurs.items() if f":{c}" in ordre}
                )

    scene.faire(ajouter)
    if contenu is not None:
        rangement = scene.api.state.rangement
        chemin = rangement.chemin(scene.acme, fichier)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)


def chercher(visite: TestClient, mots: str) -> Reponse:
    """Cherche une personne comme la page le fait.

    Args:
        visite: Navigateur de qui cherche.
        mots: Ce qui est tapé.

    Returns:
        La réponse, sans ce que les modules du projet y ajoutent.
    """
    reponse = visite.post(CHERCHE, json={"recherche": mots})
    assert reponse.status_code == 200, reponse.text
    lue: Reponse = reponse.json()
    for cle in ("suites", "absents", "reserves"):
        lue[cle] = [titre for titre in lue[cle] if titre.startswith("Essai ")]
    return lue


def noms(reponse: Reponse) -> list[str]:
    """Garde le nom des fiches trouvées.

    Args:
        reponse: Ce que la recherche a donné.

    Returns:
        Les noms, dans l'ordre.
    """
    return [fiche["nom"] for fiche in reponse["fiches"]]


def telecharger(visite: TestClient, fiches: list[Reponse]) -> zipfile.ZipFile:
    """Télécharge le dossier de fiches.

    Args:
        visite: Navigateur de qui le demande.
        fiches: Les fiches, telles que la recherche les donne.

    Returns:
        Le dossier, ouvert.
    """
    choix = [{"source": fiche["source"], "id": fiche["id"]} for fiche in fiches]
    reponse = visite.post(DOSSIER, json={"fiches": choix})
    assert reponse.status_code == 200, reponse.text
    assert reponse.headers["content-type"] == "application/zip"
    assert reponse.headers["cache-control"] == "private, no-store"
    assert "donnees-personnelles.zip" in reponse.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(reponse.content))


def test_une_personne_se_trouve_dans_tous_les_modules(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(
        scene, "Fatou Diop", telephone="07 08 09 10 11", naissance=date(1990, 5, 4), service="ORL"
    )
    inscrire(scene, "Koffi Yao", service="Fatou Diop a appelé")
    facturer(scene, "F-1", "FATOU DIOP")
    facturer(scene, "F-2", "Koffi Yao")
    facturer(scene, "F-3", "Fatou Diop", client=scene.globex)

    trouve = chercher(chef, "diop fàtou")
    assert (noms(trouve), trouve["suites"], trouve["absents"], trouve["reserves"]) == (
        ["F-1", "Fatou Diop"],
        [],
        [],
        [],
    )
    facture, fiche = trouve["fiches"]
    # Le montant n'est pas personnel : la page ne montre que ce qui est coché.
    assert facture["champs"] == [{"libelle": "Payeur", "valeur": "FATOU DIOP"}]
    assert fiche == {
        "source": PATIENTS,
        "id": str(fatou),
        "module": "Essai personnes",
        "nom": "Fatou Diop",
        "supprimee": False,
        "champs": [
            {"libelle": "Nom", "valeur": "Fatou Diop"},
            {"libelle": "Telephone", "valeur": "07 08 09 10 11"},
            {"libelle": "Naissance", "valeur": "04/05/1990"},
        ],
        "fichiers": [],
    }


@pytest.mark.parametrize(
    ("mots", "trouvee"),
    [
        ("0708091011", True),
        ("07.08.09.10.11", True),
        ("07 08 09", True),
        ("04/05/1990", True),
        ("ordonnance de fatou", True),
        # Un nom et un numéro ensemble, avec ou sans espaces, avec ou sans indicatif.
        ("Fatou Diop 0708091011", True),
        ("07 08 09 10 11 fatou", True),
        ("Koffi 0708091011", False),
        ("+2250708091011", True),
        ("(+225) 07 08 09 10 11", True),
        ("00225 0708091011", True),
        ("+225 07 08 09 10 12", False),
        ("1990 0708091011", True),
        # Une plaque ou une carte grise se trouve sans ses signes, ou avec d'autres.
        ("ci1234", True),
        ("CI.1234", True),
        ("fatou ci-1234", True),
        ("ci1235", False),
        # Mais jamais deux mots qui se suivent par hasard.
        ("fatoudiop", False),
        ("diop1234", False),
        # Un accent seul n'est pas un mot.
        ("\u0301\u0301", False),
        # « ORL » n'est pas coché, et « % » n'a pas de sens à part.
        ("orl", False),
        ("%%", False),
        # Deux champs ne se lisent pas l'un à la suite de l'autre.
        ("diop07", False),
        ("  ", False),
    ],
)
def test_ce_qui_trouve_une_fiche(scene: Scene, chef: TestClient, mots: str, trouvee: bool) -> None:
    fatou = inscrire(
        scene, "Fatou Diop", telephone="07 08 09 10 11", naissance=date(1990, 5, 4), service="ORL"
    )
    joindre(scene, fatou, "ordonnance", "ordonnance de Fatou, CI-1234.pdf", b"%PDF")
    assert noms(chercher(chef, mots)) == ["Fatou Diop"] * trouvee


def test_la_corbeille_est_comprise(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")

    async def supprimer(base: Base) -> None:
        """Met la fiche à la corbeille.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await jeter(session, Patient, fatou, 1)

    scene.faire(supprimer)
    (fiche,) = chercher(chef, "fatou")["fiches"]
    assert fiche["supprimee"] is True
    assert "Fatou Diop (supprimé)" in telecharger(chef, [fiche]).read("donnees.html").decode()


def test_trop_de_fiches_se_dit(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recherche, "PAR_TABLE", 2)
    for n in range(3):
        inscrire(scene, f"Fatou {n}")
    trouve = chercher(chef, "fatou")
    assert (noms(trouve), trouve["suites"]) == (["Fatou 0", "Fatou 1"], ["Essai personnes"])


def test_une_table_en_panne_ne_cache_pas_les_autres(scene: Scene, chef: TestClient) -> None:
    inscrire(scene, "Fatou Diop")
    facturer(scene, "F-1", "Fatou Diop")
    jouer(
        scene.adresses,
        lambda: op.execute(
            f"do $$ declare r text; begin for r in select grantee from"  # noqa: S608
            f" information_schema.role_table_grants where table_name = '{FACTURES}'"
            f" and grantee <> current_user loop execute format("
            f"'revoke select on {FACTURES} from %I', r); end loop; end $$"
        ),
    )
    trouve = chercher(chef, "fatou")
    assert (noms(trouve), trouve["absents"]) == (["Fatou Diop"], ["Essai factures"])


def test_seul_qui_en_a_le_droit_cherche_et_il_voit_tout(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    siennes: Limites = {"essai.lire": "siennes"}
    accueil = scene.faire(lambda b: creer_role(b, scene.acme, "Accueil", "essai.lire"))
    archives = scene.faire(
        lambda b: creer_role(b, scene.acme, "Archives", "essai.lire", CHERCHER, limites=siennes)
    )
    scene.inscrire("koffi@exemple.ci", role=accueil)
    scene.inscrire("awa@exemple.ci", role=archives)
    corps = {"fiches": [{"source": PATIENTS, "id": str(fatou)}]}
    chef.cookies.clear()
    connecter(chef, "koffi@exemple.ci")
    assert chef.post(CHERCHE, json={"recherche": "fatou"}).status_code == 403
    assert chef.post(DOSSIER, json=corps).status_code == 403
    chef.cookies.clear()
    # Une réponse incomplète serait fausse : la portée des rôles ne joue pas ici.
    connecter(chef, "awa@exemple.ci")
    assert noms(chercher(chef, "fatou")) == ["Fatou Diop"]


def test_un_champ_reserve_se_dit_sans_se_montrer(scene: Scene, chef: TestClient) -> None:
    inscrire(scene, "Fatou Diop", avis="Souffre du dos")
    assert noms(chercher(chef, "souffre")) == ["Fatou Diop"]
    role = scene.faire(lambda b: creer_role(b, scene.acme, "Accueil", CHERCHER))
    scene.inscrire("awa@exemple.ci", role=role)
    chef.cookies.clear()
    connecter(chef, "awa@exemple.ci")
    trouve = chercher(chef, "souffre")
    assert (noms(trouve), trouve["reserves"]) == ([], ["Essai personnes : Avis"])
    trouve = chercher(chef, "fatou")
    assert "Souffre" not in json.dumps(trouve)
    dossier = telecharger(chef, trouve["fiches"])
    page = dossier.read("donnees.html").decode()
    # Ceux des modules du projet peuvent s'y trouver aussi.
    (dit,) = (ligne for ligne in page.splitlines() if "ne sont pas dans ce dossier" in ligne)
    assert "Essai personnes : Avis" in dit
    assert "Souffre" not in page + dossier.read("donnees.json").decode()


def test_le_dossier_se_lit_sans_l_application(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(
        scene, "Fatou <b>Diop</b>", telephone="07 08", naissance=date(1990, 5, 4), service="ORL"
    )
    joindre(scene, fatou, "ordonnance", "reçu n° 5 #1.pdf", b"%PDF-1")
    joindre(scene, fatou, "ordonnance", "perdu.pdf", None)
    joindre(scene, fatou, "radio", "non cochée.pdf", b"%PDF-2")
    facturer(scene, "F-1", "Fatou <b>Diop</b>")

    dossier = telecharger(chef, chercher(chef, "fatou")["fiches"])
    assert sorted(dossier.namelist()) == [
        "donnees.html",
        "donnees.json",
        "fichiers/001 reçu n° 5 #1.pdf",
    ]
    assert dossier.read("fichiers/001 reçu n° 5 #1.pdf") == b"%PDF-1"

    page = dossier.read("donnees.html").decode()
    assert "Fatou &lt;b&gt;Diop&lt;/b&gt;" in page
    assert "<b>" not in page
    assert 'href="fichiers/001%20re%C3%A7u%20n%C2%B0%205%20%231.pdf"' in page
    assert "perdu.pdf (ce fichier n'est plus sur le serveur)" in page
    assert "ORL" not in page

    assert SANS_LE_COMPTE in page

    contenu = json.loads(dossier.read("donnees.json"))
    assert contenu["a_savoir"] == SANS_LE_COMPTE
    facture, fiche = contenu["fiches"]
    assert facture["champs"] == [{"champ": "Payeur", "valeur": "Fatou <b>Diop</b>"}]
    assert {"champ": "Naissance", "valeur": "1990-05-04"} in fiche["champs"]
    assert [f["place"] for f in fiche["fichiers"]] == ["fichiers/001 reçu n° 5 #1.pdf", None]


def test_le_journal_dit_qui_a_telecharge_et_jamais_de_qui(scene: Scene, chef: TestClient) -> None:
    inscrire(scene, "Fatou Diop")
    facturer(scene, "F-1", "Fatou Diop")
    telecharger(chef, chercher(chef, "fatou")["fiches"])
    lignes = chef.get("/api/journal", params={"source": "comptes"}).json()["elements"]
    note = lignes[0]
    assert (note["fait"], note["auteur"], note["soi"]) == (
        "Données d'une personne téléchargées : 2 fiches",
        "Mariam",
        True,
    )
    assert "Fatou" not in json.dumps(lignes)


def test_une_fiche_disparue_ou_d_ailleurs_est_refusee(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    for source, id in ((PATIENTS, uuid7()), ("comptes", fatou), ("inconnue", fatou)):
        choix = [{"source": PATIENTS, "id": str(fatou)}, {"source": source, "id": str(id)}]
        reponse = chef.post(DOSSIER, json={"fiches": choix})
        assert (reponse.status_code, reponse.json()["detail"]) == (
            404,
            "Une fiche choisie n'existe plus. Cherchez de nouveau.",
        )


def test_rien_ne_reste_sur_le_serveur(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    joindre(scene, fatou, "ordonnance", "a.pdf", b"%PDF")
    fiches = chercher(chef, "fatou")["fiches"]
    attente: Path = scene.api.state.attente.dossier
    telecharger(chef, fiches)
    assert [*attente.iterdir()] == []

    async def refuser(*_: object) -> bool:
        """Joue un stockage arrêté.

        Args:
            *_: Ce que l'application demande.

        Raises:
            RangementIndisponibleError: Toujours.
        """
        raise RangementIndisponibleError("ne répond pas")

    async def remplir(*_: object) -> bool:
        """Joue un disque qui se remplit.

        Args:
            *_: Ce que l'application demande.

        Raises:
            OSError: Toujours.
        """
        raise OSError(errno.ENOSPC, "plus de place")

    choix = [{"source": fiches[0]["source"], "id": fiches[0]["id"]}]
    for panne, code, dit in (
        (refuser, 503, "Le dossier n'a pas pu être préparé"),
        (remplir, 507, "Le disque du serveur est presque plein"),
    ):
        monkeypatch.setattr(scene.api.state.rangement, "copier", panne)
        reponse = chef.post(DOSSIER, json={"fiches": choix})
        assert reponse.status_code == code
        assert dit in reponse.json()["detail"]
        assert [*attente.iterdir()] == []
    # Rien n'est parti ces deux fois-là.
    lignes = chef.get("/api/journal", params={"source": "comptes"}).json()["elements"]
    assert len([ligne for ligne in lignes if "téléchargées" in (ligne["fait"] or "")]) == 1


def test_un_champ_reserve_par_la_seule_base_reste_cache(scene: Scene, chef: TestClient) -> None:
    del chef
    inscrire(scene, "Fatou Diop", avis="Souffre du dos")
    # Le module n'est plus dans l'application, et sa table est restée.
    with scene.ouvrir(developpement=True) as visite:
        connecter(visite, CHEF)
        assert noms(chercher(visite, "souffre")) == []
        trouve = chercher(visite, "fatou")
        assert (noms(trouve), trouve["reserves"]) == (["Fatou Diop"], ["Essai personnes : Avis"])
        assert "Souffre" not in json.dumps(trouve)


def test_une_table_ecrite_a_la_main_se_cherche_aussi(scene: Scene, chef: TestClient) -> None:
    def creer() -> None:
        """Crée des notes, dont une colonne a le nom que la recherche donne à son texte."""
        creer_table_du_client(
            "essai_notes",
            sa.Column("texte", sa.Text),
            sa.Column("le", sa.Date),
            sa.Column("a", sa.Time),
            sa.Column("details", JSONB),
        )
        tenir_le_journal("essai_notes", nom="texte", personnels=("texte", "le", "a", "details"))

    jouer(scene.adresses, creer)

    def noter(texte: str | None, le: str) -> None:
        """Ajoute une note.

        Args:
            texte: Son texte.
            le: Sa date, écrite pour PostgreSQL.
        """
        valeurs = {"id": uuid7(), "texte": texte, "le": le}

        def ajouter(connexion: Connection) -> None:
            """L'écrit avec le compte propriétaire : le pilote refuserait une date d'avant l'an 1.

            Args:
                connexion: Connexion de ce compte.
            """
            connexion.execute(
                sa.text("select set_config('kora.tenant', :client, true)"),
                {"client": str(scene.acme)},
            )
            connexion.execute(
                sa.text(
                    "insert into essai_notes (id, texte, le, a, details) values"
                    " (:id, :texte, cast(cast(:le as text) as date), '08:30',"
                    ' \'{"lien": "tante"}\')'
                ),
                valeurs,
            )

        en_transaction(scene.adresses, ajouter)

    noter("Fatou a rappelé", "2026-12-27")
    noter(None, "2020-01-02")
    trouve = chercher(chef, "fatou")
    assert (noms(trouve), trouve["absents"]) == (["Fatou a rappelé"], [])
    valeurs = {c["libelle"]: c["valeur"] for c in trouve["fiches"][0]["champs"]}
    assert (valeurs["A"], valeurs["Details"]) == ("08:30", '{"lien": "tante"}')
    # Vide n'est pas réservé.
    assert noms(chercher(chef, "02/01/2020")) == ["Sans nom"]

    # Python ne lit pas cette date : seul ce module ne répond pas.
    noter("Fatou, fille de César", "0044-03-15 BC")
    inscrire(scene, "Fatou Diop")
    trouve = chercher(chef, "fatou")
    assert (noms(trouve), trouve["absents"]) == (["Fatou Diop"], ["Essai notes"])


def test_une_recherche_trop_longue_s_arrete(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    inscrire(scene, "Fatou Diop")
    monkeypatch.setattr(recherche, "DUREE_ENTIERE", 0)
    trouve = chercher(chef, "fatou")
    assert (noms(trouve), trouve["absents"]) == ([], ["Essai factures", "Essai personnes"])


def test_sans_dossier_d_attente_personne_d_autre_ne_lit_le_dossier() -> None:
    chemin = _place(None, [])
    try:
        assert chemin.stat().st_mode & 0o077 == 0 or os.name == "nt"
    finally:
        chemin.unlink()


def test_les_mots_d_un_module_viennent_de_sa_fiche(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mots, "_MODULES", tmp_path)
    (tmp_path / "dossiers").mkdir()
    (tmp_path / "dossiers" / "module.json").write_text(
        json.dumps(
            {
                "titre": "Dossiers",
                "champs": [
                    {"libelle": "Téléphone", "nom": "telephone", "type": "texte"},
                    {"libelle": "Poids", "nom": "poids", "type": "nombre", "unite": "kg"},
                    {
                        "libelle": "Allergies",
                        "nom": "allergies",
                        "type": "choix-multiple",
                        "precision": "Lait,Œuf",
                    },
                    {
                        "libelle": "Groupe",
                        "nom": "groupe",
                        "type": "choix",
                        "precision": "Équipe A,18-25 ans,Index,Cœur,Chef d’équipe",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    mots.mots_de.cache_clear()
    lus = mots.mots_de("dossiers")
    assert (lus.titre, lus.libelle("telephone")) == ("Dossiers", "Téléphone")
    assert lus.libelle("date_de_naissance") == "Date de naissance"
    assert lus.ecrire("groupe", "equipe_a") == "Équipe A"
    assert lus.ecrire("groupe", "retiree") == "retiree"
    # Les codes que « codeDeValeur » donne, dans internal/module de Kora.
    assert lus.ecrire("groupe", "v_18_25_ans") == "18-25 ans"
    assert lus.ecrire("groupe", "v_index") == "Index"
    assert lus.ecrire("groupe", "coeur") == "Cœur"
    assert lus.ecrire("groupe", "chef_d_equipe") == "Chef d’équipe"
    assert lus.ecrire("allergies", ["lait", "oeuf", "retiree"]) == "Lait, Œuf, retiree"
    assert lus.ecrire("x", ["lait"]) == '["lait"]'
    # La base rend toutes les décimales de la colonne.
    assert lus.ecrire("poids", Decimal("12.500")) == "12,5\u00a0kg"
    assert lus.ecrire("poids", Decimal("1250.000")) == "1\u00a0250\u00a0kg"
    assert lus.ecrire("x", Decimal("12.50")) == "12,50"
    assert lus.ecrire("groupe", b"\x00") == "(contenu qui ne se lit pas)"
    assert (lus.ecrire("x", True), lus.ecrire("x", 12500)) == ("oui", "12\u00a0500")
    assert mots.mots_de("fait_a_la_main").titre == "Fait a la main"
    mots.mots_de.cache_clear()


def test_les_lignes_d_un_module_ont_ses_mots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mots, "_MODULES", tmp_path)
    passagers = {
        "titre": "Passagers",
        "identifiant": "passagers-du-car",
        "champs": [{"libelle": "Téléphone", "nom": "telephone", "type": "texte"}],
    }
    for nom, contenu in (
        ("abime", "{"),
        ("voyages", json.dumps({"titre": "Voyages", "champs": [], "lignes": [passagers]})),
    ):
        (tmp_path / nom).mkdir()
        (tmp_path / nom / "module.json").write_text(contenu, encoding="utf-8")
    mots.mots_de.cache_clear()
    lus = mots.mots_de("passagers_du_car")
    assert (lus.titre, lus.libelle("telephone")) == ("Voyages, passagers", "Téléphone")
    mots.mots_de.cache_clear()
