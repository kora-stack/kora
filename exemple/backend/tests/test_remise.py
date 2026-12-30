"""Remettre un seul client : tout ce qui est à lui revient, et rien ne bouge chez les autres."""

import asyncio
import io
import json
import time
from collections.abc import Awaitable, Callable, Generator, Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from app.audit.__main__ import executer as lire_le_journal
from app.base import connexion, migrer, remise
from app.base.__main__ import executer as commande
from app.base.connexion import (
    FERMETURE,
    Base,
    BaseIndisponibleError,
    ClientFermeError,
    cle_de_fermeture,
)
from app.base.lignes import creer_les_lignes
from app.base.tables import creer_table_du_client
from app.droits.modeles import ADMINISTRATEUR
from app.fichiers.rangement import RangementIndisponibleError
from app.fichiers.tables import PREFIXE
from app.personnes import effacement
from app.personnes.restes import Restes
from tests.donnees import (
    Adresses,
    Horloge,
    changer_de_version,
    en_transaction,
    executer,
    jouer,
    mettre_a_jour,
    vider,
)
from tests.scene import Scene, connecter
from tests.test_boucles import TABLE as AGENTS
from tests.test_boucles import creer_la_regle as interdire_les_tours
from tests.test_boucles import creer_la_table as creer_les_agents
from tests.test_circuits import TABLE as DEPENSES
from tests.test_circuits_routes import DEMANDES, ouvrir_la_clinique, poser
from tests.test_effacement import effacer, lire, revenir_en_arriere
from tests.test_numeros import TABLE as FICHES_NUMEROTEES
from tests.test_numeros import ajouter_le_numero, creer_sans_numero
from tests.test_numeros import migrer as migrer_les_numeros
from tests.test_numeros import poser as numeroter_des_fiches
from tests.test_personnes import (
    CHEF,
    FACTURES,
    MODULE,
    PATIENTS,
    chercher,
    creer_les_tables,
    facturer,
    inscrire,
    joindre,
    noms,
)

SALLES = "essai_salles"
SEANCES = "essai_seances"
DATE = "27/12/2026 à 02 h 00"


def creer_le_cinema() -> None:
    """Crée des salles et des séances qui se citent l'une l'autre, et une salle dans une salle."""
    creer_table_du_client(
        SALLES,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("rang", sa.Integer, sa.Identity(always=True)),
        sa.Column("dans", sa.Uuid),
        sa.Column("prochaine", sa.Uuid),
        sa.Column("majuscules", sa.Text, sa.Computed("upper(nom)", persisted=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "dans"], [f"{SALLES}.tenant_id", f"{SALLES}.id"]),
    )
    creer_table_du_client(
        SEANCES,
        sa.Column("salle", sa.Uuid, nullable=False),
        sa.Column("prix", sa.Numeric(14, 2)),
        sa.ForeignKeyConstraint(["tenant_id", "salle"], [f"{SALLES}.tenant_id", f"{SALLES}.id"]),
    )
    op.execute(
        f"alter table {SALLES} add foreign key (tenant_id, prochaine)"
        f" references {SEANCES} (tenant_id, id)"
    )


def creer_tout() -> None:
    """Crée les tables de ces essais."""
    creer_les_tables()
    creer_le_cinema()


@pytest.fixture
def essai(scene: Scene) -> Iterator[Adresses]:
    """Donne la base où la sauvegarde est remise, avec les mêmes tables que celle qui sert.

    Args:
        scene: L'application.

    Yields:
        Ses adresses.
    """
    adresses = Adresses(
        *(
            (url := make_url(adresse))
            .set(database=f"{url.database}__essai")
            .render_as_string(hide_password=False)
            for adresse in (scene.adresses.application, scene.adresses.proprietaire)
        )
    )
    vider(adresses)
    mettre_a_jour(adresses)
    jouer(scene.adresses, creer_tout)
    jouer(adresses, creer_tout)
    yield adresses
    vider(adresses)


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
def chef(scene: Scene, essai: Adresses, donnees: Path) -> Iterator[TestClient]:
    """Connecte une administratrice chez « acme ».

    Args:
        scene: L'application.
        essai: L'autre base. Elle crée les tables.
        donnees: Dossier de données de l'application.

    Yields:
        Son navigateur.
    """
    del essai
    scene.inscrire(CHEF, role=ADMINISTRATEUR, nom="Mariam")
    with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees) as visite:
        connecter(visite, CHEF)
        yield visite


def entre(
    de: str,
    vers: str,
    nom: str = "acme",
    une_fois_ferme: Callable[[], Awaitable[None]] | None = None,
) -> remise.Remise:
    """Copie un client d'une base à l'autre.

    Args:
        de: Adresse de celle qui a les lignes.
        vers: Adresse de celle qui les reçoit.
        nom: Le client.
        une_fois_ferme: Voir « remise.remettre ».

    Returns:
        Ce qui a été fait.
    """

    async def faire() -> remise.Remise:
        """Ouvre les deux bases et copie.

        Returns:
            Ce qui a été fait.
        """
        moteurs: list[AsyncEngine] = [migrer.ouvrir(adresse) for adresse in (vers, de)]
        try:
            return await remise.remettre(moteurs[0], moteurs[1], nom, DATE, une_fois_ferme)
        finally:
            for moteur in moteurs:
                await moteur.dispose()

    return asyncio.run(faire())


def sauvegarder(scene: Scene, essai: Adresses) -> None:
    """Met dans la base d'essai ce que la base qui sert contient maintenant.

    Args:
        scene: L'application.
        essai: La base d'essai.
    """
    executer(
        essai,
        "delete from kora.tenants",
        *(
            f"insert into kora.tenants (id, identifiant, nom) values ('{id}', '{nom}', '{nom}')"  # noqa: S608
            for nom, id in (("acme", scene.acme), ("globex", scene.globex))
        ),
    )
    for nom in ("acme", "globex"):
        entre(scene.adresses.proprietaire, essai.proprietaire, nom)
    # Une remise ne touche pas au journal d'audit, mais une vraie sauvegarde le garde.
    ouvrir = (
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        "alter table audit disable trigger user",
    )
    journal = en_transaction(
        scene.adresses,
        lambda c: [
            c.execute(sa.text(ouvrir[0])),
            *c.scalars(sa.text("select to_jsonb(a)::text from audit a")),
        ][1:],
    )

    def recopier(connexion: sa.Connection) -> None:
        """Écrit les lignes du journal telles quelles.

        Args:
            connexion: Connexion du compte propriétaire de la base d'essai.
        """
        for ordre in ouvrir:
            connexion.execute(sa.text(ordre))
        for ligne in journal:
            connexion.execute(
                sa.text(
                    "insert into audit select * from"
                    " jsonb_populate_record(null::audit, cast(:ligne as jsonb))"
                ),
                {"ligne": ligne},
            )
        connexion.execute(sa.text("alter table audit enable trigger user"))

    en_transaction(essai, recopier)


def remettre(scene: Scene, essai: Adresses, nom: str = "acme") -> remise.Remise:
    """Remet un client comme il était à la dernière sauvegarde.

    Args:
        scene: L'application.
        essai: La base d'essai.
        nom: Le client.

    Returns:
        Ce qui a été fait.
    """
    return entre(essai.proprietaire, scene.adresses.proprietaire, nom)


def chez(scene: Scene, client: UUID, *ordres: str) -> None:
    """Change la base chez un client, sans passer par l'application.

    Args:
        scene: L'application.
        client: Le client.
        *ordres: Ordres SQL.
    """
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{client}', true),"
        " set_config('kora.migration', 'oui', true), set_config('kora.corbeille', 'ouverte', true)",
        *ordres,
    )


FICHES = (
    f"select nom, service, version, ajoute_le, modifie_le, supprime_le from {PATIENTS} order by id"  # noqa: S608
)
NUMEROS = f"select numero, payeur, montant from {FACTURES} order by numero"  # noqa: S608


def test_un_client_revient_et_l_autre_ne_bouge_pas(
    scene: Scene, essai: Adresses, chef: TestClient
) -> None:
    fatou = inscrire(scene, "Fatou Diop", service="ORL")
    inscrire(scene, "Koffi\tYao\n« \\N »", service="")
    facturer(scene, "F-1", "Fatou Diop")
    facturer(scene, "G-1", "Awa Koné", client=scene.globex)
    joindre(scene, fatou, "ordonnance", "fatou.pdf", None)
    chez(scene, scene.acme, f"update {PATIENTS} set supprime_le = now() where nom like 'Koffi%'")  # noqa: S608
    fiches, numeros = lire(scene, FICHES), lire(scene, NUMEROS)
    sauvegarder(scene, essai)

    chez(
        scene,
        scene.acme,
        f"update {PATIENTS} set nom = 'Perdue', version = 9, modifie_le = now()",  # noqa: S608
        f"delete from {FACTURES}",  # noqa: S608
        f"delete from {PREFIXE}{PATIENTS}",  # noqa: S608
    )
    inscrire(scene, "Arrivée depuis")
    facturer(scene, "G-2", "Awa Koné", client=scene.globex)
    audit = lire(scene, "select id, source, nom, geste from audit order by id")

    fait = remettre(scene, essai)
    assert fait.lignes > 5
    assert fait.effacees == 0
    assert fait.administrateur
    assert lire(scene, FICHES) == fiches
    assert lire(scene, NUMEROS) == numeros
    assert lire(scene, f"select nom from {PREFIXE}{PATIENTS}") == [("fatou.pdf",)]  # noqa: S608
    chez_l_autre = lire(scene, "select numero from essai_factures order by 1", client=scene.globex)
    assert chez_l_autre == [("G-1",), ("G-2",)]
    # Le journal garde tout, et reçoit une seule ligne.
    apres = lire(scene, "select id, source, nom, geste from audit order by id")
    assert [ligne for ligne in apres if ligne[1] != remise.SOURCE] == audit
    assert lire(scene, "select fait, auteur from audit where source = 'serveur'") == [
        (f"Données remises comme le {DATE}", None)
    ]
    assert lire(scene, "select 1 from audit where source = 'serveur'", client=scene.globex) == []
    # Chacun se reconnecte, avec le même mot de passe.
    assert chef.get("/api/essai").status_code == 401
    connecter(chef, CHEF)
    assert noms(chercher(chef, "fatou diop")) == ["F-1", "Fatou Diop"]


def test_un_numero_donne_depuis_ne_resert_pas(scene: Scene, essai: Adresses) -> None:
    """La fiche 2026-0003 a disparu, mais son papier est peut-être chez le client."""
    for adresses in (scene.adresses, essai):
        jouer(adresses, creer_sans_numero, ajouter_le_numero())
    avant = numeroter_des_fiches(scene, 2)
    sauvegarder(scene, essai)
    perdu = numeroter_des_fiches(scene)[0]
    remettre(scene, essai)
    restes = lire(scene, f"select numero from {FICHES_NUMEROTEES} order by 1")  # noqa: S608
    assert restes == [(numero,) for numero in avant]
    assert numeroter_des_fiches(scene)[0] == f"{perdu[:-1]}4"


def test_un_numero_de_la_sauvegarde_ne_resert_pas(scene: Scene, essai: Adresses) -> None:
    """Toute la base est revenue à lundi, puis ce client à mardi : ses fiches sont en avance."""
    for adresses in (scene.adresses, essai):
        jouer(adresses, creer_sans_numero, ajouter_le_numero())
    mardi = numeroter_des_fiches(scene, 3)
    sauvegarder(scene, essai)
    chez(
        scene,
        scene.acme,
        f"delete from {FICHES_NUMEROTEES} where numero <> '{mardi[0]}'",  # noqa: S608
        "update compteurs set dernier = 1",
    )
    remettre(scene, essai)
    restes = lire(scene, f"select numero from {FICHES_NUMEROTEES} order by 1")  # noqa: S608
    assert restes == [(numero,) for numero in mardi]
    assert numeroter_des_fiches(scene)[0] == f"{mardi[0][:-1]}4"


def test_une_sauvegarde_d_avant_les_numeros_se_remet(scene: Scene, essai: Adresses) -> None:
    """La mise à jour y a numéroté trois fiches, et deux seulement dans la base qui sert."""
    for adresses in (scene.adresses, essai):
        jouer(adresses, creer_sans_numero)
    ajouter = f"insert into {FICHES_NUMEROTEES} (id, panne) values ('{{}}', 'Freins')"  # noqa: S608
    fiches = [uuid7() for _ in range(3)]
    chez(scene, scene.acme, *(ajouter.format(fiche) for fiche in fiches))
    sauvegarder(scene, essai)
    chez(scene, scene.acme, f"delete from {FICHES_NUMEROTEES} where id = '{fiches[0]}'")  # noqa: S608
    for adresses in (scene.adresses, essai):
        migrer_les_numeros(adresses, ajouter_le_numero())
    remettre(scene, essai)
    numeros = [n for (n,) in lire(scene, f"select numero from {FICHES_NUMEROTEES} order by 1")]  # noqa: S608
    assert [numero[-1] for numero in numeros] == ["1", "2", "3"]
    assert numeroter_des_fiches(scene)[0][-1] == "4"


def test_un_travail_deja_fait_depuis_attend_un_accord(scene: Scene, essai: Adresses) -> None:
    ajouter = (
        "insert into travaux (tenant_id, id, genre, donnees, etat, regulier, a_faire_le, essais,"
        " lance_le) select '{}', gen_random_uuid(), genre, '{{}}', 'attente', regulier, le, 0,"
        " now() from (values ('a.passe', false, now() - interval '1 hour'),"
        " ('a.venir', false, now() + interval '1 hour'),"
        " ('a.regulier', true, now() - interval '1 hour')) v (genre, regulier, le)"
    )
    for client in (scene.acme, scene.globex):
        chez(scene, client, ajouter.format(client))
    sauvegarder(scene, essai)
    chez(scene, scene.acme, "update travaux set etat = 'fini', fini_le = now()")

    remettre(scene, essai)
    lus = "select genre, etat, erreur is null from travaux order by genre"
    attendus = [
        ("a.passe", "retard", False),
        ("a.regulier", "attente", True),
        ("a.venir", "attente", True),
    ]
    assert lire(scene, lus) == attendus
    assert ("a.passe", "attente", True) in lire(scene, lus, client=scene.globex)


def test_des_tables_qui_se_citent_l_une_l_autre(scene: Scene, essai: Adresses) -> None:
    salle, balcon, seance = (f"0198c0de-0000-7000-8000-00000000000{n}" for n in (1, 2, 3))
    chez(
        scene,
        scene.acme,
        f"insert into {SALLES} (id, nom, dans) values"  # noqa: S608
        f" ('{balcon}', 'Balcon', '{salle}'), ('{salle}', 'Majestic', null)",
        f"insert into {SEANCES} (id, salle, prix) values ('{seance}', '{balcon}', 2500.50)",  # noqa: S608
        f"update {SALLES} set prochaine = '{seance}'",  # noqa: S608
    )
    salles = f"select id, nom, rang, dans, prochaine, majuscules from {SALLES} order by id"  # noqa: S608
    avant = lire(scene, salles)
    sauvegarder(scene, essai)
    chez(
        scene,
        scene.acme,
        f"update {SALLES} set prochaine = null, nom = 'Vide', dans = null",  # noqa: S608
        f"delete from {SEANCES}",  # noqa: S608
        f"delete from {SALLES} where nom = 'Vide' and id = '{balcon}'",  # noqa: S608
    )
    remettre(scene, essai)
    assert lire(scene, salles) == avant
    assert len(avant) == 2


def test_une_hierarchie_retournee_depuis_revient(scene: Scene, essai: Adresses) -> None:
    """La sauvegarde dit qu'Awa dépend de Koffi. Depuis, c'est l'inverse : aucun tour en chemin."""
    for adresses in (scene.adresses, essai):
        jouer(adresses, creer_les_agents, interdire_les_tours)
    awa, koffi, mariam = (f"0198c0de-0000-7000-8000-00000000001{n}" for n in (1, 2, 3))
    chez(
        scene,
        scene.acme,
        f"insert into {AGENTS} (id, nom, chef) values"  # noqa: S608
        f" ('{mariam}', 'Mariam', '{awa}'), ('{awa}', 'Awa', '{koffi}'),"
        f" ('{koffi}', 'Koffi', null)",
    )
    lus = f"select id, nom, chef from {AGENTS} order by id"  # noqa: S608
    avant = lire(scene, lus)
    sauvegarder(scene, essai)
    chez(
        scene,
        scene.acme,
        f"update {AGENTS} set chef = null where id = '{awa}'",  # noqa: S608
        f"update {AGENTS} set chef = '{mariam}' where id = '{koffi}'",  # noqa: S608
    )
    remettre(scene, essai)
    assert lire(scene, lus) == avant
    assert len(avant) == 3


def test_les_lignes_d_un_element_reviennent_meme_de_la_corbeille(
    scene: Scene, essai: Adresses
) -> None:
    def creer() -> None:
        """Crée les visites d'un patient, une table de lignes."""
        creer_les_lignes("essai_visites", sa.Column("motif", sa.Text), de=PATIENTS)

    for adresses in (scene.adresses, essai):
        jouer(adresses, creer)
    for rang, nom in enumerate(("Fatou Diop", "Issa Koné")):
        chez(
            scene,
            scene.acme,
            "insert into essai_visites (id, element_id, rang, motif)"  # noqa: S608
            f" values ('{uuid7()}', '{inscrire(scene, nom)}', {rang}, 'Contrôle de {nom}')",
        )
    lignes = "select id, element_id, rang, motif from essai_visites order by id"
    avant = lire(scene, lignes)
    # Les visites d'un patient supprimé se cachent avec lui : la remise doit pourtant les prendre.
    jete = f"update {PATIENTS} set supprime_le = now() where nom = 'Issa Koné'"  # noqa: S608
    chez(scene, scene.acme, jete)
    sauvegarder(scene, essai)
    chez(scene, scene.acme, "update essai_visites set motif = 'Perdu'")
    remettre(scene, essai)
    assert lire(scene, lignes) == avant
    assert len(avant) == 2


def test_une_personne_effacee_depuis_ne_revient_pas(
    scene: Scene, essai: Adresses, chef: TestClient
) -> None:
    fatou = inscrire(scene, "Fatou Diop", telephone="07 08", service="ORL")
    inscrire(scene, "Koffi Yao")
    sauvegarder(scene, essai)
    assert effacer(chef, (PATIENTS, fatou)).status_code == 200
    liste = "select id, source, element_id from kora.effacements"
    avant = en_transaction(scene.adresses, lambda c: c.execute(sa.text(liste)).all())

    assert remettre(scene, essai).effacees == 1
    fiches = f"select nom, telephone, service from {PATIENTS} order by nom"  # noqa: S608
    assert lire(scene, fiches) == [("Effacé", None, "ORL"), ("Koffi Yao", None, None)]
    assert en_transaction(scene.adresses, lambda c: c.execute(sa.text(liste)).all()) == avant
    # La même sauvegarde sert encore : elle a déjà cet effacement.
    assert remettre(scene, essai).effacees == 0


def test_qui_est_parti_ne_retrouve_pas_son_acces(scene: Scene, essai: Adresses) -> None:
    for email in ("koffi@exemple.ci", "awa@exemple.ci"):
        scene.inscrire(email)
    scene.faire(lambda base: _changer_de_version(base, scene.acme))
    sauvegarder(scene, essai)
    scene.inscrire("arrive-depuis@exemple.ci")
    activer(scene, "koffi", actif=False)
    activer(scene, "awa", actif=False)
    activer(scene, "awa", actif=True)
    version = "select version from versions_des_droits"
    [(avant,)] = lire(scene, version)
    # Personne ne peut plus régler les droits de ce client : la commande le dira.
    assert not remettre(scene, essai).administrateur
    assert lire(scene, "select email, actif from comptes order by email") == [
        ("awa@exemple.ci", True),
        ("koffi@exemple.ci", False),
    ]
    # L'application relit les droits : ceux qu'elle a en mémoire sont d'avant.
    [(apres,)] = lire(scene, version)
    assert apres > avant


def activer(scene: Scene, prenom: str, *, actif: bool) -> None:
    """Désactive ou réactive un compte comme une personne : le journal d'audit le dit.

    Args:
        scene: L'application.
        prenom: Son prénom, en minuscules.
        actif: Faux pour désactiver.
    """
    executer(
        scene.adresses,
        f"select set_config('kora.tenant', '{scene.acme}', true)",
        f"update comptes set actif = {actif} where email = '{prenom}@exemple.ci'",  # noqa: S608
    )


def test_defaire_une_remise_rend_aussi_les_acces(scene: Scene, essai: Adresses) -> None:
    scene.inscrire("koffi@exemple.ci", role=ADMINISTRATEUR)
    activer(scene, "koffi", actif=False)
    activer(scene, "koffi", actif=True)
    # La sauvegarde faite juste avant la première remise.
    sauvegarder(scene, essai)
    # Cette remise le rend comme il était alors, désactivé. Personne ne l'a voulu depuis.
    chez(scene, scene.acme, "update comptes set actif = false")
    assert remettre(scene, essai).administrateur
    assert lire(scene, "select actif from comptes") == [(True,)]


async def _changer_de_version(base: Base, client: UUID) -> None:
    """Fait avancer le numéro des droits d'un client.

    Args:
        base: La base ouverte.
        client: Le client.
    """
    async with base.session(client) as session:
        await changer_de_version(session)


@contextmanager
def ferme(adresses: Adresses, client: UUID) -> Generator[None]:
    """Ferme un client comme le fait une remise en cours.

    Args:
        adresses: Adresses de la base.
        client: Le client.

    Yields:
        Rien. Il est rouvert à la fin du bloc.
    """
    boucle = asyncio.new_event_loop()
    moteur = migrer.ouvrir(adresses.proprietaire)
    connexion = boucle.run_until_complete(moteur.connect().start())
    try:
        boucle.run_until_complete(
            connexion.execute(
                sa.text("select pg_advisory_xact_lock(:f, :c)"),
                {"f": FERMETURE, "c": cle_de_fermeture(client)},
            )
        )
        yield
    finally:
        boucle.run_until_complete(connexion.close())
        boucle.run_until_complete(moteur.dispose())
        boucle.close()


def test_le_client_est_ferme_pendant_ce_temps(scene: Scene, chef: TestClient) -> None:
    async def compter(base: Base, client: UUID) -> int:
        """Travaille chez un client, hors de toute demande.

        Args:
            base: La base ouverte.
            client: Le client.

        Returns:
            Le nombre de ses comptes.
        """
        async with base.session(client) as session:
            return await session.scalar(sa.text("select count(*) from comptes")) or 0

    with ferme(scene.adresses, scene.acme):
        reponse = chef.get("/api/essai")
        assert (reponse.status_code, reponse.json()["status"]) == (503, 503)
        assert "retry-after" in reponse.headers
        with pytest.raises(ClientFermeError):
            scene.faire(lambda base: compter(base, scene.acme))
        # Le journal d'audit ne change pas : il se contrôle quand même.
        ordre = ["verifier", f"--client={scene.acme}", f"--client={scene.globex}"]
        vu = asyncio.run(lire_le_journal(ordre, {"KORA_BASE": scene.adresses.application}))
        assert len(json.loads(vu)["clients"]) == 2
        # Une séance se vend toujours à côté.
        assert scene.faire(lambda base: compter(base, scene.globex)) == 0
    assert chef.get("/api/essai").status_code == 200
    assert issubclass(ClientFermeError, BaseIndisponibleError)


def test_l_application_qui_demarre_pendant_une_remise_sert_les_autres(
    scene: Scene,
    essai: Adresses,
    chef: TestClient,
    donnees: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del essai
    monkeypatch.setattr(connexion, "PAUSE", 0.5)
    fatou = inscrire(scene, "Fatou Diop")
    effacer(chef, (PATIENTS, fatou))
    # Une base restaurée : elle a oublié cet effacement, que l'application doit refaire d'abord.
    revenir_en_arriere(scene, fatou)

    async def compter(client: UUID) -> int:
        """Travaille chez un client avec l'application ouverte.

        Args:
            client: Le client.

        Returns:
            Le nombre de ses comptes.
        """
        async with scene.api.state.base.session(client) as session:
            return await session.scalar(sa.text("select count(*) from comptes")) or 0

    with ExitStack() as verrou:
        verrou.enter_context(ferme(scene.adresses, scene.acme))
        with scene.ouvrir(modules=(MODULE,), developpement=True, donnees=donnees) as visite:
            assert visite.portal is not None
            assert visite.portal.call(compter, scene.globex) == 0
            with pytest.raises(ClientFermeError):
                visite.portal.call(compter, scene.acme)
            verrou.close()
            # Rouvert, il n'est servi qu'une fois Fatou effacée de nouveau.
            fin = time.monotonic() + 15
            while time.monotonic() < fin:
                with suppress(ClientFermeError):
                    assert visite.portal.call(compter, scene.acme) == 1
                    break
                time.sleep(0.05)
            assert lire(scene, f"select nom from {PATIENTS}") == [("Effacé",)]  # noqa: S608


def test_un_client_ferme_juste_apres_un_effacement(
    scene: Scene, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    joindre(scene, fatou, "ordonnance", "fatou.pdf", b"%PDF")
    with ExitStack() as pile:

        def inscrire_et_fermer(*_: object) -> None:
            """Ferme le client entre l'effacement validé et la suppression des fichiers.

            Args:
                *_: Ce que la route demande.
            """
            pile.enter_context(ferme(scene.adresses, scene.acme))

        monkeypatch.setattr(effacement, "inscrire", inscrire_et_fermer)
        reponse = effacer(chef, (PATIENTS, fatou))
    assert (reponse.status_code, reponse.json()["fichiers_restants"]) == (200, 1)
    assert lire(scene, f"select nom from {PATIENTS}") == [("Effacé",)]  # noqa: S608


def test_un_travail_en_cours_finit_d_abord(
    scene: Scene, essai: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    sauvegarder(scene, essai)
    monkeypatch.setattr(remise, "_ATTENTE", "200ms")

    async def travailler(base: Base) -> None:
        """Lance une remise au milieu d'un travail qui n'a encore fait que lire.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(sa.text("select 1"))
            with pytest.raises(remise.RefusError, match="encore en cours"):
                await asyncio.to_thread(remettre, scene, essai)
            # Il finit normalement.
            await session.execute(sa.text("select count(*) from comptes"))

    scene.faire(travailler)
    remettre(scene, essai)


def test_la_sauvegarde_d_avant_a_tout_et_rien_ne_s_ajoute_apres(
    scene: Scene, essai: Adresses
) -> None:
    facturer(scene, "F-1", "Fatou Diop")
    sauvegarder(scene, essai)
    facturer(scene, "F-2", "Koffi Yao")
    vus: list[str] = []

    async def garder() -> None:
        """Lit la base comme le ferait la sauvegarde, et essaie d'y saisir."""
        moteur = migrer.ouvrir(scene.adresses.proprietaire)
        async with moteur.begin() as connexion:
            await connexion.execute(
                sa.text(f"select set_config('kora.tenant', '{scene.acme}', true)")
            )
            vus.extend(await connexion.scalars(sa.text(f"select numero from {FACTURES}")))  # noqa: S608
        await moteur.dispose()
        with pytest.raises(ClientFermeError):
            await asyncio.to_thread(facturer, scene, "F-3", "Awa Koné")

    entre(essai.proprietaire, scene.adresses.proprietaire, une_fois_ferme=garder)
    assert sorted(vus) == ["F-1", "F-2"]
    assert [numero for numero, *_ in lire(scene, NUMEROS)] == ["F-1"]

    async def echouer() -> None:
        """Joue une sauvegarde impossible.

        Raises:
            OSError: Toujours.
        """
        raise OSError("disque plein")

    facturer(scene, "F-4", "Koffi Yao")
    with pytest.raises(OSError, match="disque plein"):
        entre(essai.proprietaire, scene.adresses.proprietaire, une_fois_ferme=echouer)
    assert [numero for numero, *_ in lire(scene, NUMEROS)] == ["F-1", "F-4"]


def test_les_circuits_reviennent_tels_quels(
    scene: Scene, essai: Adresses, horloge: Horloge
) -> None:
    jouer(essai, poser)
    with ouvrir_la_clinique(scene.adresses, scene, horloge) as c:
        c.regler()
        validee, refusee, attend = c.saisir(montant=250_000), c.saisir(), c.saisir(montant=300_000)
        demande = c.envoyer("koffi", validee).json()["id"]
        for numero, qui in enumerate(("awa", "mariam"), start=1):
            assert c.decider(qui, demande, numero=numero).status_code == 200
        reprise = c.envoyer("koffi", refusee).json()["id"]
        assert c["koffi"].post(f"{DEMANDES}/{reprise}/reprise").status_code == 200
        c.decider("awa", c.envoyer("koffi", refusee).json()["id"], "refuse", motif="Trop cher")
        chez(scene, scene.acme, f"update {DEPENSES} set supprime_le = now() where id = '{refusee}'")  # noqa: S608
        en_cours = c.envoyer("koffi", attend).json()["id"]
        c.decider("awa", en_cours)
        requetes = [
            f"select t::text from {table} t order by id"  # noqa: S608
            for table in (
                DEPENSES,
                "circuits_de_validation",
                "demandes_de_validation",
                "decisions_de_validation",
            )
        ]
        avant = [lire(scene, requete) for requete in requetes]
        sauvegarder(scene, essai)
        assert c.decider("mariam", en_cours, numero=2).json()["etat"] == "validee"
        c.envoyer("koffi", c.saisir())

        remettre(scene, essai)
        assert [lire(scene, requete) for requete in requetes] == avant
        # La demande reprend où elle en était.
        assert connecter(c["koffi"], "koffi@acme.ci").status_code == 200
        [vue] = c.visite.get(f"/api/validation/elements/{DEPENSES}/{attend}").json()["demandes"]
        assert (vue["etat"], vue["etape"]) == ("a_valider", 2)


def test_un_fichier_a_supprimer_le_reste(
    scene: Scene, essai: Adresses, chef: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    sauvegarder(scene, essai)
    joindre(scene, fatou, "ordonnance", "fatou.pdf", b"%PDF")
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
        assert effacer(chef, (PATIENTS, fatou)).json()["fichiers_restants"] == 1
    remettre(scene, essai)
    assert lire(scene, "select nom from fichiers_joints") == [("fatou.pdf",)]
    with ferme(scene.adresses, scene.acme):
        assert scene.faire(lambda base: Restes(base, rangement).passer()) == 0
    assert scene.faire(lambda base: Restes(base, rangement).passer()) == 1
    assert lire(scene, "select nom from fichiers_joints") == []


@pytest.mark.parametrize(
    ("ordre", "raison"),
    [
        ("delete from kora.tenants where identifiant = 'acme'", "n'existait pas encore"),
        (f"alter table {FACTURES} add column remise text", f"mêmes colonnes : {FACTURES}"),
        ("update kora.alembic_version set version_num = '0001'", "attend une mise à jour"),
    ],
    ids=["client absent", "autres colonnes", "version ancienne"],
)
def test_une_sauvegarde_qui_ne_va_pas(
    scene: Scene, essai: Adresses, chef: TestClient, ordre: str, raison: str
) -> None:
    facturer(scene, "F-1", "Fatou Diop")
    executer(
        essai,
        "insert into kora.tenants (id, identifiant, nom)"  # noqa: S608
        f" values ('{scene.acme}', 'acme', 'acme')",
        ordre,
    )
    with pytest.raises(remise.RefusError, match=raison):
        remettre(scene, essai)
    assert lire(scene, NUMEROS) != []
    assert chef.get("/api/essai").status_code == 200


REFUSER = """
    create function public.essai_refuser() returns trigger language plpgsql as
    $$ begin {geste}; end $$
"""


@pytest.mark.parametrize(
    ("geste", "raison"),
    [
        ("raise exception 'non'", "non"),
        ("return null", "garde 0 lignes sur 1"),
        ("new.payeur := 'Autre'; return new", "change les lignes"),
    ],
    ids=["erreur", "ligne perdue en silence", "ligne changée en silence"],
)
def test_un_echec_ne_change_rien(scene: Scene, essai: Adresses, geste: str, raison: str) -> None:
    facturer(scene, "F-1", "Fatou Diop")
    sauvegarder(scene, essai)
    facturer(scene, "F-2", "Fatou Diop")
    executer(
        scene.adresses,
        REFUSER.format(geste=geste),
        f"create trigger refuser before insert on {FACTURES}"
        " for each row execute function public.essai_refuser()",
    )
    with pytest.raises(Exception, match=raison):
        remettre(scene, essai)
    assert [numero for numero, *_ in lire(scene, NUMEROS)] == ["F-1", "F-2"]
    assert lire(scene, "select 1 from audit where source = 'serveur'") == []


def test_un_effacement_impossible_arrete_tout(
    scene: Scene, essai: Adresses, chef: TestClient
) -> None:
    fatou = inscrire(scene, "Fatou Diop")
    sauvegarder(scene, essai)
    effacer(chef, (PATIENTS, fatou))
    executer(essai, f"alter table {PATIENTS} add check (nom not like 'Effac%')")
    with pytest.raises(remise.RefusError, match="reviendrait"):
        remettre(scene, essai)


def test_la_commande(
    scene: Scene,
    essai: Adresses,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    facturer(scene, "F-1", "Fatou Diop")
    sauvegarder(scene, essai)
    chez(scene, scene.acme, f"delete from {FACTURES}")  # noqa: S608
    environnement = {
        "KORA_BASE_PROPRIETAIRE": scene.adresses.proprietaire,
        "KORA_BASE_ESSAI": essai.proprietaire,
    }
    # Celui qui l'a lancée s'est arrêté : rien ne se fait sans sa réponse.
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(SystemExit, match="abandonnée\nRien n'a changé"):
        asyncio.run(commande(["remettre", "acme", DATE], environnement))
    assert lire(scene, NUMEROS) == []
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    capsys.readouterr()
    reponse = json.loads(asyncio.run(commande(["remettre", "acme", DATE], environnement)))
    assert json.loads(capsys.readouterr().out) == {"ferme": True}
    assert not reponse["administrateur"]
    assert reponse["effacees"] == 0
    assert reponse["lignes"] >= 1
    assert len(lire(scene, NUMEROS)) == 1

    for arguments, reglages, raison in (
        (["remettre", "inconnu", DATE], environnement, "aucun client « inconnu »"),
        (["remettre", "acme", DATE], environnement | {"KORA_BASE_ESSAI": ""}, "n'est pas réglé"),
        (
            ["remettre", "acme", DATE],
            environnement | {"KORA_BASE_ESSAI": "postgresql://x:x@127.0.0.1:1/x"},
            "PostgreSQL ne répond pas",
        ),
        (["remettre", "acme"], environnement, "python -m app.base"),
    ):
        with pytest.raises(SystemExit, match=raison) as arret:
            asyncio.run(commande(arguments, reglages))
        # Le wrapper reconnaît ainsi une application trop ancienne pour cet ordre.
        assert str(arret.value).startswith("✗") == (len(arguments) == 3)


def test_une_connexion_coupee_ne_promet_rien(
    scene: Scene, essai: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def couper(*_: object) -> None:
        """Joue un arrêt de PostgreSQL.

        Args:
            *_: Ce que la commande demande.

        Raises:
            ConnectionResetError: Toujours.
        """
        raise ConnectionResetError

    monkeypatch.setattr(remise, "remettre", couper)
    environnement = {
        "KORA_BASE_PROPRIETAIRE": scene.adresses.proprietaire,
        "KORA_BASE_ESSAI": essai.proprietaire,
    }
    with pytest.raises(SystemExit, match="elle avait fini") as arret:
        asyncio.run(commande(["remettre", "acme", DATE], environnement))
    assert "Rien n'a changé" not in str(arret.value)


def test_la_commande_montre_l_erreur(
    scene: Scene, essai: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    sauvegarder(scene, essai)
    executer(essai, "drop table kora.effacements cascade")
    environnement = {
        "KORA_BASE_PROPRIETAIRE": scene.adresses.proprietaire,
        "KORA_BASE_ESSAI": essai.proprietaire,
        "KORA_TRACE": "1",
    }
    with pytest.raises(SystemExit, match="Rien n'a changé"):
        asyncio.run(commande(["remettre", "acme", DATE], environnement))
