"""Rôles de départ : posés une fois chez chaque client, sur un vrai PostgreSQL."""

import asyncio
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import departs
from app.base import migrer
from app.base.audit import Trace
from app.base.connexion import REGLAGE, Base
from app.base.portees import TOUTES, Limites
from app.comptes import roles
from app.comptes.departs import (
    RolePose,
    RolePropose,
    comparer_les_roles,
    poser_les_roles,
    signaler_les_ecarts,
)
from app.droits.catalogue import Catalogue, Droit
from app.droits.modeles import ROLES, DroitDuRole, Role, VersionDesDroits, VersionDuRole
from app.principal import creer_api
from app.reglages import Reglages
from app.travaux.ouvriers import Ouvriers
from tests.donnees import (
    SECRET,
    Adresses,
    creer_client,
    creer_role,
    en_proprietaire,
    ouverte,
)
from tests.test_travaux import attendre

pytestmark = pytest.mark.anyio

DEPARTS: Mapping[str, Limites] = {
    "Accueil": {"patients.lire": "toutes", "patients.modifier": "siennes"},
    "Médecin": {"patients.lire": "toutes"},
}
"""Ce que « kora gen » écrirait pour une clinique."""


def catalogue() -> Catalogue:
    """Déclare les droits d'un module de patients.

    Returns:
        Le catalogue.
    """
    droits = Catalogue()
    droits.declarer(
        "Patients",
        [
            Droit("patients.lire", "Voir les patients", portee=True),
            Droit("patients.modifier", "Modifier un patient", portee=True),
            Droit("patients.ajouter", "Ajouter un patient"),
        ],
    )
    return droits


async def poser(base: Base, client: UUID, voulus: Mapping[str, Limites] = DEPARTS) -> list[str]:
    """Pose des rôles chez un client, comme les ouvriers.

    Args:
        base: La base ouverte.
        client: Le client.
        voulus: Les rôles de départ.

    Returns:
        Les noms de ceux qui viennent d'être créés.
    """
    async with base.session(client) as session:
        return await poser_les_roles(session, catalogue(), voulus)


async def lire(base: Base, client: UUID) -> dict[str, dict[str, str]]:
    """Lit les rôles d'un client.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Pour chaque nom, la portée de chaque droit.
    """
    async with base.session(client) as session:
        # Les droits d'abord : des rôles créés entre les deux lectures auraient des droits sans nom.
        donnes = (await session.scalars(sa.select(DroitDuRole))).all()
        noms = {role.id: role.nom for role in await session.scalars(sa.select(Role))}
    lus: dict[str, dict[str, str]] = {nom: {} for nom in noms.values()}
    for donne in donnes:
        lus[noms[donne.role_id]][donne.droit] = donne.portee
    return lus


async def supprimer(base: Base, client: UUID, nom: str) -> None:
    """Supprime un rôle, comme la page « Rôles ».

    Args:
        base: La base ouverte.
        client: Le client.
        nom: Le nom du rôle.
    """
    async with base.session(client) as session:
        await session.execute(sa.delete(Role).where(Role.nom == nom))


async def a_ses_roles(base: Base, client: UUID) -> bool:
    """Dit si un client a reçu des rôles.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Vrai s'il en a.
    """
    return bool(await lire(base, client))


async def test_pose_les_roles_une_seule_fois(base_a_jour: Adresses) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))
    async with ouverte(base_a_jour.application) as base:
        assert await poser(base, acme) == ["Accueil", "Médecin"]
        assert await poser(base, acme) == []

        assert await lire(base, acme) == DEPARTS
        # L'autre client n'a rien reçu de celui-ci.
        assert await lire(base, globex) == {}
        async with base.session(acme) as session:
            versions = (await session.scalars(sa.select(VersionDuRole))).all()
            assert sorted((v.nom, v.numero) for v in versions) == [("Accueil", 1), ("Médecin", 1)]
            # Les règles gardées en mémoire se relisent.
            assert await session.scalar(sa.select(VersionDesDroits.version))
            traces = (await session.scalars(sa.select(Trace).where(Trace.source == "roles"))).all()
            assert {(trace.geste, trace.auteur) for trace in traces} == {("ajoute", None)}


async def test_un_role_du_client_garde_ses_droits(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        siens = await creer_role(base, acme, "MÉDECIN", "patients.ajouter")

        assert await poser(base, acme) == ["Accueil"]

        assert (await lire(base, acme))["MÉDECIN"] == {"patients.ajouter": TOUTES}
        async with base.session(acme) as session:
            pose = await session.scalar(sa.select(RolePose).where(RolePose.nom == "Médecin"))
            assert pose is not None
            assert str(pose.role_id) == siens


async def test_un_role_change_ou_supprime_ne_revient_pas(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme)
        await supprimer(base, acme, "Médecin")
        async with base.session(acme) as session:
            await session.execute(sa.update(Role).values(nom="Réception"))
            await session.execute(
                sa.delete(DroitDuRole).where(DroitDuRole.droit == "patients.modifier")
            )

        assert await poser(base, acme) == []
        assert await lire(base, acme) == {"Réception": {"patients.lire": TOUTES}}

        # Une nouvelle version de l'application en propose un de plus : lui seul arrive.
        assert await poser(base, acme, {**DEPARTS, "Caisse": {}}) == ["Caisse"]
        assert await lire(base, acme) == {"Réception": {"patients.lire": TOUTES}, "Caisse": {}}


async def test_kora_dev_dit_qu_un_role_ne_suit_plus_le_fichier(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(base_a_jour, "acme")

    async def dire(voulus: Mapping[str, Limites]) -> str:
        """Compare les rôles posés au fichier, comme « kora dev ».

        Args:
            voulus: Les rôles de départ.

        Returns:
            Ce qui s'est écrit au journal.
        """
        caplog.clear()
        with caplog.at_level(logging.WARNING, "app"):
            async with base.session(acme) as session:
                await signaler_les_ecarts(session, catalogue(), voulus)
        return caplog.text

    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme)
        assert await dire(DEPARTS) == ""

        # Un droit de plus, un de moins, une autre portée, plus aucun droit.
        lire_seul: Limites = {"patients.lire": "toutes"}
        ajoute: Limites = {**DEPARTS["Accueil"], "patients.ajouter": TOUTES}
        aucun: Limites = {}
        for change in (ajoute, lire_seul, aucun):
            dit = await dire({**DEPARTS, "Accueil": change})
            assert "« Accueil »" in dit
            assert "« Médecin »" not in dit
        assert "« Accueil », « Médecin »" in await dire(
            {"Accueil": lire_seul, "Médecin": {"patients.lire": "equipe"}}
        )

        # Supprimé dans la page « Rôles » : le développeur l'a voulu.
        await supprimer(base, acme, "Médecin")
        assert await dire(DEPARTS) == ""


async def test_ce_qu_une_nouvelle_version_propose_pour_un_role(base_a_jour: Adresses) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))

    async def comparer(client: UUID, voulus: Mapping[str, Limites]) -> list[RolePropose]:
        """Compare les rôles d'un client à ceux de l'application, comme la page « Rôles ».

        Args:
            client: Le client.
            voulus: Les rôles de départ.

        Returns:
            Ce qui est proposé.
        """
        async with base.session(client) as session:
            return [*(await comparer_les_roles(session, catalogue(), voulus)).values()]

    async with ouverte(base_a_jour.application) as base:
        assert await comparer(acme, DEPARTS) == []
        await poser(base, acme)
        await poser(base, globex)
        assert await comparer(acme, {}) == await comparer(acme, DEPARTS) == []

        # La nouvelle version donne un droit de plus. Celui que l'application n'a pas ne compte pas.
        plus: Limites = {**DEPARTS["Accueil"], "patients.ajouter": TOUTES}
        ecrit: Limites = {**plus, "patients.effacer": TOUTES}
        suivante = {**DEPARTS, "Accueil": ecrit}
        assert await comparer(acme, suivante) == [RolePropose("Accueil", plus, nouveau=True)]

        # Le client change et renomme le sien : ce qu'il a déjà eu n'est pas nouveau pour lui.
        async with base.session(acme) as session:
            await session.execute(
                sa.update(Role).where(Role.nom == "Accueil").values(nom="Réception")
            )
            await session.execute(
                sa.delete(DroitDuRole).where(DroitDuRole.droit == "patients.modifier")
            )
        assert await comparer(acme, DEPARTS) == [
            RolePropose("Accueil", DEPARTS["Accueil"], nouveau=False)
        ]
        # L'autre client n'a rien changé.
        assert await comparer(globex, DEPARTS) == []
        # Un module retiré : ses droits restent dans la base, et ne font pas une nouveauté.
        sans = Catalogue()
        sans.declarer("Patients", [Droit("patients.lire", "Voir les patients", portee=True)])
        lus: dict[str, Limites] = {
            nom: {droit: portee for droit, portee in droits.items() if droit == "patients.lire"}
            for nom, droits in DEPARTS.items()
        }
        async with base.session(globex) as session:
            assert await comparer_les_roles(session, sans, lus) == {}
            await session.execute(
                sa.update(DroitDuRole)
                .where(DroitDuRole.droit == "patients.lire")
                .values(portee="equipe")
            )
            ecartes = await comparer_les_roles(session, sans, lus)
            assert ecartes
            assert not any(propose.nouveau for propose in ecartes.values())
        # Supprimé : rien n'est proposé à sa place.
        await supprimer(base, acme, "Réception")
        assert await comparer(acme, suivante) == []


async def test_deux_noms_que_postgresql_confond(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    # Le sigma final : deux noms pour la commande kora, un seul pour PostgreSQL.
    grecs: Mapping[str, Limites] = {"ΟΔΟΣ": {}, "οδος": {}, "Caisse": {}}
    async with ouverte(base_a_jour.application) as base:
        crees = await poser(base, acme, grecs)
        assert crees == ["ΟΔΟΣ", "Caisse"]
        assert await poser(base, acme, grecs) == []
        async with base.session(acme) as session:
            # Le second a d'autres droits : il ne compte pas plus ici qu'au moment de les poser.
            autres: Mapping[str, Limites] = {**grecs, "οδος": {"patients.lire": TOUTES}}
            assert await comparer_les_roles(session, catalogue(), autres) == {}


async def test_deux_applications_ne_posent_rien_en_double(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as une, ouverte(base_a_jour.application) as autre:
        faits = await asyncio.gather(*(poser(base, acme) for base in (une, autre) * 4))
        assert sorted(nom for noms in faits for nom in noms) == ["Accueil", "Médecin"]
        assert await lire(une, acme) == DEPARTS


async def test_un_droit_mal_ecrit_en_donne_moins(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(base_a_jour, "acme")
    faux: Mapping[str, Limites] = {
        "Accueil": {
            "patients.lire": "siennes",
            "patients.effacer": "toutes",
            "patients.ajouter": "siennes",
        }
    }
    async with ouverte(base_a_jour.application) as base:
        with caplog.at_level(logging.WARNING, "app"):
            assert await poser(base, acme, faux) == ["Accueil"]
        # « ajouter » ne se limite pas : le donner pour tous serait en donner plus.
        assert await lire(base, acme) == {"Accueil": {"patients.lire": "siennes"}}
    assert "« Accueil » : sans patients.ajouter, patients.effacer" in caplog.text


async def test_les_ouvriers_les_posent_en_arrivant(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        ouvriers = Ouvriers(
            base,
            [],
            ZoneInfo("Africa/Abidjan"),
            accueil=lambda session: poser_les_roles(session, catalogue(), DEPARTS),
        )
        ouvriers.demarrer()
        try:
            await attendre(lambda: a_ses_roles(base, acme))
            # Un client ajouté pendant qu'elle tourne n'attend pas le prochain démarrage.
            globex = await asyncio.to_thread(creer_client, base_a_jour, "globex")
            ouvriers.reveiller()
            await attendre(lambda: a_ses_roles(base, globex))
        finally:
            await ouvriers.arreter()
        assert await lire(base, acme) == await lire(base, globex) == DEPARTS


async def test_une_panne_chez_un_client_n_arrete_rien(
    base_a_jour: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    for nom in ("acme", "globex"):
        creer_client(base_a_jour, nom)
    vus: list[object] = []

    async def echouer(session: AsyncSession) -> None:
        """Échoue chez le premier client vu, quel qu'il soit : la base ne promet aucun ordre.

        Args:
            session: Session de la base.

        Raises:
            ZeroDivisionError: Chez lui.
        """
        vus.append(session.info[REGLAGE])
        if session.info[REGLAGE] == vus[0]:
            raise ZeroDivisionError

    async def un_autre_ensuite() -> bool:
        """Dit si l'application est passée chez un autre client après la panne.

        Returns:
            Vrai dès qu'un autre est vu. Sans nombre exact : toute base a aussi un client au départ.
        """
        return any(client != vus[0] for client in vus)

    async with ouverte(base_a_jour.application) as base:
        ouvriers = Ouvriers(base, [], ZoneInfo("Africa/Abidjan"), accueil=echouer)
        ouvriers.demarrer()
        try:
            await attendre(un_autre_ensuite)
        finally:
            await ouvriers.arreter()
    assert "✗ Ce que l'application prépare" in caplog.text


async def test_les_roles_restent_si_la_mise_a_jour_est_defaite(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")
    async with ouverte(base_a_jour.application) as base:
        await poser(base, acme)

    # Son numéro change dans un projet qui avait déjà donné celui-ci à un module.
    dossier = Path(migrer.__file__).parents[1] / "migrations" / "versions"
    [migration] = dossier.glob("*_roles_poses.py")
    trouvee = re.search(r'^down_revision = "(\d+)"', migration.read_text(encoding="utf-8"), re.M)
    assert trouvee is not None
    avant = trouvee[1]

    def refaire() -> None:
        """Revient à la version d'avant les rôles de départ, puis à celle-ci."""
        en_proprietaire(base_a_jour, lambda moteur: migrer.descendre(moteur, avant))
        en_proprietaire(base_a_jour, migrer.monter)

    await asyncio.to_thread(refaire)
    async with ouverte(base_a_jour.application) as base:
        # Ils sont encore là : l'application les reconnaît à leur nom, et n'en crée pas d'autres.
        assert await poser(base, acme) == []
        assert await lire(base, acme) == DEPARTS


def test_les_roles_de_depart_suivent_les_droits() -> None:
    connus = creer_api(Reglages(hote="127.0.0.1", port=1, secret=SECRET)).state.droits
    fautes = [
        f"{nom} : {droit}"
        for nom, donnes in departs.ROLES.items()
        for droit, portee in donnes.items()
        if droit not in connus or (portee != TOUTES and not connus[droit].portee)
    ]
    assert not fautes, (
        f"roles.yaml donne ce que l'application ne connaît pas : {', '.join(fautes)}. "
        "Corrigez-le, puis lancez « kora gen »."
    )
    assert not {nom.lower() for nom in departs.ROLES} & {nom.lower() for nom in ROLES.values()}
    for nom in departs.ROLES:
        assert roles.nettoyer_le_nom(nom, "") == nom
