"""Circuits de départ : réglés une fois chez chaque client, sur un vrai PostgreSQL."""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest
import sqlalchemy as sa

from app import departs
from app.base.audit import Trace
from app.base.connexion import Base
from app.base.portees import Limites
from app.circuits import regles
from app.circuits.circuit import Circuits, reunir_les_circuits
from app.circuits.demandes import en_vigueur, regler
from app.circuits.departs import (
    CircuitPropose,
    comparer_le_circuit,
    poser_les_circuits,
    ranger,
    signaler_les_ecarts,
)
from app.circuits.modeles import VersionDuCircuit
from app.circuits.regles import Etape, Regles, Tranche
from app.comptes.departs import poser_les_roles
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, ROLES, Role
from app.modules.registre import MODULES
from app.principal import creer_api
from app.reglages import Reglages
from app.saisie import SaisieRefuseeError
from tests.donnees import SECRET, Adresses, creer_client, creer_role, ouverte
from tests.test_circuits import CATALOGUE, CIRCUIT, LIRE, TABLE

pytestmark = pytest.mark.anyio

CIRCUITS: Circuits = {TABLE: CIRCUIT}
DEPARTS_ROLES: Mapping[str, Limites] = {"Caisse": {LIRE: "toutes"}, "Direction": {LIRE: "toutes"}}
DEPARTS: Mapping[str, Regles] = {
    TABLE: (
        Tranche((Etape("Caisse", roles=("Caisse",)),), jusqu_a=Decimal(100_000)),
        Tranche(
            (
                Etape("Caisse", roles=("Caisse",)),
                Etape("Accord final", roles=("Direction", "Administrateur")),
            )
        ),
    )
}
"""Ce que « kora gen » écrirait pour une clinique."""


async def poser(base: Base, client: UUID, voulus: Mapping[str, Regles] = DEPARTS) -> list[str]:
    """Pose les rôles puis les circuits chez un client, comme les ouvriers.

    Args:
        base: La base ouverte.
        client: Le client.
        voulus: Les circuits de départ.

    Returns:
        Les tables de ceux qui viennent d'être réglés.
    """
    async with base.session(client) as session:
        await poser_les_roles(session, CATALOGUE, DEPARTS_ROLES)
        return await poser_les_circuits(session, CIRCUITS, voulus)


async def lire(base: Base, client: UUID) -> list[tuple[Decimal | None, list[list[str]]]]:
    """Lit le circuit des dépenses d'un client, avec le nom de chaque rôle.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Pour chaque tranche, le montant jusqu'où elle vaut, et les rôles de chaque étape. Vide si
        personne ne l'a réglé.
    """
    async with base.session(client) as session:
        version = await en_vigueur(session, TABLE)
        noms = {str(role.id): role.nom for role in await session.scalars(sa.select(Role))} | ROLES
    return [
        (tranche.jusqu_a, [[noms[role] for role in etape.roles] for etape in tranche.etapes])
        for tranche in (regles.lire(version.regles) if version else ())
    ]


async def renommer(base: Base, client: UUID, avant: str, apres: str | None) -> None:
    """Renomme ou supprime un rôle, comme la page « Rôles ».

    Args:
        base: La base ouverte.
        client: Le client.
        avant: Son nom.
        apres: Le nouveau, ou None pour le supprimer.
    """
    ce_role = Role.nom == avant
    async with base.session(client) as session:
        if apres is None:
            await session.execute(sa.delete(Role).where(ce_role))
        else:
            await session.execute(sa.update(Role).where(ce_role).values(nom=apres))


ATTENDU = [
    (Decimal(100_000), [["Caisse"]]),
    (None, [["Caisse"], ["Direction", "Administrateur"]]),
]


async def test_regle_les_circuits_une_seule_fois(base_a_jour: Adresses) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))
    async with ouverte(base_a_jour.application) as base:
        assert await poser(base, acme) == [TABLE]
        assert await poser(base, acme) == []

        assert await lire(base, acme) == ATTENDU
        # L'autre client n'a rien reçu de celui-ci.
        assert await lire(base, globex) == []
        async with base.session(acme) as session:
            traces = await session.scalars(
                sa.select(Trace).where(Trace.source == VersionDuCircuit.__tablename__)
            )
            assert [(trace.geste, trace.auteur) for trace in traces] == [("ajoute", None)]


async def test_un_circuit_deja_regle_reste_celui_du_client(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    siennes: Regles = (Tranche((Etape("Direction", roles=(ADMINISTRATEUR,)),)),)
    async with ouverte(base_a_jour.application) as base:
        async with base.session(acme) as session:
            await regler(session, CIRCUIT, siennes, depuis=0)
        assert await poser(base, acme) == []
        assert await lire(base, acme) == [(None, [["Administrateur"]])]

        # Posé, puis changé : une nouvelle version de l'application ne le reprend pas non plus.
        globex = await asyncio.to_thread(creer_client, base_a_jour, "globex")
        await poser(base, globex)
        async with base.session(globex) as session:
            await regler(session, CIRCUIT, siennes, depuis=1)
        assert await poser(base, globex) == []
        assert await lire(base, globex) == [(None, [["Administrateur"]])]


async def test_ce_qu_une_nouvelle_version_propose_pour_un_circuit(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")

    async def comparer(voulues: Regles = DEPARTS[TABLE]) -> CircuitPropose | None:
        """Compare le circuit du client à celui de l'application, comme la page « Circuits ».

        Args:
            voulues: Les règles de départ.

        Returns:
            Ce qui est proposé.
        """
        async with base.session(acme) as session:
            return await comparer_le_circuit(session, TABLE, voulues)

    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme)
        assert await comparer() is None

        nouvelle = await comparer(DEPARTS[TABLE][1:])
        assert nouvelle is not None
        assert (nouvelle.nouveau, nouvelle.absents) == (True, ())
        async with base.session(acme) as session:
            # Ce qui est proposé s'enregistre tel quel : les rôles y sont déjà ceux du client.
            await regler(session, CIRCUIT, nouvelle.regles, depuis=1)
        assert await comparer(DEPARTS[TABLE][1:]) is None

        # Il a déjà eu le premier, puis en a pris un autre : ce n'est pas une nouveauté.
        ancien = await comparer()
        assert ancien is not None
        assert not ancien.nouveau

        await renommer(base, acme, "Direction", None)
        assert await comparer() == CircuitPropose((), nouveau=False, absents=("Direction",))


async def test_ce_que_la_page_renvoie_dans_un_autre_ordre_est_pareil(
    base_a_jour: Adresses,
) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme)
        async with base.session(acme) as session:
            version = await en_vigueur(session, TABLE)
            assert version is not None
            posees = regles.lire(version.regles)
            # La page range les rôles d'une étape dans l'ordre de ses cases.
            autrement = tuple(
                replace(
                    tranche,
                    etapes=tuple(replace(e, roles=e.roles[::-1]) for e in tranche.etapes),
                )
                for tranche in posees
            )
            assert autrement != posees
            await regler(session, CIRCUIT, autrement, depuis=1)
            assert await comparer_le_circuit(session, TABLE, DEPARTS[TABLE]) is None

        # Un rôle supprimé, puis créé de nouveau : l'application n'a rien changé pour autant.
        await renommer(base, acme, "Direction", None)
        await creer_role(base, acme, "Direction", LIRE)
        async with base.session(acme) as session:
            propose = await comparer_le_circuit(session, TABLE, DEPARTS[TABLE])
            assert propose is not None
            assert not propose.nouveau
            plus_court = await comparer_le_circuit(session, TABLE, DEPARTS[TABLE][1:])
            assert plus_court is not None
            assert plus_court.nouveau


def test_l_ordre_des_choix_ne_compte_pas() -> None:
    un, deux = (
        Tranche((Etape("Caisse", roles=("caisse",)),), valeur=valeur)
        for valeur in ("Voyage", "Materiel")
    )
    assert ranger((un, deux)) == ranger((deux, un))


async def test_un_role_renomme_ou_du_client_sert_encore(base_a_jour: Adresses) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))
    async with ouverte(base_a_jour.application) as base:
        # Une version avec les rôles seulement, puis le client renomme ; les circuits arrivent.
        await poser(base, acme, {})
        await renommer(base, acme, "Caisse", "Trésorerie")
        # Un rôle du client, qui prend ensuite l'ancien nom, n'est pas celui du développeur.
        await creer_role(base, acme, "Caisse")
        assert await poser(base, acme) == [TABLE]
        assert (await lire(base, acme))[0] == (Decimal(100_000), [["Trésorerie"]])

        # Supprimé, puis créé de nouveau par le client.
        await poser(base, globex, {})
        await renommer(base, globex, "Caisse", None)
        await creer_role(base, globex, "caisse", LIRE)
        assert await poser(base, globex) == [TABLE]
        assert (await lire(base, globex))[0] == (Decimal(100_000), [["caisse"]])


async def test_un_role_supprime_laisse_le_circuit_a_regler(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme, {})
        await renommer(base, acme, "Direction", None)
        with caplog.at_level(logging.INFO, "app"):
            dits: set[tuple[UUID, str]] = set()
            for _ in range(3):
                async with base.session(acme) as session:
                    assert await poser_les_circuits(session, CIRCUITS, DEPARTS, dits) == []
        assert await lire(base, acme) == []
        # Les ouvriers reviennent chaque heure : la ligne ne s'écrit qu'une fois.
        assert caplog.text.count("ce client n'a pas de rôle « Direction »") == 1
        assert str(acme) in caplog.text

        # Le client a de nouveau un rôle de ce nom : le circuit se règle, comme le dit le manuel.
        await creer_role(base, acme, "Direction", LIRE)
        assert await poser(base, acme) == [TABLE]


async def test_deux_applications_ne_reglent_rien_en_double(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")

    async def regler_seul(base: Base) -> list[str]:
        """Pose les circuits, sans les rôles : leur verrou ferait passer les copies une à une.

        Args:
            base: La base ouverte d'une application.

        Returns:
            Les tables des circuits réglés.
        """
        async with base.session(acme) as session:
            faits = await poser_les_circuits(session, CIRCUITS, DEPARTS)
            # Les autres essaient pendant que celle-ci n'a pas fini.
            await asyncio.sleep(0.2)
            return faits

    async with ouverte(base_a_jour.application) as une, ouverte(base_a_jour.application) as autre:
        await poser(une, acme, {})
        faits = await asyncio.gather(*(regler_seul(base) for base in (une, autre) * 4))
        assert [table for tables in faits for table in tables] == [TABLE]
        assert await lire(une, acme) == ATTENDU


async def test_des_regles_de_travers_n_arretent_rien(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(base_a_jour, "acme")
    faux: Mapping[str, Regles] = {
        "patients": (Tranche((Etape("Caisse", roles=("Caisse",)),)),),
        TABLE: (Tranche((Etape("Caisse", roles=("Caisse",)),), jusqu_a=Decimal(5)),),
    }
    async with ouverte(base_a_jour.application) as base:
        with caplog.at_level(logging.WARNING, "app"):
            assert await poser(base, acme, faux) == []
        assert await lire(base, acme) == []
    assert "« patients » : ce module n'en a pas" in caplog.text
    assert "tranches.0.jusqu_a" in caplog.text


async def test_kora_dev_dit_qu_un_circuit_ne_suit_plus_le_fichier(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(base_a_jour, "acme")

    async def dire(voulus: Mapping[str, Regles]) -> str:
        """Compare les circuits réglés au fichier, comme « kora dev ».

        Args:
            voulus: Les circuits de départ.

        Returns:
            Ce qui s'est écrit au journal.
        """
        caplog.clear()
        with caplog.at_level(logging.WARNING, "app"):
            async with base.session(acme) as session:
                await signaler_les_ecarts(session, voulus)
        return caplog.text

    async with ouverte(base_a_jour.application) as base:
        assert f"« {TABLE} »" in await dire(DEPARTS)
        await poser(base, acme)
        assert await dire(DEPARTS) == ""
        assert await dire({}) == ""
        assert f"« {TABLE} »" in await dire({TABLE: DEPARTS[TABLE][1:]})
        await renommer(base, acme, "Direction", None)
        # La page n'a alors rien à reprendre.
        dit = await dire(DEPARTS)
        assert "il demande « Direction »" in dit
        assert "« Comparer »" not in dit


def test_les_circuits_de_depart_suivent_les_modules() -> None:
    droits = creer_api(Reglages(hote="127.0.0.1", port=1, secret=SECRET)).state.droits
    connus = reunir_les_circuits(MODULES, droits)
    corriger = "Corrigez circuits.yaml, puis lancez « kora gen »."
    roles = {*departs.ROLES, *ROLES.values()}
    for table, voulues in departs.CIRCUITS.items():
        assert table in connus, f"« {table} » ne se fait pas valider. {corriger}"
        circuit = connus[table]
        choix = None if circuit.montant else circuit.choix
        # Refuse ici ce que l'application refuserait chez le client.
        try:
            regles.controler(
                voulues, choix=choix, somme=bool(circuit.somme), documents=circuit.documents
            )
        except SaisieRefuseeError as refus:
            pytest.fail(f"« {table} » ne va plus avec son circuit : {refus.refus}. {corriger}")
        reglees = {tranche.valeur for tranche in voulues}
        assert choix is None or reglees == set(choix), f"« {table} » oublie un choix. {corriger}"
        for etape in (etape for tranche in voulues for etape in tranche.etapes):
            assert roles.issuperset(etape.roles), f"« {etape.nom} » : rôle inconnu. {corriger}"
            voir = droits[circuit.lire]
            aveugles = {ROLES[LECTEUR]: not voir.lecture, ROLES[MEMBRE]: not voir.membre}
            for nom in etape.roles:
                assert not aveugles.get(nom), f"« {nom} » ne voit pas {table}. {corriger}"
            for nom in {*etape.roles} & departs.ROLES.keys():
                voit = departs.ROLES[nom].get(circuit.lire)
                assert voit in {"equipe", "toutes"}, f"« {nom} » ne voit pas {table}. {corriger}"
