"""Commande du journal d'audit, « python -m app.audit », sur une vraie base."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa

from app.audit.__main__ import executer
from app.base.connexion import agir_pour
from app.base.listes import PAR_PAGE
from app.base.tables import REGLAGE
from app.comptes.droits import GERER_LES_COMPTES
from tests.donnees import (
    Adresses,
    creer_client,
    creer_compte,
    creer_role,
    jouer,
    ouverte,
)
from tests.donnees import executer as executer_en_sql
from tests.test_audit import TABLE, Contrat, ajouter_un_contrat, creer_la_table

pytestmark = pytest.mark.anyio

type Reponse = dict[str, Any]

SCEAUX = "audit_sceaux"


@pytest.fixture
def adresses(base_a_jour: Adresses) -> Adresses:
    """Donne une base à jour, avec une table qui tient son journal.

    Args:
        base_a_jour: La base à jour.

    Returns:
        Les adresses de la base.
    """
    jouer(base_a_jour, creer_la_table)
    return base_a_jour


async def demander(adresses: Adresses, *arguments: str) -> Reponse:
    """Lance la commande comme « kora » le fait, avec le seul compte de l'application.

    Args:
        adresses: Adresses de la base.
        *arguments: Ordre et options.

    Returns:
        La réponse JSON.
    """
    return json.loads(await executer(list(arguments), {"KORA_BASE": adresses.application}))


async def refus_de(environnement: dict[str, str], *arguments: str) -> str:
    """Lance une commande qui doit être refusée.

    Args:
        environnement: Variables d'environnement.
        *arguments: Ordre et options.

    Returns:
        Le message du refus.
    """
    with pytest.raises(SystemExit) as refus:
        await executer(list(arguments), environnement)
    return str(refus.value)


async def controler(adresses: Adresses, client: UUID, *options: str) -> Reponse:
    """Contrôle la suite d'un client.

    Args:
        adresses: Adresses de la base.
        client: Le client.
        *options: Autres options.

    Returns:
        Ce que la commande dit de lui.
    """
    reponse = await demander(adresses, "verifier", f"--client={client}", *options)
    (seul,) = reponse["clients"]
    assert seul.pop("client") == str(client)
    return seul


def toucher(adresses: Adresses, client: UUID, *ordres: str) -> None:
    """Retouche le journal à la main, comme une personne qui a le compte propriétaire.

    Args:
        adresses: Adresses de la base.
        client: Le client visé.
        *ordres: Les requêtes.
    """
    executer_en_sql(
        adresses,
        *(f"alter table {table} disable trigger user" for table in ("audit", SCEAUX)),
        f"select set_config('{REGLAGE}', '{client}', true)",
        *ordres,
        *(f"alter table {table} enable trigger user" for table in ("audit", SCEAUX)),
    )


async def remplir(adresses: Adresses, client: UUID, nombre: int) -> None:
    """Écrit des lignes dans le journal d'un client.

    Args:
        adresses: Adresses de la base.
        client: Le client.
        nombre: Combien de lignes, « C-1 » la première.
    """
    async with ouverte(adresses.application) as base:
        for rang in range(1, nombre + 1):
            await ajouter_un_contrat(base, client, f"C-{rang}")


async def test_les_dernieres_lignes_d_un_client(adresses: Adresses) -> None:
    acme, globex = creer_client(adresses, "acme"), creer_client(adresses, "globex")
    async with ouverte(adresses.application) as base:
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            session.add(Contrat(nom="C-0"))
    await remplir(adresses, acme, 3)
    await remplir(adresses, globex, 1)

    lues = await demander(adresses, "lire", f"--client={acme}", "--nombre=2")
    assert [ligne["nom"] for ligne in lues["elements"]] == ["C-3", "C-2"]
    assert lues["suite"] is not None

    d_awa = await demander(adresses, "lire", f"--client={acme}", "--personne= Awa@Exemple.ci")
    assert [(ligne["nom"], ligne["source"]) for ligne in d_awa["elements"]] == [("C-0", TABLE)]
    assert d_awa["elements"][0]["auteur"]
    assert d_awa["suite"] is None

    chez_globex = await demander(adresses, "lire", f"--client={globex}")
    assert [ligne["nom"] for ligne in chez_globex["elements"]] == ["C-1"]

    refus = await refus_de(
        {"KORA_BASE": adresses.application},
        "lire",
        f"--client={globex}",
        "--personne=awa@exemple.ci",
    )
    assert "awa@exemple.ci" in refus


async def test_plus_d_une_page_a_la_fois(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    async with ouverte(adresses.application) as base, base.session(acme) as session:
        session.add_all(Contrat(nom=str(rang)) for rang in range(PAR_PAGE + 5))
    lues = await demander(adresses, "lire", f"--client={acme}", f"--nombre={PAR_PAGE + 4}")
    assert len(lues["elements"]) == PAR_PAGE + 4
    assert lues["suite"] is not None


async def test_entre_deux_moments(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 1)
    maintenant = datetime.now(UTC)
    for options, attendu in (
        ([f"--depuis={maintenant - timedelta(hours=1)}"], 1),
        ([f"--depuis={maintenant + timedelta(hours=1)}"], 0),
        ([f"--jusqu-a={maintenant - timedelta(hours=1)}"], 0),
        ([f"--jusqu-a={maintenant + timedelta(hours=1)}"], 1),
    ):
        lues = await demander(adresses, "lire", f"--client={acme}", *options)
        assert len(lues["elements"]) == attendu, options


async def test_un_module_ou_une_table(adresses: Adresses, monkeypatch: pytest.MonkeyPatch) -> None:
    acme = creer_client(adresses, "acme")
    async with ouverte(adresses.application) as base:
        await creer_role(base, acme, "Comptable", GERER_LES_COMPTES)
    await remplir(adresses, acme, 1)

    lues = await demander(adresses, "lire", f"--client={acme}", f"--module={TABLE}")
    assert {ligne["source"] for ligne in lues["elements"]} == {TABLE}
    # Un droit se lit par sa phrase, comme sur la page.
    (droit,) = (await demander(adresses, "lire", f"--client={acme}", "--module=droits_des_roles"))[
        "elements"
    ]
    assert " " in droit["nom"]
    assert droit["fiche"] == "Comptable"

    # Le nom que « kora module add » lui a donné, et non celui de son dossier.
    monkeypatch.setattr(Contrat, "__module__", "app.modules.contrats_types.modeles")
    lues = await demander(adresses, "lire", f"--client={acme}", "--module=contrats-types")
    assert {ligne["source"] for ligne in lues["elements"]} == {TABLE}

    refus = await refus_de(
        {"KORA_BASE": adresses.application}, "lire", f"--client={acme}", "--module=facture"
    )
    assert "« facture »" in refus
    assert TABLE in refus
    assert "comptes" in refus


async def test_un_module_retire_garde_son_histoire(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 1)
    executer_en_sql(adresses, f"drop table {TABLE}")
    lues = await demander(adresses, "lire", f"--client={acme}", f"--module={TABLE}")
    assert [ligne["nom"] for ligne in lues["elements"]] == ["C-1"]


async def test_une_suite_entiere(adresses: Adresses) -> None:
    acme, globex = creer_client(adresses, "acme"), creer_client(adresses, "globex")
    await remplir(adresses, acme, 3)
    reponse = await demander(adresses, "verifier", f"--client={acme}", f"--client={globex}")
    juste, vide = reponse["clients"]
    assert juste["client"] == str(acme)
    assert (juste["lignes"], juste["dernier"], juste["defauts"]) == (3, 3, 0)
    assert juste["premier"] is None
    assert len(bytes.fromhex(juste["empreinte"])) == 32
    assert vide == {
        "client": str(globex),
        "lignes": 0,
        "dernier": 0,
        "empreinte": "",
        "defauts": 0,
        "premier": None,
        "repere": None,
    }


@pytest.mark.parametrize(
    ("ordres", "defauts", "attendu"),
    [
        (["update audit set nom = 'C-X' where nom = 'C-2'"], 1, ("changee", 2, 2, "C-X")),
        # L'heure compte aussi, à la microseconde.
        (
            ["update audit set le = le - interval '1 microsecond' where nom = 'C-3'"],
            1,
            ("changee", 3, 3, "C-3"),
        ),
        (["delete from audit where nom = 'C-2'"], 1, ("retiree", 2, 2, None)),
        # Le sceau de la ligne retiré aussi : il reste un trou.
        (
            [
                "delete from audit_sceaux where numero in (2, 3)",
                "delete from audit where nom in ('C-2', 'C-3')",
            ],
            1,
            ("trou", 2, 3, None),
        ),
        (
            [
                "delete from audit_sceaux where numero = 1",
                "delete from audit where nom = 'C-1'",
            ],
            1,
            ("trou", 1, 1, None),
        ),
        # Une ligne sans son sceau, glissée à la main. Une ligne changée se lit avant elle.
        (
            [
                "insert into audit (id, le, source, nom, geste)"
                " values (gen_random_uuid(), now(), 'factures', 'F-1', 'efface')"
            ],
            1,
            ("glissee", None, None, "F-1"),
        ),
        (
            [
                "insert into audit (id, le, source, nom, geste)"
                " values (gen_random_uuid(), now(), 'factures', 'F-1', 'efface')",
                "update audit set geste = 'remis' where nom in ('C-3', 'C-4')",
            ],
            3,
            ("changee", 3, 3, "C-3"),
        ),
        (["delete from audit"], 4, ("retiree", 1, 1, None)),
    ],
)
async def test_une_retouche_se_voit(
    adresses: Adresses, ordres: list[str], defauts: int, attendu: tuple[object, ...]
) -> None:
    acme, globex = creer_client(adresses, "acme"), creer_client(adresses, "globex")
    await remplir(adresses, acme, 4)
    await remplir(adresses, globex, 1)
    toucher(adresses, acme, *ordres)
    vu = await controler(adresses, acme)
    premier = vu["premier"]
    assert (premier["genre"], premier["numero"], premier["jusqu_a"], premier["nom"]) == attendu
    assert vu["defauts"] == defauts
    # La date et la table de la ligne aident à la retrouver, si elle existe encore.
    assert (premier["le"] is None) == (premier["source"] is None) == (attendu[3] is None)
    # « kora » lit cette date comme l'écrit une API : un « T » entre le jour et l'heure.
    assert premier["le"] is None or premier["le"][10] == "T"
    assert (await controler(adresses, globex))["defauts"] == 0


async def test_une_retouche_ne_montre_pas_un_identifiant(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 2)
    # Le journal garde la clé d'une fiche à la place d'un nom personnel : elle ne dit rien à lire.
    toucher(adresses, acme, f"update audit set nom = '{acme}' where nom = 'C-2'")  # noqa: S608
    premier = (await controler(adresses, acme))["premier"]
    assert (premier["genre"], premier["numero"], premier["nom"]) == ("changee", 2, None)


async def test_le_controle_ne_croit_pas_les_fonctions_de_la_base(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 3)
    # Qui retouche le journal a aussi le droit de remplacer la fonction qui le scelle, ou d'en
    # ajouter une qui passerait avant celle de PostgreSQL.
    toucher(
        adresses,
        acme,
        "create or replace function kora_empreinte(ligne audit, numero bigint, precedente bytea)"
        " returns bytea language sql stable as"
        " 'select s.empreinte from audit_sceaux s where s.id = ligne.id'",
        "create function public.jsonb_build_array(bigint, uuid, uuid, text, uuid, text, uuid, text,"
        " text, text, jsonb, jsonb, text[]) returns jsonb language sql as 'select null::jsonb'",
        "update audit set nom = 'C-X' where nom = 'C-2'",
    )
    vu = await controler(adresses, acme)
    assert (vu["defauts"], vu["premier"]["numero"]) == (1, 2)


@pytest.mark.parametrize("date", ["infinity", "-infinity", "20000-01-01", "0044-03-15 BC"])
async def test_une_date_impossible_n_empeche_ni_de_lire_ni_de_controler(
    adresses: Adresses, date: str
) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 3)
    toucher(adresses, acme, f"update audit set le = '{date}' where nom = 'C-2'")  # noqa: S608
    premier = (await controler(adresses, acme))["premier"]
    assert (premier["genre"], premier["numero"]) == ("changee", 2)
    assert datetime.fromisoformat(premier["le"]).tzinfo is not None
    lues = await demander(adresses, "lire", f"--client={acme}")
    assert {ligne["nom"] for ligne in lues["elements"]} == {"C-1", "C-2", "C-3"}


async def test_un_repere_montre_ce_que_la_suite_seule_cache(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    await remplir(adresses, acme, 3)
    avant = await controler(adresses, acme)
    repere = f"--repere={avant['dernier']}:{avant['empreinte']}"
    await remplir(adresses, acme, 1)
    assert (await controler(adresses, acme, repere))["repere"] == "tenu"

    # La fin retirée ne laisse aucun trou.
    toucher(
        adresses,
        acme,
        "delete from audit a using audit_sceaux s where a.id = s.id and s.numero >= 3",
        "delete from audit_sceaux where numero >= 3",
    )
    coupee = await controler(adresses, acme, repere)
    assert (coupee["defauts"], coupee["dernier"], coupee["repere"]) == (0, 2, "absent")

    # Une autre fin, scellée comme il faut.
    await remplir(adresses, acme, 2)
    refaite = await controler(adresses, acme, repere)
    assert (refaite["defauts"], refaite["dernier"], refaite["repere"]) == (0, 4, "different")


async def test_ce_qui_est_refuse(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    environnement = {"KORA_BASE": adresses.application}
    assert "KORA_BASE" in await refus_de({}, "lire", f"--client={acme}")
    injoignable = {"KORA_BASE": "postgresql://a:b@127.0.0.1:1/x"}
    assert "ne répond pas" in await refus_de(injoignable, "lire", f"--client={acme}")
    for arguments in (
        [],
        ["lire"],
        ["effacer", f"--client={acme}"],
        ["lire", "--client=acme"],
        ["lire", f"--client={acme}", "--nombre=0"],
        ["lire", f"--client={acme}", "--depuis=hier"],
        ["lire", f"--client={acme}", "--depuis=2026-12-01"],
        ["lire", f"--client={acme}", f"--client={uuid7()}"],
        ["verifier", f"--client={acme}", "--repere=3"],
        ["verifier", f"--client={acme}", "--repere=3:zz"],
        ["verifier", f"--client={acme}", f"--client={uuid7()}", f"--repere=3:{'0' * 64}"],
    ):
        assert "python -m app.audit" in await refus_de(environnement, *arguments), arguments


async def test_une_base_sans_journal_le_dit(base_vide: Adresses) -> None:
    refus = await refus_de({"KORA_BASE": base_vide.application}, "lire", f"--client={uuid7()}")
    assert "journal d'audit" in refus
    assert "migrations" in refus


async def test_un_controle_est_possible_sur_un_grand_journal(adresses: Adresses) -> None:
    acme = creer_client(adresses, "acme")
    async with ouverte(adresses.application) as base, base.session(acme) as session:
        await session.execute(
            sa.text(
                f"insert into {TABLE} (id, nom, vues)"  # noqa: S608
                " select gen_random_uuid(), n::text, 0 from generate_series(1, 5000) n"
            )
        )
    vu = await controler(adresses, acme)
    assert (vu["lignes"], vu["dernier"], vu["defauts"]) == (5000, 5000, 0)
