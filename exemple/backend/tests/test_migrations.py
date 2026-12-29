"""Migrations, sur un vrai PostgreSQL : rien n'est perdu, rien n'est mal séparé."""

import asyncio
import json
import py_compile
import shutil
from collections.abc import Callable
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app import horloge
from app.base import isolation, migrer
from app.base.__main__ import executer as commande
from app.base.isolation import IsolationIncompleteError
from tests.donnees import (
    Adresses,
    creer_client,
    creer_factures,
    en_proprietaire,
    en_transaction,
    executer,
)

ENTETE = '''"""{titre}."""

import sqlalchemy as sa
from alembic import op

from app.base.tables import creer_table_du_client

revision = "{version}"
down_revision = "{precedente}"


def upgrade() -> None:
{montee}


def downgrade() -> None:
{descente}
'''


@pytest.fixture
def ajouter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str, str], str]:
    """Donne de quoi ajouter une migration, sans toucher à celles du projet.

    Args:
        tmp_path: Dossier temporaire du test, qui reçoit une copie des migrations.
        monkeypatch: Outil de pytest, qui remet le vrai dossier à la fin.

    Returns:
        Une fonction qui prend le corps de la montée puis celui de la descente, et
        rend la version ajoutée.
    """
    dossier = tmp_path / "migrations"
    shutil.copytree(migrer.DOSSIER, dossier, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(migrer, "DOSSIER", dossier)
    # Une erreur est située dans le projet : ici, dans cette copie.
    monkeypatch.setattr("app.base.__main__.RACINE", tmp_path)

    def ajout(montee: str, descente: str = "pass") -> str:
        """Écrit une migration à la suite des autres.

        Args:
            montee: Corps de « upgrade ».
            descente: Corps de « downgrade ».

        Returns:
            La version de la nouvelle migration.
        """
        precedente = migrer.liste()[-1].version
        version = f"essai{len(migrer.liste())}"
        (dossier / "versions" / f"{version}.py").write_text(
            ENTETE.format(
                titre="Migration d'essai",
                version=version,
                precedente=precedente,
                montee="    " + montee,
                descente="    " + descente,
            ),
            encoding="utf-8",
        )
        return version

    return ajout


def tables(adresses: Adresses) -> dict[str, int]:
    """Compte ce que la base contient.

    Args:
        adresses: Adresses de la base de test.

    Returns:
        Le nombre d'objets dans chacun des deux schémas de l'application.
    """
    return en_transaction(
        adresses,
        lambda c: {
            schema: c.scalar(
                sa.text("""select count(*) from pg_class c join pg_namespace n
                           on n.oid = c.relnamespace where n.nspname = :s"""),
                {"s": schema},
            )
            or 0
            for schema in ("public", "kora")
        },
    )


def test_une_migration_supprimee_ne_compte_plus(
    ajouter: Callable[[str, str], str],
) -> None:
    connues = migrer.liste()
    version = ajouter("pass", "pass")
    assert migrer.liste()[-1].version == version

    # Python garde sa forme compilée dans __pycache__.
    fichier = migrer.DOSSIER / "versions" / f"{version}.py"
    assert list(fichier.parent.glob(f"__pycache__/{version}.*"))
    fichier.unlink()

    assert migrer.liste() == connues


def test_sans_code_source_les_migrations_compilees_suffisent(
    ajouter: Callable[[str, str], str],
) -> None:
    ajouter("pass", "pass")
    connues = migrer.liste()

    # Comme « kora build » : la forme compilée prend la place du code.
    for fichier in (migrer.DOSSIER / "versions").glob("*.py"):
        py_compile.compile(str(fichier), cfile=str(fichier.with_suffix(".pyc")))
        fichier.unlink()
    shutil.rmtree(migrer.DOSSIER / "versions" / "__pycache__")

    assert migrer.liste() == connues


def test_monte_descend_et_remonte(base_vide: Adresses) -> None:
    derniere = migrer.liste()[-1].version

    assert en_proprietaire(base_vide, migrer.version) is None
    assert en_proprietaire(base_vide, migrer.en_attente) == migrer.liste()
    en_proprietaire(base_vide, migrer.monter)
    montee = tables(base_vide)
    assert en_proprietaire(base_vide, migrer.version) == derniere
    assert en_proprietaire(base_vide, migrer.en_attente) == []

    # Chaque migration se défait, une par une, puis se refait à l'identique.
    for migration in reversed([migrer.VIDE, *(m.version for m in migrer.liste()[:-1])]):
        en_proprietaire(base_vide, lambda moteur, cible=migration: migrer.descendre(moteur, cible))
    assert en_proprietaire(base_vide, migrer.version) is None
    assert tables(base_vide)["public"] == 0
    en_proprietaire(base_vide, migrer.monter)
    assert tables(base_vide) == montee


def test_corriger_des_donnees_atteint_tous_les_clients(
    base_a_jour: Adresses, ajouter: Callable[[str, str], str]
) -> None:
    creer_factures(base_a_jour)
    for nom in ("acme", "globex"):
        client = creer_client(base_a_jour, nom)
        executer(
            base_a_jour,
            f"select set_config('kora.tenant', '{client}', true)",
            "insert into factures_de_test (id, numero, montant) values (gen_random_uuid(), 'a', 1)",
        )
    ajouter('op.execute("update factures_de_test set numero = upper(numero)")', "pass")

    en_proprietaire(base_a_jour, migrer.monter)

    executer(base_a_jour, "alter table factures_de_test no force row level security")
    numeros = en_transaction(
        base_a_jour, lambda c: c.scalars(sa.text("select numero from factures_de_test")).all()
    )
    assert numeros == ["A", "A"]


def test_corriger_des_donnees_garde_l_auteur_et_la_date(
    base_a_jour: Adresses, ajouter: Callable[[str, str], str]
) -> None:
    client = creer_client(base_a_jour, "acme")
    ajouter(
        "from app.base.tables import suivre_les_changements\n\n"
        '    creer_table_du_client("fiches_de_test", sa.Column("nom", sa.Text))\n'
        '    suivre_les_changements("fiches_de_test")',
        "pass",
    )
    en_proprietaire(base_a_jour, migrer.monter)
    executer(
        base_a_jour,
        f"select set_config('kora.tenant', '{client}', true)",
        "insert into fiches_de_test (id, nom) values (gen_random_uuid(), 'a')",
    )
    ajouter('op.execute("update fiches_de_test set nom = upper(nom)")', "pass")

    en_proprietaire(base_a_jour, migrer.monter)

    executer(base_a_jour, "alter table fiches_de_test no force row level security")
    lues = en_transaction(
        base_a_jour,
        lambda c: c.execute(sa.text("select nom, modifie_le from fiches_de_test")).all(),
    )
    assert [tuple(lue) for lue in lues] == [("A", None)]


def test_une_cle_etrangere_non_respectee_arrete_la_migration(
    base_a_jour: Adresses, ajouter: Callable[[str, str], str]
) -> None:
    creer_factures(base_a_jour)
    client = creer_client(base_a_jour, "acme")
    executer(
        base_a_jour,
        f"select set_config('kora.tenant', '{client}', true)",
        "insert into factures_de_test (id, numero, montant) values (gen_random_uuid(), 'a', 1)",
    )
    ajouter(
        'op.create_table("devises", sa.Column("numero", sa.Text, primary_key=True), schema="kora")'
        '\n    op.create_foreign_key("fk", "factures_de_test", "devises", ["numero"], ["numero"],'
        ' referent_schema="kora")',
        "pass",
    )
    avant = tables(base_a_jour)

    with pytest.raises(IntegrityError):
        en_proprietaire(base_a_jour, migrer.monter)

    # Rien de cette migration ne reste, et la règle s'impose toujours.
    assert tables(base_a_jour) == avant
    assert en_transaction(base_a_jour, isolation.manques_des_tables) == []


@pytest.mark.parametrize(
    ("montee", "manque"),
    [
        ('op.create_table("libre", sa.Column("id", sa.Uuid))', "public.libre n'a pas de colonne"),
        (
            'op.create_table("libre", sa.Column("tenant_id", sa.Uuid, nullable=False))',
            "public.libre n'a pas de sécurité par ligne",
        ),
        (
            'creer_table_du_client("t"); op.execute("drop policy client on t")',
            "public.t n'a aucune règle",
        ),
        (
            'creer_table_du_client("t"); op.execute("create policy tous on t using (true)")',
            "public.t a une règle qui n'est pas celle de Kora",
        ),
        (
            'creer_table_du_client("t"); op.execute("alter policy client on t with check (true)")',
            "public.t a une règle qui n'est pas celle de Kora",
        ),
        (
            'creer_table_du_client("t"); '
            'op.execute("create materialized view v as select * from t")',
            "vue matérialisée public.v",
        ),
    ],
)
def test_une_table_mal_separee_arrete_la_migration(
    base_a_jour: Adresses, ajouter: Callable[[str, str], str], montee: str, manque: str
) -> None:
    ajouter(montee, "pass")
    avant = tables(base_a_jour)

    with pytest.raises(IsolationIncompleteError, match=manque):
        en_proprietaire(base_a_jour, migrer.monter)

    assert tables(base_a_jour) == avant


def test_force_retire_a_la_main_est_vu(base_a_jour: Adresses) -> None:
    creer_factures(base_a_jour)
    executer(base_a_jour, "alter table factures_de_test no force row level security")

    assert en_transaction(base_a_jour, isolation.manques_des_tables) == [
        "la table public.factures_de_test n'impose pas la règle à son propriétaire (FORCE)"
    ]


def lancer(adresse: str, *arguments: str) -> str:
    """Joue « python -m app.base ».

    Args:
        adresse: Adresse du compte propriétaire.
        *arguments: Arguments de la commande.

    Returns:
        Le texte montré.
    """
    return asyncio.run(commande(list(arguments), {"KORA_BASE_PROPRIETAIRE": adresse}))


@pytest.mark.parametrize(
    ("fuseau", "attendu"), [("Pacific/Auckland", "Pacific/Auckland"), ("", "Africa/Abidjan")]
)
def test_les_migrations_connaissent_le_fuseau_du_lieu(
    base_vide: Adresses, monkeypatch: pytest.MonkeyPatch, fuseau: str, attendu: str
) -> None:
    """Une fiche du 1er janvier à 8 h, en Nouvelle-Zélande, est de la nouvelle année."""
    monkeypatch.setattr("app.horloge._lieu", ZoneInfo("Europe/Paris"))
    reglages = {"KORA_BASE_PROPRIETAIRE": base_vide.proprietaire, "KORA_FUSEAU": fuseau}
    asyncio.run(commande(["etat"], reglages))
    assert horloge.lieu() == attendu


def test_un_fuseau_faux_arrete_la_commande(base_vide: Adresses) -> None:
    reglages = {"KORA_BASE_PROPRIETAIRE": base_vide.proprietaire, "KORA_FUSEAU": "Garage"}
    with pytest.raises(SystemExit, match="KORA_FUSEAU vaut « Garage »"):
        asyncio.run(commande(["etat"], reglages))


def test_la_commande_dit_ce_qu_elle_fait(base_vide: Adresses) -> None:
    adresse = base_vide.proprietaire
    premiere = "  0001  Clients de l'application"

    assert lancer(adresse, "etat").startswith(f"À appliquer :\n{premiere}")
    assert lancer(adresse, "monter").startswith(f"Base mise à jour :\n{premiere}")
    assert lancer(adresse, "monter") == "La base est à jour."
    assert lancer(adresse, "etat") == "La base est à jour."
    assert lancer(adresse, "descendre", "base") == "La base est revenue à la version base."


def test_l_etat_se_lit_par_un_programme(base_vide: Adresses) -> None:
    adresse = base_vide.proprietaire

    vide = json.loads(lancer(adresse, "etat", "--json"))
    assert vide["version"] is None
    assert vide["en_attente"][0]["version"] == "0001"
    assert vide["en_attente"][0]["titre"].startswith("Clients de l'application")

    lancer(adresse, "monter")
    assert json.loads(lancer(adresse, "etat", "--json")) == {
        "version": vide["en_attente"][-1]["version"],
        "en_attente": [],
    }


def manques(adresse: str) -> list[str]:
    """Joue « python -m app.base controler --json ».

    Args:
        adresse: Adresse du compte à juger.

    Returns:
        Les défauts trouvés.
    """
    reponse = asyncio.run(commande(["controler", "--json"], {"KORA_BASE": adresse}))
    return json.loads(reponse)["manques"]


def test_la_separation_se_controle_sans_rien_changer(base_a_jour: Adresses) -> None:
    creer_factures(base_a_jour)
    assert manques(base_a_jour.application) == []

    executer(base_a_jour, "alter table factures_de_test no force row level security")
    assert manques(base_a_jour.application) == [
        "la table public.factures_de_test n'impose pas la règle à son propriétaire (FORCE)"
    ]
    executer(base_a_jour, "alter table factures_de_test disable row level security")
    assert manques(base_a_jour.application) == [
        "la table public.factures_de_test n'a pas de sécurité par ligne (RLS)"
    ]
    # Le propriétaire a trop de pouvoirs pour servir l'application.
    assert "possède des tables" in manques(base_a_jour.proprietaire)[0]


def test_un_controle_impossible_ne_passe_pas_pour_juste() -> None:
    with pytest.raises(SystemExit, match="KORA_BASE"):
        manques("")
    with pytest.raises(SystemExit, match="refuse le compte de l'application"):
        manques("postgresql://compte:secret@127.0.0.1:1/base")


@pytest.mark.parametrize(
    ("montee", "cause"),
    [
        ('op.execute("select * from absente")', 'relation "absente" does not exist'),
        ("sa.absente", "module 'sqlalchemy' has no attribute 'absente'"),
        ('open("modele.csv")', "modele.csv"),
    ],
    ids=["SQL", "code", "fichier"],
)
def test_la_commande_explique_une_migration_fautive(
    base_a_jour: Adresses, ajouter: Callable[[str, str], str], montee: str, cause: str
) -> None:
    version = ajouter(montee, "pass")

    with pytest.raises(SystemExit) as fin:
        lancer(base_a_jour.proprietaire, "monter")

    message = str(fin.value)
    assert "✗ Une migration échoue" in message
    assert cause in message
    assert f"{version}.py" in message
    assert message.endswith("La base n'a pas changé.")
    assert len(message.splitlines()) < 12


def test_la_commande_refuse_une_base_plus_recente_que_le_code(base_a_jour: Adresses) -> None:
    adresse = base_a_jour.proprietaire

    executer(base_a_jour, "update kora.alembic_version set version_num = '9999'")
    with pytest.raises(SystemExit, match="9999, que ce code ne connaît pas"):
        lancer(adresse, "monter")


def test_la_commande_sans_base_dit_quoi_faire() -> None:
    with pytest.raises(SystemExit, match="kora dev"):
        lancer("", "monter")
    with pytest.raises(SystemExit, match="PostgreSQL ne répond pas"):
        lancer("postgresql://compte:secret@127.0.0.1:1/base", "etat")
    with pytest.raises(SystemExit, match=r"python -m app\.base etat"):
        lancer("postgresql://compte:secret@127.0.0.1:1/base", "inconnue")


COMPTE = """
    insert into comptes (id, email, nom, role, dernier_pas, actif, cree_le)
    values (gen_random_uuid(), 'awa@exemple.ci', '', 'membre', 0, true, now())
"""
SANS_ROLE = COMPTE.replace("role, ", "").replace("'membre', ", "")


PLUSIEURS = """
    select coalesce(r.role, x.nom) from comptes c join roles_des_comptes r on r.compte_id = c.id
    left join roles x on x.id = r.role_id order by c.email, r.id
"""
UN_SEUL = "select coalesce(c.role, x.nom) from comptes c left join roles x on x.id = c.role_id"


def noms_des_roles(adresses: Adresses, client: UUID, requete: str) -> list[str]:
    """Lit les rôles des comptes d'un client.

    Args:
        adresses: Adresses de la base de test.
        client: Le client.
        requete: PLUSIEURS, ou UN_SEUL avant la migration 0006.

    Returns:
        La clé des rôles fournis, et le nom des autres.
    """

    def lire(connexion: sa.Connection) -> list[str]:
        """Lit les rôles.

        Args:
            connexion: Connexion du compte propriétaire.

        Returns:
            Les rôles.
        """
        connexion.execute(sa.text(f"select set_config('kora.tenant', '{client}', true)"))
        return list(connexion.scalars(sa.text(requete)))

    return en_transaction(adresses, lire)


def test_les_comptes_gardent_leur_role_a_la_mise_a_jour(base_vide: Adresses) -> None:
    en_proprietaire(base_vide, migrer.monter)
    en_proprietaire(base_vide, lambda moteur: migrer.descendre(moteur, "0002"))
    client = creer_client(base_vide, "acme")
    choisir = f"select set_config('kora.tenant', '{client}', true)"
    executer(base_vide, choisir, COMPTE)

    en_proprietaire(base_vide, migrer.monter)

    assert noms_des_roles(base_vide, client, PLUSIEURS) == ["membre"]
    # Un rôle créé vient s'ajouter, puis la mise à jour est défaite : le premier reçu reste.
    executer(
        base_vide,
        choisir,
        "insert into roles (id, nom) values (gen_random_uuid(), 'Comptable')",
        "insert into roles_des_comptes (id, compte_id, role_id) select"
        " 'ffffffff-ffff-7fff-bfff-ffffffffffff', c.id, r.id from comptes c, roles r",
    )
    assert noms_des_roles(base_vide, client, PLUSIEURS) == ["membre", "Comptable"]
    en_proprietaire(base_vide, lambda moteur: migrer.descendre(moteur, "0005"))
    assert noms_des_roles(base_vide, client, UN_SEUL) == ["membre"]
    # Remontée, puis défaite plus loin : un rôle créé devient celui qui permet le moins.
    executer(base_vide, choisir, "update comptes set role = null, role_id = (select id from roles)")
    en_proprietaire(base_vide, migrer.monter)
    assert noms_des_roles(base_vide, client, PLUSIEURS) == ["Comptable"]
    en_proprietaire(base_vide, lambda moteur: migrer.descendre(moteur, "0005"))
    assert noms_des_roles(base_vide, client, UN_SEUL) == ["Comptable"]
    en_proprietaire(base_vide, lambda moteur: migrer.descendre(moteur, "0002"))
    assert noms_des_roles(base_vide, client, "select role from comptes") == ["lecteur"]


def test_le_premier_role_recu_reste_meme_cree_par_le_client(base_a_jour: Adresses) -> None:
    client = creer_client(base_a_jour, "acme")
    executer(
        base_a_jour,
        f"select set_config('kora.tenant', '{client}', true)",
        SANS_ROLE,
        "insert into roles (id, nom) values (gen_random_uuid(), 'Caisse')",
        "insert into roles_des_comptes (id, compte_id, role_id)"
        " select c.id, c.id, r.id from comptes c, roles r",
        "insert into roles_des_comptes (id, compte_id, role) select"
        " 'ffffffff-ffff-7fff-bfff-ffffffffffff', id, 'membre' from comptes",
    )
    en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, "0005"))
    # « Membre » en permet peut-être plus : revenir en arrière ne doit pas le lui donner seul.
    assert noms_des_roles(base_a_jour, client, UN_SEUL) == ["Caisse"]


def test_un_role_d_avant_les_versions_en_a_une_premiere(base_a_jour: Adresses) -> None:
    acme, globex = creer_client(base_a_jour, "acme"), creer_client(base_a_jour, "globex")
    en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, "0006"))
    for client, nom in ((acme, "Caisse"), (globex, "Accueil")):
        executer(
            base_a_jour,
            f"select set_config('kora.tenant', '{client}', true)",
            f"insert into roles (id, nom) select gen_random_uuid(), '{nom}'",
            "insert into roles (id, nom) values (gen_random_uuid(), 'Vide')",
            "insert into droits_des_roles (id, role_id, droit) select gen_random_uuid(), r.id,"
            " d.nom from roles r, unnest(array['factures.regler', 'factures.lire']) d (nom)"
            " where r.nom <> 'Vide'",
        )
    versions = "select concat_ws(' ', numero, nom, droits, ajoute_le) from versions_des_roles"
    # Deux fois : revenir en arrière avec des versions, puis remonter, marche aussi.
    for _ in range(2):
        en_proprietaire(base_a_jour, migrer.monter)
        # Sans date : personne ne l'a faite aujourd'hui.
        for client, nom in ((acme, "Caisse"), (globex, "Accueil")):
            assert noms_des_roles(base_a_jour, client, f"{versions} order by nom") == [
                f"1 {nom} {{factures.lire,factures.regler}}",
                "1 Vide {}",
            ]
        en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, "0006"))


def test_un_droit_limite_se_perd_si_la_mise_a_jour_est_defaite(base_a_jour: Adresses) -> None:
    # Le garder montrerait tout, même plus tard, en revenant à une ancienne version du rôle.
    clients = [creer_client(base_a_jour, nom) for nom in ("acme", "globex")]
    for client in clients:
        executer(
            base_a_jour,
            f"select set_config('kora.tenant', '{client}', true)",
            "insert into roles (id, nom) select gen_random_uuid(), 'Accueil'",
            "insert into droits_des_roles (id, role_id, droit, portee) select gen_random_uuid(),"
            " r.id, d.nom, d.portee from roles r, (values ('factures.lire', 'siennes'),"
            " ('factures.modifier', 'toutes')) d (nom, portee)",
            "insert into versions_des_roles (id, role_id, numero, nom, droits, limites) select"
            " gen_random_uuid(), id, 1, nom, array['factures.lire', 'factures.modifier'],"
            ' \'{"factures.lire": "siennes"}\' from roles',
        )
    en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, "0007"))
    en_proprietaire(base_a_jour, migrer.monter)
    for client in clients:
        droits = "select concat_ws(' ', droit, portee) from droits_des_roles"
        assert noms_des_roles(base_a_jour, client, droits) == ["factures.modifier toutes"]
        versions = "select concat_ws(' ', droits, limites) from versions_des_roles"
        assert noms_des_roles(base_a_jour, client, versions) == ["{factures.modifier} {}"]


def test_un_administrateur_le_reste_si_la_mise_a_jour_est_defaite(base_a_jour: Adresses) -> None:
    client = creer_client(base_a_jour, "acme")
    executer(
        base_a_jour,
        f"select set_config('kora.tenant', '{client}', true)",
        SANS_ROLE,
        "insert into roles_des_comptes (id, compte_id, role) select id, id, 'membre' from comptes",
        "insert into roles_des_comptes (id, compte_id, role) select"
        " 'ffffffff-ffff-7fff-bfff-ffffffffffff', id, 'administrateur' from comptes",
    )
    en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, "0005"))
    assert noms_des_roles(base_a_jour, client, UN_SEUL) == ["administrateur"]


@pytest.mark.parametrize(
    "ordre",
    [
        "update roles_des_comptes set role = null",
        "update roles_des_comptes set role_id = (select id from roles where nom = 'Comptable')",
        "update roles_des_comptes set role = null, role_id = '{ailleurs}'",
        "insert into roles_des_comptes (id, compte_id, role) select gen_random_uuid(), id, 'membre'"
        " from comptes",
        "delete from roles where nom = 'Caisse'",
        "insert into roles (id, nom) values (gen_random_uuid(), 'COMPTABLE')",
    ],
    ids=[
        "aucun rôle",
        "deux rôles en un",
        "rôle d'un autre client",
        "deux fois le même",
        "rôle encore donné",
        "même nom",
    ],
)
def test_la_base_refuse_un_role_impossible(base_a_jour: Adresses, ordre: str) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))
    ailleurs = UUID(int=7)
    executer(
        base_a_jour,
        f"select set_config('kora.tenant', '{globex}', true)",
        "insert into roles (id, nom) values ('{}', 'Comptable')".format(ailleurs),  # noqa: S608, UP032
        f"select set_config('kora.tenant', '{acme}', true)",
        "insert into roles (id, nom) values (gen_random_uuid(), 'Comptable')",
        "insert into roles (id, nom) values (gen_random_uuid(), 'Caisse')",
        SANS_ROLE,
        "insert into roles_des_comptes (id, compte_id, role) select id, id, 'membre' from comptes",
        "insert into roles_des_comptes (id, compte_id, role_id)"
        " select gen_random_uuid(), c.id, r.id from comptes c, roles r where r.nom = 'Caisse'",
    )
    with pytest.raises(IntegrityError):
        executer(
            base_a_jour,
            f"select set_config('kora.tenant', '{acme}', true)",
            ordre.format(ailleurs=ailleurs),
        )
