"""Recherche rapide, celle de Ctrl+K : une demande pour tous les modules, sur un vrai PostgreSQL."""

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from app import recherche_rapide
from app.base.connexion import Base
from app.base.corbeille import jeter
from app.base.recherche import Chercher, Trouve, trouver
from app.droits.catalogue import Droit, DroitMalDeclareError
from app.droits.modeles import LECTEUR
from app.module import Module, Recherche
from app.principal import creer_api
from tests.donnees import Adresses, creer_client, creer_role, ouverte
from tests.scene import Scene, connecter
from tests.test_modules import REGLAGES
from tests.test_recherche import TABLE, Patient, patients

__all__ = ["patients"]

ROUTE = "/api/recherche-rapide"


async def chercher(session: AsyncSession, recherche: str, nombre: int) -> list[Trouve]:
    """Cherche des patients, comme le « depot.py » d'un module.

    Args:
        session: Session de la base.
        recherche: Mots à trouver.
        nombre: Nombre de patients, au plus.

    Returns:
        Les patients.
    """
    return await trouver(session, recherche, nombre, nom=Patient.nom, detail=Patient.ville)


def module(nom: str) -> Module:
    """Fabrique un module où l'on cherche des patients.

    Args:
        nom: Son nom, comme « soins ».

    Returns:
        Le module, que le rôle « Lecteur » peut lire.
    """
    droit = Droit(f"{nom}.lire", f"Voir les {nom}", lecture=True)
    recherche = Recherche(f"/{nom}/", droit.nom, chercher)
    return Module(nom.title(), (droit,), APIRouter(), recherche=recherche)


async def ajouter(base: Base, client: object, *fiches: tuple[str, str | None]) -> None:
    """Ajoute des patients.

    Args:
        base: La base ouverte.
        client: Identifiant de leur client.
        *fiches: Nom et ville de chacun.
    """
    async with base.session(client) as session:  # pyright: ignore[reportArgumentType]
        for nom, ville in fiches:
            session.add(Patient(nom=nom, ville=ville))
            # L'un après l'autre : leur ordre est celui de leur ajout.
            await session.flush()


@pytest.mark.anyio
async def test_un_nom_passe_avant_le_reste_et_le_dernier_ajoute_avant_les_autres(
    patients: Adresses,
) -> None:
    acme, globex = (creer_client(patients, nom) for nom in ("acme", "globex"))
    async with ouverte(patients.application) as base:
        await ajouter(
            base,
            acme,
            ("Thérèse Koné", "Bouaké"),
            ("Awa Touré", "Korhogo"),
            ("Koffi", "Sainte-Thérèse"),
            ("Marie-Thérèse", None),
            ("Yao", "Thérèse"),
        )
        await ajouter(base, globex, ("Thérèse d'à côté", None))
        async with base.session(acme) as session:
            trouves = await chercher(session, "THERESE", 10)
            assert [(trouve.nom, trouve.detail) for trouve in trouves] == [
                ("Marie-Thérèse", None),
                ("Thérèse Koné", "Bouaké"),
                ("Yao", "Thérèse"),
                ("Koffi", "Sainte-Thérèse"),
            ]
            assert await chercher(session, "therese", 2) == trouves[:2]
            # Un mot dans le nom, l'autre dans la ville.
            assert [trouve.nom for trouve in await chercher(session, "bouake kone", 2)] == [
                "Thérèse Koné"
            ]
            sans_detail = await trouver(session, "bouake", 2, nom=Patient.nom)
            assert sans_detail == [Trouve(trouves[1].id, "Thérèse Koné")]


@pytest.mark.anyio
async def test_ni_la_corbeille_ni_un_champ_reserve_ne_se_lisent_ici(patients: Adresses) -> None:
    acme = creer_client(patients, "acme")
    async with ouverte(patients.application) as base:
        await ajouter(base, acme, ("Thérèse", "Bouaké"), ("Thérèse la jetée", None))
        async with base.session(acme) as session:
            jetee = (await chercher(session, "jetee", 1))[0]
            assert await jeter(session, Patient, jetee.id, 1)
        # Réservé après coup, le champ est encore donné à « detail ».
        base.reserves = {"patients.ville": f"{TABLE}.ville"}
        async with base.session(acme) as session:
            trouves = await chercher(session, "therese", 5)
            assert [(trouve.nom, trouve.detail) for trouve in trouves] == [("Thérèse", None)]


async def _se_tromper(session: AsyncSession, recherche: str, nombre: int) -> list[Trouve]:
    """Cherche avec une requête fausse.

    Args:
        session: Session de la base.
        recherche: Mots à trouver.
        nombre: Nombre d'éléments.

    Returns:
        Rien : PostgreSQL refuse.
    """
    await session.execute(sa.text("select * from une_table_oubliee"))
    return [Trouve(UUID(int=nombre), recherche)]


async def _trainer(session: AsyncSession, recherche: str, nombre: int) -> list[Trouve]:
    """Cherche trop longtemps.

    Args:
        session: Session de la base.
        recherche: Mots à trouver.
        nombre: Nombre d'éléments.

    Returns:
        Rien : PostgreSQL arrête la requête.
    """
    await session.execute(sa.text("select pg_sleep(20)"))
    return [Trouve(UUID(int=nombre), recherche)]


async def _planter(session: AsyncSession, recherche: str, nombre: int) -> list[Trouve]:
    """Cherche avec une erreur de code.

    Args:
        session: Session de la base.
        recherche: Mots à trouver.
        nombre: Nombre d'éléments.

    Raises:
        KeyError: Toujours.
    """
    raise KeyError(session, recherche, nombre)


@pytest.mark.parametrize("fautif", [_se_tromper, _trainer, _planter])
def test_un_module_en_panne_ne_prive_pas_des_autres(
    patients: Adresses,
    scene: Scene,
    fautif: Chercher,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert patients
    monkeypatch.setattr(recherche_rapide, "DUREE", 1)
    scene.inscrire(role=LECTEUR)
    scene.faire(lambda base: ajouter(base, scene.acme, ("Koné", None)))
    visites = module("visites")
    casse = replace(visites, recherche=Recherche("/visites/", "visites.lire", fautif))
    # Le premier : ce qu'il laisse ne doit pas gêner le suivant.
    with scene.ouvrir(modules=(casse, module("soins"))) as visite:
        connecter(visite)
        rendu = visite.get(ROUTE, params={"recherche": "kone"}).json()
    assert noms(rendu["modules"]) == {"Soins": (["Koné"], False)}
    assert (rendu["cherches"], rendu["absents"]) == (["Soins"], ["Visites"])
    assert "le module « Visites » n'a pas pu répondre" in caplog.text


def noms(modules: Sequence[dict[str, object]]) -> dict[object, tuple[list[object], object]]:
    """Résume une réponse.

    Args:
        modules: Ses modules.

    Returns:
        Par titre de module, les noms trouvés, puis s'il y en a d'autres.
    """
    return {
        module["titre"]: ([element["nom"] for element in module["elements"]], module["suite"])  # pyright: ignore[reportGeneralTypeIssues, reportUnknownVariableType, reportIndexIssue]
        for module in modules
    }


def test_une_demande_cherche_dans_les_modules_que_la_personne_peut_lire(
    patients: Adresses, scene: Scene
) -> None:
    assert patients
    scene.inscrire(role=LECTEUR)
    # Un rôle qui ne donne aucun droit.
    aucun = scene.faire(lambda base: creer_role(base, scene.acme, "Aucun"))
    scene.inscrire("koffi@exemple.ci", role=aucun)
    scene.faire(lambda base: ajouter(base, scene.acme, *[(f"Koné {n}", None) for n in range(4)]))
    scene.faire(lambda base: ajouter(base, scene.acme, *[(f"Yao {n}", None) for n in range(3)]))
    scene.faire(lambda base: ajouter(base, scene.globex, ("Koné, chez Globex", None)))
    muet = replace(module("muets"), recherche=None)
    soins, visites = module("soins"), module("visites")
    with scene.ouvrir(modules=(soins, muet, visites)) as visite:
        assert visite.get(ROUTE, params={"recherche": "kone"}).status_code == 401
        connecter(visite)
        trouve = visite.get(ROUTE, params={"recherche": " kone "}).json()["modules"]
        attendus = (["Koné 3", "Koné 2", "Koné 1"], True)
        assert noms(trouve) == {"Soins": attendus, "Visites": attendus}
        assert [module["adresse"] for module in trouve] == ["/soins/", "/visites/"]
        yao = visite.get(ROUTE, params={"recherche": "yao"}).json()["modules"]
        assert noms(yao)["Soins"] == (["Yao 2", "Yao 1", "Yao 0"], False)
        # Ni rien, ni des espaces, ni une seule lettre ne montrent toute la base.
        rendu = visite.get(ROUTE, params={"recherche": "absent"}).json()
        assert rendu == {"modules": [], "cherches": ["Soins", "Visites"], "absents": []}
        assert visite.get(ROUTE, params={"recherche": "   "}).json()["modules"] == []
        for refuse in ({}, {"recherche": "k"}, {"recherche": "k" * 201}, {"recherche": "a\0b"}):
            assert visite.get(ROUTE, params=refuse).status_code == 422
    with scene.ouvrir(modules=(soins,)) as visite:
        connecter(visite, "koffi@exemple.ci")
        rendu = visite.get(ROUTE, params={"recherche": "kone"}).json()
        assert rendu == {"modules": [], "cherches": [], "absents": []}


def test_chercher_avec_un_droit_que_personne_ne_declare_empeche_de_demarrer() -> None:
    soins = module("soins")
    with pytest.raises(DroitMalDeclareError, match=r"du module Soins .* « soins\.lire »"):
        creer_api(REGLAGES, modules=[replace(soins, droits=())])
