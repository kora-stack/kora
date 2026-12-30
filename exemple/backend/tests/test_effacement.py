"""Effacer une personne : ce qui part, ce qui reste, et ce que la base refuse quand même."""

import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.audit import cacher_au_journal, tenir_le_journal
from app.base.connexion import Base
from app.base.corbeille import jeter, ouvrir_la_corbeille
from app.base.lignes import creer_les_lignes
from app.base.periodes import interdire_les_chevauchements
from app.base.portees import sans_limite
from app.base.tables import creer_table_du_client
from app.base.verrous import VerrouilleError
from app.circuits.tables import verrouiller_avec
from app.droits.modeles import ADMINISTRATEUR
from app.fichiers.rangement import RangementIndisponibleError
from app.fichiers.tables import PREFIXE, creer_les_fichiers
from app.personnes.droits import CHERCHER, EFFACER
from app.personnes.effaces import FICHIER, Registre
from app.personnes.restes import Restes
from tests.donnees import Horloge, creer_role, executer, jouer
from tests.scene import Scene, connecter, proteger
from tests.test_circuits import TABLE
from tests.test_circuits_routes import Clinique, ouvrir_la_clinique, poser
from tests.test_personnes import (
    CHEF,
    FACTURES,
    MODULE,
    PATIENTS,
    Patient,
    chercher,
    facturer,
    inscrire,
    joindre,
    noms,
)
from tests.test_personnes import creer_les_tables as creer_les_patients

EFFACE = "/api/donnees-personnelles/effacement"
BADGES = "essai_badges"


@pytest.fixture
def donnees(tmp_path: Path) -> Path:
    """Donne le dossier de données de l'application.

    Args:
        tmp_path: Dossier du test.

    Returns:
        Le dossier.
    """
    return tmp_path / "donnees-du-serveur"


@pytest.fixture
def chef(scene: Scene, donnees: Path) -> Iterator[TestClient]:
    """Connecte une administratrice chez « acme ».

    Args:
        scene: L'application.
        donnees: Son dossier de données.

    Yields:
        Son navigateur.
    """
    jouer(scene.adresses, creer_les_patients)
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Mariam")
    with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees) as visite:
        connecter(visite, CHEF)
        yield visite


def effacer(visite: TestClient, *fiches: tuple[str, UUID]) -> Any:  # noqa: ANN401
    """Efface des fiches comme la page le fait.

    Args:
        visite: Navigateur de qui efface.
        *fiches: Table et identifiant de chacune.

    Returns:
        La réponse.
    """
    choix = [{"source": source, "id": str(id)} for source, id in fiches]
    return visite.post(EFFACE, json={"fiches": choix})


def lire(scene: Scene, requete: str, *, client: UUID | None = None) -> list[tuple[Any, ...]]:
    """Lit la base, corbeille comprise.

    Args:
        scene: L'application.
        requete: Ce qui est lu.
        client: Chez qui. « acme » par défaut.

    Returns:
        Les lignes.
    """

    async def faire(base: Base) -> list[tuple[Any, ...]]:
        """Lit.

        Args:
            base: La base ouverte.

        Returns:
            Les lignes.
        """
        async with (
            base.session(client or scene.acme) as session,
            ouvrir_la_corbeille(session),
            sans_limite(session),
        ):
            return [tuple(ligne) for ligne in await session.execute(sa.text(requete))]

    return scene.faire(faire)


def factures(scene: Scene) -> list[UUID]:
    """Lit les identifiants des factures.

    Args:
        scene: L'application.

    Returns:
        Les identifiants, par numéro.
    """
    return [id for (id,) in lire(scene, f"select id from {FACTURES} order by numero")]  # noqa: S608


def test_seuls_les_champs_coches_partent(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(
        scene, "Fatou Diop", telephone="07 08", naissance=date(1990, 5, 4), service="ORL"
    )
    koffi = inscrire(scene, "Koffi Yao", telephone="05 06")
    facturer(scene, "F-1", "Fatou Diop")
    reponse = effacer(chef, (PATIENTS, fatou), (FACTURES, factures(scene)[0]))
    assert (reponse.status_code, reponse.json()) == (200, {"fiches": 2, "fichiers_restants": 0})
    lues = lire(
        scene,
        f"select id, nom, telephone, naissance, service, version from {PATIENTS}",  # noqa: S608
    )
    assert {id: reste for id, *reste in lues} == {
        # Une page ouverte avant ne pourra pas remettre l'ancien nom : la version a changé.
        fatou: ["Effacé", None, None, "ORL", 2],
        koffi: ["Koffi Yao", "05 06", None, None, 1],
    }
    assert lire(scene, f"select numero, payeur, montant::int from {FACTURES}") == [  # noqa: S608
        ("F-1", None, 5000)
    ]
    assert noms(chercher(chef, "fatou")) == []


def test_un_champ_reserve_et_la_corbeille_partent_aussi(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop", avis="Souffre du dos")

    async def supprimer(base: Base) -> None:
        """Met la fiche à la corbeille.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await jeter(session, Patient, fatou, 1)

    scene.faire(supprimer)
    # Elle ne voit ni l'avis ni les patients des autres, et les vide pourtant sans les lire.
    role = scene.faire(
        lambda b: creer_role(
            b,
            scene.acme,
            "Archives",
            "essai.lire",
            CHERCHER,
            EFFACER,
            limites={"essai.lire": "siennes"},
        )
    )
    scene.inscrire("awa@exemple.ci", role=role)
    chef.cookies.clear()
    connecter(chef, "awa@exemple.ci")
    assert effacer(chef, (PATIENTS, fatou)).status_code == 200
    assert lire(
        scene,
        f"select nom, avis, supprime_le is not null from {PATIENTS}",  # noqa: S608
    ) == [("Effacé", None, True)]


def test_il_faut_les_deux_droits(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    for prenom, droit in (("awa", CHERCHER), ("koffi", EFFACER)):
        role = scene.faire(lambda b, p=prenom, d=droit: creer_role(b, scene.acme, p, d))
        scene.inscrire(f"{prenom}@exemple.ci", role=role)
        chef.cookies.clear()
        connecter(chef, f"{prenom}@exemple.ci")
        assert effacer(chef, (PATIENTS, fatou)).status_code == 403
    assert lire(scene, f"select nom from {PATIENTS}") == [("Fatou Diop",)]  # noqa: S608


def test_effacer_demande_le_mot_de_passe(scene: Scene, horloge: Horloge) -> None:
    jouer(scene.adresses, creer_les_patients)
    scene.inscrire(CHEF, role=ADMINISTRATEUR)
    fatou = inscrire(scene, "Fatou Diop")
    with scene.ouvrir(modules=(MODULE,)) as visite:
        connecter(visite, CHEF)
        proteger(visite, horloge)
        horloge.avancer(timedelta(hours=1))
        assert effacer(visite, (PATIENTS, fatou)).status_code == 403
    assert lire(scene, f"select nom from {PATIENTS}") == [("Fatou Diop",)]  # noqa: S608


def test_c_est_tout_ou_rien(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    for source, id in ((PATIENTS, uuid7()), ("comptes", fatou), ("inconnue", fatou)):
        reponse = effacer(chef, (PATIENTS, fatou), (source, id))
        assert (reponse.status_code, reponse.json()["detail"]) == (
            404,
            "Une fiche choisie n'existe plus. Cherchez de nouveau.",
        )
    ailleurs = effacer(chef, (PATIENTS, fatou), (FACTURES, uuid7()))
    assert ailleurs.status_code == 404
    assert lire(scene, f"select nom, version from {PATIENTS}") == [("Fatou Diop", 1)]  # noqa: S608
    assert not (scene.api.state.reglages.donnees / FICHIER).exists()


def test_un_client_n_efface_rien_chez_un_autre(scene: Scene, chef: TestClient) -> None:
    facturer(scene, "F-1", "Fatou Diop")
    facturer(scene, "F-1", "Fatou Diop", client=scene.globex)
    payeur = f"select id, payeur from {FACTURES}"  # noqa: S608
    ((ailleurs, _),) = lire(scene, payeur, client=scene.globex)
    assert effacer(chef, (FACTURES, ailleurs)).status_code == 404
    assert effacer(chef, (FACTURES, factures(scene)[0])).status_code == 200
    assert lire(scene, payeur, client=scene.globex) == [(ailleurs, "Fatou Diop")]


def test_un_nom_unique_le_reste(scene: Scene, chef: TestClient) -> None:
    executer(scene.adresses, f"create unique index on {PATIENTS} (tenant_id, nom)")
    deux = [inscrire(scene, nom) for nom in ("Fatou Diop", "Fatou Ba")]
    assert effacer(chef, *((PATIENTS, id) for id in deux)).status_code == 200
    lus = lire(scene, f"select nom from {PATIENTS}")  # noqa: S608
    assert {nom for (nom,) in lus} == {f"Effacé {id.hex[-12:]}" for id in deux}


def test_un_index_sur_un_calcul_ne_bloque_pas_la_deuxieme(scene: Scene, chef: TestClient) -> None:
    executer(scene.adresses, f"create unique index on {PATIENTS} (tenant_id, lower(nom))")
    deux = [inscrire(scene, nom) for nom in ("Fatou Diop", "Koffi Yao")]
    assert [effacer(chef, (PATIENTS, id)).status_code for id in deux] == [200, 200]
    lus = {nom for (nom,) in lire(scene, f"select nom from {PATIENTS}")}  # noqa: S608
    assert lus == {"Effacé", f"Effacé {deux[1].hex[-12:]}"}


def test_deux_effaces_au_meme_moment_ne_se_genent_pas(scene: Scene, chef: TestClient) -> None:
    """Un patient n'a pas deux rendez-vous à la fois. Tous s'appellent « Effacé » ensuite."""
    executer(
        scene.adresses,
        f"alter table {PATIENTS} add du date default '2027-03-12',"
        " add au date default '2027-03-13'",
    )
    jouer(
        scene.adresses, lambda: interdire_les_chevauchements(PATIENTS, "nom", debut="du", fin="au")
    )
    deux = [inscrire(scene, nom) for nom in ("Fatou Diop", "Koffi Yao")]
    assert [effacer(chef, (PATIENTS, id)).status_code for id in deux] == [200, 200]
    lus = {nom for (nom,) in lire(scene, f"select nom from {PATIENTS}")}  # noqa: S608
    assert lus == {"Effacé", f"Effacé {deux[1].hex[-12:]}"}


def test_un_declencheur_qui_refuse_nomme_aussi_son_module(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    executer(
        scene.adresses,
        "create function public.pas_ce_nom() returns trigger language plpgsql as"
        " $$ begin raise exception 'nom interdit'; end $$",
        f"create trigger pas_ce_nom before update on {PATIENTS}"
        " for each row execute function public.pas_ce_nom()",
    )
    reponse = effacer(chef, (PATIENTS, fatou))
    assert reponse.status_code == 409
    assert "« Essai personnes »" in reponse.json()["detail"]


def test_la_reponse_gardee_pour_un_envoi_repete_part_aussi(scene: Scene, chef: TestClient) -> None:
    fatou, koffi = inscrire(scene, "Fatou Diop"), inscrire(scene, "Koffi Yao")
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        *(
            "insert into envois (id, tenant_id, compte_id, cle, demande, reponse, cree_le)"  # noqa: S608
            f" select '{uuid7()}', tenant_id, id, '{uuid7()}', '', '{reponse}', now()"
            " from comptes limit 1"
            for reponse in (
                json.dumps({"id": str(fatou), "nom": "Fatou Diop"}),
                json.dumps({"numero": "F-1", "patient": {"id": str(fatou), "nom": "Fatou Diop"}}),
                json.dumps({"id": str(koffi), "nom": "Koffi Yao"}),
            )
        ),
    )
    assert effacer(chef, (PATIENTS, fatou)).status_code == 200
    ((reste,),) = lire(scene, "select reponse from envois")
    assert "Koffi" in reste


def test_un_module_qui_refuse_se_nomme(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    facturer(scene, "F-1", "Fatou Diop")
    executer(
        scene.adresses, f"alter table {PATIENTS} add constraint deux_mots check (nom like '% %')"
    )
    reponse = effacer(chef, (FACTURES, factures(scene)[0]), (PATIENTS, fatou))
    assert reponse.status_code == 409
    assert reponse.json()["detail"] == (
        "Le module « Essai personnes » refuse un champ vide ou « Effacé ». Rien n'a été effacé. "
        "Prévenez l'administrateur."
    )
    assert lire(scene, f"select payeur from {FACTURES}") == [("Fatou Diop",)]  # noqa: S608


def test_les_fichiers_partent_sans_corbeille(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    joindre(scene, fatou, "ordonnance", "fatou.pdf", b"%PDF-1")
    joindre(scene, fatou, "radio", "non coché.pdf", b"%PDF-2")
    ranges: Path = scene.api.state.rangement.dossier
    assert effacer(chef, (PATIENTS, fatou)).json()["fichiers_restants"] == 0
    assert [f.read_bytes() for f in ranges.rglob("*") if f.is_file()] == [b"%PDF-2"]
    assert lire(scene, "select nom from fichiers_joints") == [("non coché.pdf",)]
    assert lire(scene, f"select nom from {PREFIXE}{PATIENTS}") == [("non coché.pdf",)]  # noqa: S608


def test_un_stockage_arrete_laisse_ses_fichiers_au_menage(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    for nom in ("a.pdf", "b.pdf"):
        joindre(scene, fatou, "ordonnance", nom, b"%PDF")
    rangement = scene.api.state.rangement

    async def refuser(*_: object) -> None:
        """Joue un stockage arrêté.

        Args:
            *_: Ce que l'application demande.

        Raises:
            RangementIndisponibleError: Toujours.
        """
        raise RangementIndisponibleError("ne répond pas")

    with monkeypatch.context() as panne:
        panne.setattr(rangement, "effacer", refuser)
        reponse = effacer(chef, (PATIENTS, fatou))
    assert (reponse.status_code, reponse.json()["fichiers_restants"]) == (200, 2)
    assert lire(scene, f"select nom from {PATIENTS}") == [("Effacé",)]  # noqa: S608
    # Un envoi que quelqu'un n'a pas encore enregistré n'est pas à prendre.
    joindre(scene, inscrire(scene, "Koffi Yao"), "ordonnance", "koffi.pdf", b"%PDF")
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        f"delete from {PREFIXE}{PATIENTS}",  # noqa: S608
    )
    assert scene.faire(lambda base: Restes(base, rangement).passer()) == 2
    assert lire(scene, "select nom from fichiers_joints") == [("koffi.pdf",)]


def test_le_journal_dit_qui_a_efface_et_jamais_de_qui(scene: Scene, chef: TestClient) -> None:
    fatou = inscrire(scene, "Fatou Diop", telephone="07 08")
    joindre(scene, fatou, "ordonnance", "fatou.pdf", b"%PDF-1")
    effacer(chef, (PATIENTS, fatou))
    lignes = chef.get("/api/journal", params={"source": "comptes"}).json()["elements"]
    assert (lignes[0]["fait"], lignes[0]["auteur"]) == (
        "Données d'une personne effacées : 1 fiche",
        "Mariam",
    )
    tout = lire(scene, "select row_to_json(a)::text from audit a")
    assert "fatou" not in json.dumps(tout).lower()


# --- Un élément validé


def poser_des_depenses() -> None:
    """Crée des dépenses qui suivent un circuit, avec un devis et des photos."""
    poser()
    creer_les_fichiers(TABLE)
    verrouiller_avec(PREFIXE + TABLE, TABLE, colonne="element_id")


@pytest.fixture(name="c")
def clinique(scene: Scene, horloge: Horloge) -> Iterator[Clinique]:
    """Prépare une clinique où les dépenses suivent un circuit.

    Args:
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique, dont le circuit est réglé.
    """
    with ouvrir_la_clinique(scene.adresses, scene, horloge, tables=poser_des_depenses) as prete:
        prete.regler()
        yield prete


def valider(c: Clinique) -> UUID:
    """Fait valider une dépense, puis coche son nom et ses devis comme personnels.

    Args:
        c: La clinique.

    Returns:
        La dépense.
    """
    depense = c.saisir()
    joindre_a(c.scene, depense, "devis", "devis de Fatou.pdf")
    joindre_a(c.scene, depense, "photo", "façade.pdf")
    demande = c.envoyer("koffi", depense).json()["id"]
    assert c.decider("awa", demande).json()["etat"] == "validee"
    # Après coup : la décision a donc recopié le nom.
    jouer(c.scene.adresses, lambda: cacher_au_journal(TABLE, "objet", fichiers=("devis",)))
    return depense


def joindre_a(scene: Scene, depense: UUID, champ: str, nom: str) -> None:
    """Joint un fichier à une dépense, sans son contenu.

    Args:
        scene: L'application.
        depense: La dépense.
        champ: Son champ.
        nom: Nom du fichier.
    """

    async def ajouter(base: Base) -> None:
        """Écrit ses deux lignes.

        Args:
            base: La base ouverte.
        """
        fichier = uuid7()
        async with base.session(scene.acme) as session:
            await session.execute(
                sa.text(
                    "insert into fichiers_joints (id, champ, nom, genre, taille, empreinte,"
                    " envoye_par, envoye_le) select :fichier, :de, :nom, 'application/pdf', 1, 'e',"
                    " c.id, now() from comptes c limit 1"
                ),
                {"fichier": fichier, "de": f"{TABLE}.{champ}", "nom": nom},
            )
            await session.execute(
                sa.text(
                    f"insert into {PREFIXE}{TABLE} (id, element_id, champ, rang, fichier_id, nom)"  # noqa: S608
                    " values (:id, :depense, :champ, 0, :fichier, :nom)"
                ),
                {"id": uuid7(), "depense": depense, "champ": champ, "fichier": fichier, "nom": nom},
            )

    scene.faire(ajouter)


def refuser(c: Clinique, essai: Callable[[AsyncSession], Awaitable[Any]]) -> None:
    """Vérifie que la base refuse un changement parce qu'il est verrouillé, et non pour autre chose.

    Args:
        c: La clinique.
        essai: Ce que Mariam essaie.
    """
    with pytest.raises((VerrouilleError, DBAPIError)) as refus:
        c.par("mariam", essai)
    if isinstance(refus.value, DBAPIError):
        assert getattr(refus.value.orig, "sqlstate", None) == "42501"


def test_un_element_valide_s_efface_sans_changer_ce_qui_l_est(c: Clinique) -> None:
    depense = valider(c)
    avant = lire(c.scene, "select count(*) from audit")
    reponse = effacer(c["mariam"], (TABLE, depense))
    assert reponse.status_code == 200, reponse.text
    assert lire(c.scene, f"select objet, montant::int from {TABLE}") == [("Effacé", 5000)]  # noqa: S608
    assert lire(c.scene, f"select nom from {PREFIXE}{TABLE}") == [("façade.pdf",)]  # noqa: S608
    assert lire(c.scene, "select nom, etat, valeur from demandes_de_validation") == [
        ("Effacé", "validee", "5000.00")
    ]
    assert lire(c.scene, "select nom, geste from decisions_de_validation") == [("Effacé", "valide")]
    # Le journal garde ce qu'il disait quand le champ n'était pas coché, et n'en dit pas plus.
    neuves = lire(
        c.scene,
        "select row_to_json(a)::text from audit a order by le, id"  # noqa: S608
        f" offset {avant[0][0]}",
    )
    assert neuves
    assert "groupe" not in json.dumps(neuves).lower()
    assert "fatou" not in json.dumps(neuves).lower()
    vue = c["koffi"].get(f"/api/validation/elements/{TABLE}/{depense}").json()
    assert vue["etat"] == "validee"


@pytest.mark.parametrize(
    "ordre",
    [
        f"update {TABLE} set montant = 1",  # noqa: S608
        f"update {TABLE} set objet = 'Autre nom'",  # noqa: S608
        f"update {TABLE} set objet = 'Effacé', montant = 1",  # noqa: S608
        f"update {TABLE} set objet = 'Effacé par Koffi'",  # noqa: S608
        f"delete from {TABLE}",  # noqa: S608
        f"delete from {PREFIXE}{TABLE} where champ = 'photo'",  # noqa: S608
        f"update {PREFIXE}{TABLE} set champ = 'devis'",  # noqa: S608
        "update demandes_de_validation set etat = 'refusee'",
        "update demandes_de_validation set nom = 'Autre nom'",
        "update demandes_de_validation set nom = 'Effacé', etape = 2",
        "delete from demandes_de_validation",
        "update decisions_de_validation set motif = 'Autre'",
        "update decisions_de_validation set nom = 'Autre nom'",
        "delete from decisions_de_validation",
    ],
)
def test_effacer_ne_permet_rien_d_autre(c: Clinique, ordre: str) -> None:
    valider(c)

    async def essayer(session: AsyncSession) -> None:
        """Se dit « effacement », et change autre chose.

        Args:
            session: Session de Mariam.
        """
        async with sans_limite(session), ouvrir_la_corbeille(session):
            await session.execute(sa.text("select set_config('kora.effacement', 'oui', true)"))
            await session.execute(sa.text(ordre))

    refuser(c, essayer)


def test_sans_le_dire_rien_ne_s_efface(c: Clinique) -> None:
    valider(c)
    for ordre in (
        f"update {TABLE} set objet = 'Effacé'",  # noqa: S608
        "update demandes_de_validation set nom = 'Effacé'",
        "update decisions_de_validation set nom = 'Effacé'",
        f"delete from {PREFIXE}{TABLE} where champ = 'devis'",  # noqa: S608
    ):
        essai: Callable[[AsyncSession], Awaitable[Any]] = lambda s, o=ordre: s.execute(sa.text(o))  # noqa: E731
        refuser(c, essai)


# --- Après une restauration


def revenir_en_arriere(scene: Scene, fiche: UUID) -> None:
    """Remet la base comme une sauvegarde d'avant l'effacement.

    Args:
        scene: L'application.
        fiche: La fiche effacée.
    """
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        f"update {PATIENTS} set nom = 'Fatou Diop', telephone = '07 08' where id = '{fiche}'",  # noqa: S608
        "delete from kora.effacements",
    )


def test_une_restauration_n_y_change_rien(scene: Scene, chef: TestClient, donnees: Path) -> None:
    fatou = inscrire(scene, "Fatou Diop", telephone="07 08")
    effacer(chef, (PATIENTS, fatou))
    lignes = (donnees / FICHIER).read_text().splitlines()
    assert len(lignes) == 1
    assert "Fatou" not in lignes[0]
    revenir_en_arriere(scene, fatou)
    joindre(scene, fatou, "ordonnance", "fatou.pdf", b"%PDF-1")
    with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees) as visite:
        connecter(visite, CHEF)
        assert noms(chercher(visite, "fatou")) == []
        ranges: Path = scene.api.state.rangement.dossier
        # Les fichiers partent juste après le démarrage, sans le retarder.
        fin = time.monotonic() + 10
        while (restes := [f for f in ranges.rglob("*") if f.is_file()]) and time.monotonic() < fin:
            time.sleep(0.05)
        assert restes == []
    assert lire(scene, f"select nom, telephone from {PATIENTS}") == [("Effacé", None)]  # noqa: S608
    # Personne ne l'a fait : c'est l'application.
    auteurs = f"select auteur from audit where source = '{PATIENTS}' order by le desc limit 1"  # noqa: S608
    assert lire(scene, auteurs) == [(None,)]
    # Une personne inscrite depuis sur cette fiche y reste : l'effacement n'est refait qu'une fois.
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        f"update {PATIENTS} set nom = 'Koffi Yao'",  # noqa: S608
    )
    with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees):
        pass
    assert lire(scene, f"select nom from {PATIENTS}") == [("Koffi Yao",)]  # noqa: S608
    assert (donnees / FICHIER).read_text().splitlines() == lignes


def test_le_fichier_perdu_se_refait(scene: Scene, chef: TestClient, donnees: Path) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    effacer(chef, (PATIENTS, fatou))
    avant = Registre(donnees / FICHIER).lire()
    (donnees / FICHIER).unlink()
    with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees):
        pass
    assert Registre(donnees / FICHIER).lire() == avant
    assert [e.element for e in avant.values()] == [fatou]


def test_un_disque_plein_n_annule_pas_l_effacement(
    scene: Scene,
    chef: TestClient,
    donnees: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fatou = inscrire(scene, "Fatou Diop")

    def refuser(*_: object) -> None:
        """Joue un disque plein.

        Args:
            *_: Ce que l'application demande.

        Raises:
            OSError: Toujours.
        """
        raise OSError(28, "plus de place")

    with monkeypatch.context() as panne, caplog.at_level(logging.ERROR, logger="app"):
        panne.setattr(Registre, "ajouter", refuser)
        assert effacer(chef, (PATIENTS, fatou)).status_code == 200
    assert "effacements.jsonl" in caplog.text
    assert not (donnees / FICHIER).exists()


def test_ce_qui_n_existe_plus_est_passe(
    scene: Scene, chef: TestClient, donnees: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    effacer(chef, (PATIENTS, fatou))
    ligne = json.loads((donnees / FICHIER).read_text())
    with (donnees / FICHIER).open("a") as fichier:
        for change in (
            {"client": str(uuid7())},
            {"table": "retiree"},
            {"element": str(uuid7())},
        ):
            fichier.write(json.dumps(ligne | {"id": str(uuid7())} | change) + "\n")
        # Un serveur coupé en pleine écriture.
        fichier.write('{"id": "0')
    with (
        caplog.at_level(logging.WARNING, logger="app"),
        scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees),
    ):
        assert scene.api.state.base.prete
    assert "une ligne illisible" in caplog.text
    # Le client inconnu et la table retirée attendent ; la fiche disparue est notée.
    assert lire(scene, "select count(*) from public.kora_effacements()") == [(2,)]


def test_un_effacement_impossible_garde_la_base_fermee(
    scene: Scene, chef: TestClient, donnees: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    effacer(chef, (PATIENTS, fatou))
    revenir_en_arriere(scene, fatou)
    executer(
        scene.adresses, f"alter table {PATIENTS} add constraint deux_mots check (nom like '% %')"
    )
    with (
        caplog.at_level(logging.WARNING, logger="app"),
        scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees),
    ):
        assert not scene.api.state.base.prete
    assert f"{PATIENTS}" in caplog.text
    assert "effacements.jsonl" in caplog.text


def test_un_avertissement_ne_se_repete_pas(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / FICHIER).write_text("illisible\n")
    registre = Registre(tmp_path / FICHIER)
    with caplog.at_level(logging.WARNING, logger="app"):
        for _ in range(3):
            assert registre.lire() == {}
    assert len(caplog.records) == 1


def test_un_compte_qui_ne_fait_que_lire_n_ecrit_pas_la_liste(scene: Scene) -> None:
    # Comme le compte des sauvegardes : il lit tout, et n'écrit nulle part.
    jouer(
        scene.adresses,
        lambda: op.execute(
            "do $$ declare r text; begin for r in select grantee from"
            " information_schema.role_table_grants where table_name = 'fichiers_joints'"
            " and privilege_type = 'INSERT' and grantee <> current_user loop execute format("
            "'revoke insert on fichiers_joints from %I', r); end loop; end $$"
        ),
    )
    ordre = f"select public.kora_noter_l_effacement('{uuid7()}', 'x', '{uuid7()}', now())"
    with pytest.raises(DBAPIError, match="ne peut que lire"):
        lire(scene, ordre)


def test_l_application_ne_defait_pas_la_liste(scene: Scene, chef: TestClient) -> None:
    effacer(chef, (PATIENTS, inscrire(scene, "Fatou Diop")))
    for ordre in ("delete from kora.effacements", "select * from kora.effacements"):
        with pytest.raises(DBAPIError, match="permission denied"):
            lire(scene, ordre)


def test_les_lignes_d_un_element_s_effacent_aussi(scene: Scene, chef: TestClient) -> None:
    fatou, visite = inscrire(scene, "Fatou Diop"), uuid7()

    def creer() -> None:
        """Crée les visites d'un patient, dont une nomme son accompagnant."""
        creer_les_lignes(
            "essai_visites",
            sa.Column("motif", sa.Text, nullable=False),
            sa.Column("accompagnant", sa.Text),
            de=PATIENTS,
        )
        tenir_le_journal(
            "essai_visites",
            nom="motif",
            element="element_id",
            ignores=("rang",),
            personnels=("accompagnant",),
        )
        op.execute(f"select set_config('kora.tenant', '{scene.acme}', true)")
        op.execute(
            "insert into essai_visites (id, element_id, rang, motif, accompagnant)"  # noqa: S608
            f" values ('{visite}', '{fatou}', 0, 'Contrôle', 'Issa Koné')"
        )

    async def supprimer(base: Base) -> None:
        """Met la fiche du patient à la corbeille.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await jeter(session, Patient, fatou, 1)

    jouer(scene.adresses, creer)
    [fiche] = chercher(chef, "issa")["fiches"]
    assert (fiche["source"], fiche["id"], fiche["supprimee"]) == (
        "essai_visites",
        str(visite),
        False,
    )
    # Une ligne est dans la corbeille avec son élément.
    scene.faire(supprimer)
    assert [f["supprimee"] for f in chercher(chef, "issa")["fiches"]] == [True]
    assert effacer(chef, ("essai_visites", visite)).status_code == 200
    assert lire(scene, "select motif, accompagnant from essai_visites") == [("Contrôle", None)]
    # La fiche du patient, ouverte ailleurs, ne remettra pas ce nom : sa version a changé.
    assert lire(scene, f"select nom, version from {PATIENTS}") == [("Fatou Diop", 3)]  # noqa: S608


def test_une_ligne_nommee_par_un_lien_porte_le_nom_de_son_element(
    scene: Scene, chef: TestClient
) -> None:
    fatou, suivi = inscrire(scene, "Fatou Diop"), uuid7()

    def creer() -> None:
        """Crée les suivis d'un patient : le médecin d'abord, donc un identifiant."""
        creer_les_lignes(
            "essai_suivis",
            sa.Column("medecin", sa.Uuid, nullable=False),
            sa.Column("contact", sa.Text),
            de=PATIENTS,
        )
        tenir_le_journal(
            "essai_suivis",
            nom="medecin",
            element="element_id",
            ignores=("rang",),
            personnels=("contact",),
        )
        op.execute(f"select set_config('kora.tenant', '{scene.acme}', true)")
        op.execute(
            "insert into essai_suivis (id, element_id, rang, medecin, contact)"  # noqa: S608
            f" values ('{suivi}', '{fatou}', 0, '{uuid7()}', 'Issa Koné')"
        )

    jouer(scene.adresses, creer)
    assert [(f["id"], f["nom"]) for f in chercher(chef, "issa")["fiches"]] == [
        (str(suivi), "Fatou Diop")
    ]


def test_le_refus_de_l_element_d_une_ligne_se_dit(scene: Scene, chef: TestClient) -> None:
    fatou, visite = inscrire(scene, "Fatou Diop"), uuid7()

    def creer() -> None:
        """Crée une visite, puis ferme les patients à tout changement."""
        creer_les_lignes("essai_visites", sa.Column("accompagnant", sa.Text), de=PATIENTS)
        tenir_le_journal(
            "essai_visites",
            nom="accompagnant",
            element="element_id",
            ignores=("rang",),
            personnels=("accompagnant",),
        )
        op.execute(f"select set_config('kora.tenant', '{scene.acme}', true)")
        op.execute(
            "insert into essai_visites (id, element_id, rang, accompagnant)"  # noqa: S608
            f" values ('{visite}', '{fatou}', 0, 'Issa Koné')"
        )
        op.execute(
            "create function essai_ferme() returns trigger language plpgsql as"
            " $$ begin raise exception 'dossier clos'; end $$"
        )
        op.execute(
            f"create trigger essai_ferme before update on {PATIENTS}"
            " for each row execute function essai_ferme()"
        )

    jouer(scene.adresses, creer)
    assert effacer(chef, ("essai_visites", visite)).status_code == 409
    assert lire(scene, "select accompagnant from essai_visites") == [("Issa Koné",)]


def test_une_table_sans_version_ni_corbeille(scene: Scene, chef: TestClient) -> None:
    def creer() -> None:
        """Crée une table écrite à la main, où tout est au plus simple."""
        creer_table_du_client(
            BADGES,
            sa.Column("porteur", sa.Text, nullable=False),
            sa.Column("initiales", sa.Text, sa.Computed("left(porteur, 1)", persisted=True)),
        )
        tenir_le_journal(BADGES, nom="id", personnels=("porteur", "initiales"))
        op.execute(f"select set_config('kora.tenant', '{scene.acme}', true)")
        op.execute(f"insert into {BADGES} (id, porteur) values ('{badge}', 'Fatou')")  # noqa: S608

    badge = uuid7()
    jouer(scene.adresses, creer)
    assert effacer(chef, (BADGES, badge)).status_code == 200
    assert lire(scene, f"select porteur, initiales from {BADGES}") == [("Effacé", "E")]  # noqa: S608
