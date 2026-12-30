"""Circuits qui suivent un choix et une somme : « Matériel » a ses limites, « Voyage » non."""

import importlib
from collections.abc import Generator
from dataclasses import replace
from decimal import Decimal
from types import ModuleType
from typing import Any
from uuid import UUID

import pytest
from alembic import op
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.migrer import DOSSIER
from app.circuits.circuit import Circuit
from app.circuits.demandes import dire_ce_qui_manque
from app.circuits.modeles import VersionDuCircuit
from app.droits.catalogue import DroitMalDeclareError
from app.module import Module
from app.principal import creer_api
from tests.attaques import envoyer, existants, ordinaire
from tests.conformite import operations
from tests.donnees import Adresses, Horloge, jouer
from tests.scene import Scene
from tests.test_circuits import CIRCUIT, Depense
from tests.test_circuits_routes import (
    A_PORTEE,
    CIRCUITS,
    DEMANDES,
    ELEMENTS,
    MODULE,
    TABLE,
    VALIDATION,
    Clinique,
    etape,
    ouvrir_la_clinique,
    tranche,
)
from tests.test_modules import REGLAGES

# La table d'exemple n'a pas de liste : « objet » en tient lieu.
DEUX = replace(
    CIRCUIT,
    champ="objet",
    libelle="Type",
    choix={"materiel": "Matériel", "voyage": "Voyage"},
    somme="montant",
    libelle_somme="Montant",
)


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare une clinique dont les dépenses suivent leur type, puis leur montant.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique, son circuit déjà réglé.
    """
    module = replace(MODULE, circuit=DEUX)
    with ouvrir_la_clinique(base_a_jour, scene, horloge, module=module) as prete:
        prete.regler(*regles(prete))
        yield prete


@pytest.mark.parametrize(
    "circuit",
    [CIRCUIT, replace(DEUX, somme="", libelle_somme=""), DEUX],
    ids=["somme", "liste", "deux"],
)
def test_les_attaques_partent_d_une_saisie_juste(
    base_a_jour: Adresses, scene: Scene, horloge: Horloge, circuit: Circuit
) -> None:
    # Refusée d'entrée, une saisie d'exemple arrêterait les pièges avant le code qu'ils visent.
    module = replace(MODULE, circuit=circuit)
    routes = {f"{o.methode} {o.chemin.removeprefix(VALIDATION)}": o for o in operations()}
    with ouvrir_la_clinique(base_a_jour, scene, horloge, module=module) as c:
        visite = c["mariam"]
        for nom in (
            "PUT /circuits/{module}",
            "POST /circuits/{module}/essai",
            "POST /remplacements",
        ):
            # Deux fois : la seconde part de ce que la première a changé.
            for _ in range(2):
                reponse = envoyer(visite, ordinaire(routes[nom], existants(visite, routes[nom])))
                assert reponse.is_success, f"{nom} : {reponse.text}"


def regles(c: Clinique) -> list[dict[str, Any]]:
    """Écrit le circuit : Awa jusqu'à 100 000 F de matériel, Mariam aussi au-delà, et les voyages.

    Args:
        c: La clinique.

    Returns:
        Les tranches, comme la page les enverrait.
    """
    caisse, direction = etape("Caisse", roles=(c.caisse,)), etape("Direction", c.comptes["mariam"])
    return [
        tranche(caisse, jusqu_a="100000") | {"valeur": "materiel"},
        tranche(caisse, direction) | {"valeur": "materiel"},
        tranche(direction) | {"valeur": "voyage"},
    ]


def saisir(c: Clinique, genre: str, montant: int | None) -> UUID:
    """Ajoute une dépense, au nom de Koffi.

    Args:
        c: La clinique.
        genre: Son type.
        montant: Son montant.

    Returns:
        Son identifiant.
    """

    async def ajouter(session: AsyncSession) -> UUID:
        """Ajoute la ligne.

        Args:
            session: Session de Koffi.

        Returns:
            Son identifiant.
        """
        ligne = Depense(objet=genre, montant=None if montant is None else Decimal(montant))
        session.add(ligne)
        await session.flush()
        return ligne.id

    return c.par("koffi", ajouter)


@pytest.mark.parametrize(
    ("genre", "montant", "etapes"),
    [
        ("materiel", 100_000, ["Caisse"]),
        ("materiel", 100_001, ["Caisse", "Direction"]),
        ("voyage", 10, ["Direction"]),
    ],
)
def test_le_type_et_le_montant_choisissent_qui_valide(
    c: Clinique, genre: str, montant: int, etapes: list[str]
) -> None:
    depense = saisir(c, genre, montant)
    somme = {"champ": "Montant", "valeur": f"{montant}.00"}
    vue = c["koffi"].get(f"{ELEMENTS}/{depense}").json()
    assert (vue["champ"], vue["valeur"], vue["choix"]) == ("Type", DEUX.choix[genre], True)
    assert vue["somme"] == somme
    demande = c.envoyer("koffi", depense).json()
    assert demande["etapes"] == etapes
    assert (demande["valeur"], demande["somme"]) == (DEUX.choix[genre], somme)
    qui = "awa" if etapes[0] == "Caisse" else "mariam"
    [ligne] = c[qui].get(DEMANDES).json()["elements"]
    assert (ligne["valeur"], ligne["somme"]) == (DEUX.choix[genre], somme)


def test_un_montant_vide_ne_bloque_que_s_il_sert(c: Clinique) -> None:
    voyage, achat = saisir(c, "voyage", None), saisir(c, "materiel", None)
    vue = c["koffi"].get(f"{ELEMENTS}/{voyage}").json()
    vide = {"champ": "Montant", "valeur": None}
    assert (vue["somme"], vue["somme_a_remplir"]) == (vide, False)
    demande = c.envoyer("koffi", voyage).json()
    # Resté vide, et non zéro : la fiche ne dit pas un prix que personne n'a donné.
    assert (demande["etapes"], demande["somme"]) == (["Direction"], vide)
    assert c["koffi"].get(f"{ELEMENTS}/{achat}").json()["somme_a_remplir"] is True
    refuser_sans_montant(c, achat, "Matériel")
    # Le client ajoute une limite aux voyages : les suivants demandent un montant.
    petit = tranche(etape("Caisse", roles=(c.caisse,)), jusqu_a="1000") | {"valeur": "voyage"}
    c.regler(*regles(c)[:2], petit, regles(c)[2], version=1)
    refuser_sans_montant(c, saisir(c, "voyage", None), "Voyage")
    # La demande en cours garde ses étapes, et va au bout.
    assert c.decider("mariam", demande["id"]).json()["etat"] == "validee"


def test_un_plafond_demande_un_montant_meme_sans_limite(c: Clinique) -> None:
    plafonnee = etape("Direction", c.comptes["mariam"], sa_saisie="plafond", plafond="50000")
    c.regler(*regles(c)[:2], tranche(plafonnee) | {"valeur": "voyage"}, version=1)
    refuser_sans_montant(c, saisir(c, "voyage", None), "Voyage")


def la_migration() -> ModuleType:
    """Trouve la migration qui ajoute la somme, quel que soit son numéro dans ce projet.

    Returns:
        Le module de la migration.
    """
    (fichier,) = (DOSSIER / "versions").glob("*_somme_d_un_circuit.py")
    return importlib.import_module(f"app.migrations.versions.{fichier.stem}")


def test_une_demande_d_avant_la_somme_va_au_bout(c: Clinique) -> None:
    demande = c.envoyer("koffi", saisir(c, "materiel", 800_000)).json()

    # La demande est partie avant que la colonne existe : la migration se défait, puis se refait.
    migration = la_migration()
    jouer(c.scene.adresses, migration.downgrade)
    jouer(c.scene.adresses, migration.upgrade)
    vue = c["awa"].get(f"{DEMANDES}/{demande['id']}").json()
    assert vue["somme"] == {"champ": "Montant", "valeur": None}
    assert c.decider("awa", demande["id"]).json()["etape"] == 2
    assert c.decider("mariam", demande["id"], numero=2).json()["etat"] == "validee"


def test_une_demande_partie_selon_son_montant_garde_son_plafond(c: Clinique) -> None:
    # Le circuit ne suivait que le montant : la demande le garde à la place d'un choix.
    seul = etape("Direction", c.comptes["koffi"], sa_saisie="plafond", plafond="50000")
    c.regler(*(tranche(seul) | {"valeur": genre} for genre in DEUX.choix), version=1)
    demandes = {
        montant: c.envoyer("koffi", saisir(c, "materiel", montant)).json()["id"]
        for montant in (40_000, 60_000)
    }
    jouer(
        c.scene.adresses,
        lambda: op.execute(f"select set_config('kora.tenant', '{c.scene.acme}', true)"),
        lambda: op.execute(
            "update demandes_de_validation set valeur = montant::text, montant = null"
        ),
    )
    vue = c["koffi"].get(f"{DEMANDES}/{demandes[40_000]}").json()
    assert (vue["champ"], vue["valeur"], vue["choix"]) == ("Montant", "40000.00", False)
    assert vue["somme"] is None
    [ligne] = c["koffi"].get(DEMANDES).json()["elements"]
    assert (ligne["champ"], ligne["valeur"], ligne["choix"]) == ("Montant", "40000.00", False)
    assert ligne["somme"] is None
    assert c.decider("koffi", demandes[40_000]).json()["etat"] == "validee"
    # Le plafond compte encore.
    assert c.decider("koffi", demandes[60_000]).status_code == 403


def test_un_document_ne_manque_qu_au_dela_de_sa_limite(c: Clinique) -> None:
    def manquants(montant: int | None) -> list[str]:
        """Lit les documents qu'il faudrait joindre à un achat.

        Args:
            montant: Son montant.

        Returns:
            Leurs champs.
        """

        async def lire(session: AsyncSession) -> list[str]:
            """Lit l'élément, puis ce qui manque.

            Args:
                session: Session de Koffi.

            Returns:
                Leurs champs.
            """
            ligne = Depense(objet="materiel", montant=montant and Decimal(montant))
            session.add(ligne)
            await session.flush()
            return [*await dire_ce_qui_manque(session, avec_devis, ligne)]

        return c.par("koffi", lire)

    avec_devis = replace(DEUX, documents={"devis": "Devis"})
    petite, grande = regles(c)[:2]
    exigeante = etape("Direction", c.comptes["mariam"], document="devis")

    async def regler(session: AsyncSession) -> None:
        """Règle un circuit dont seule la grande étape exige un devis.

        Args:
            session: Session de Mariam.
        """
        session.add(
            VersionDuCircuit(
                module=TABLE,
                numero=2,
                regles=[petite, grande | {"etapes": [exigeante]}, regles(c)[2]],
            )
        )

    c.par("mariam", regler)
    assert manquants(100_000) == []
    assert manquants(100_001) == ["devis"]
    # Sans montant, rien ne dit encore par quelles étapes l'achat passera.
    assert manquants(None) == []


def refuser_sans_montant(c: Clinique, depense: UUID, choix: str) -> None:
    """Contrôle qu'un envoi est refusé parce que le montant manque, et qu'il dit pourquoi.

    Args:
        c: La clinique.
        depense: L'élément envoyé.
        choix: Nom de son type, que la phrase doit citer.
    """
    refusee = c.envoyer("koffi", depense)
    assert refusee.status_code == 422
    [erreur] = refusee.json()["erreurs"]
    assert erreur["champ"] == "body.montant"
    assert erreur["message"] == f"Remplissez-le : pour « {choix} », il dit qui valide."


def test_le_plafond_compare_la_somme_et_non_le_choix(c: Clinique) -> None:
    seule = etape("Direction", c.comptes["mariam"], sa_saisie="plafond", plafond="50000")
    c.regler(*regles(c)[:2], tranche(seule) | {"valeur": "voyage"}, version=1)

    async def ajouter(session: AsyncSession) -> tuple[UUID, UUID]:
        """Ajoute deux voyages, au nom de Mariam.

        Args:
            session: Session de Mariam.

        Returns:
            Le petit, puis le grand.
        """
        petit, grand = (Depense(objet="voyage", montant=Decimal(m)) for m in (50_000, 50_001))
        session.add_all([petit, grand])
        await session.flush()
        return petit.id, grand.id

    petit, grand = c.par("mariam", ajouter)
    assert "valide" in c.envoyer("mariam", petit).json()["gestes"]
    trop = c.envoyer("mariam", grand).json()
    assert "valide" not in trop["gestes"]
    assert "dépasse" in trop["refus"]
    # Elle seule dirige : la page « Circuits » prévient que ses grands voyages resteraient bloqués.
    [bloquee] = c["mariam"].get(f"{VALIDATION}/blocages").json()["etapes"]
    assert (bloquee["etape"], bloquee["auteurs"]) == ("Direction", ["Mariam"])


def test_l_essai_demande_les_deux(c: Clinique) -> None:
    [circuit] = c["mariam"].get(CIRCUITS).json()["circuits"]
    assert (circuit["champ"], circuit["somme"]) == ("Type", "Montant")
    adresse, corps = f"{CIRCUITS}/{TABLE}/essai", {"tranches": regles(c), "compte": None}

    def essayer(**champs: Any) -> Any:  # noqa: ANN401
        """Essaie le circuit.

        Args:
            **champs: Le type et le montant imaginés.

        Returns:
            La réponse, lue.
        """
        return c["mariam"].post(adresse, json=corps | champs).json()

    assert [e["nom"] for e in essayer(valeur="materiel", montant="100001")] == [
        "Caisse",
        "Direction",
    ]
    assert [e["nom"] for e in essayer(valeur="voyage", montant="5")] == ["Direction"]
    assert [e["nom"] for e in essayer(valeur="voyage")] == ["Direction"]
    assert essayer(valeur="materiel")["erreurs"][0]["champ"] == "body.montant"
    assert essayer(valeur="voyage", montant="0.001")["erreurs"][0]["champ"] == "body.montant"


def test_un_seul_critere_devient_deux_puis_redevient_un(c: Clinique) -> None:
    """Rien de ce qui est déjà réglé ou envoyé ne se perd quand le module change.

    Args:
        c: La clinique.
    """
    avant = replace(DEUX, somme="", libelle_somme="")
    depense = saisir(c, "materiel", 800_000)
    demande = c.envoyer("koffi", depense).json()
    with c.scene.ouvrir(modules=(replace(MODULE, circuit=avant),)) as visite:
        visite.cookies = c.cookies["mariam"]
        # La demande garde sa somme. Un nouvel envoi suit les étapes les plus exigeantes.
        garde = visite.get(f"{DEMANDES}/{demande['id']}").json()
        assert garde["somme"] == {"champ": "Montant", "valeur": "800000.00"}
        [circuit] = visite.get(CIRCUITS).json()["circuits"]
        assert circuit["somme"] is None
        petite = visite.post(f"{ELEMENTS}/{saisir(c, 'materiel', 5)}", params={"version": 1})
        assert petite.json()["etapes"] == ["Caisse", "Direction"]
        assert petite.json()["somme"] is None
        par_type = [regles(c)[0] | {"jusqu_a": None}, regles(c)[2]]
        corps = {"version": 1, "tranches": par_type}
        assert visite.put(f"{CIRCUITS}/{TABLE}", json=corps).status_code == 200
        inutile = {"tranches": par_type, "valeur": "voyage", "montant": "5", "compte": None}
        refus = visite.post(f"{CIRCUITS}/{TABLE}/essai", json=inutile).json()
        assert refus["erreurs"][0]["champ"] == "body.montant"
    # Réglé selon le type seul, le circuit vaut encore quand la somme compte aussi.
    assert c.envoyer("koffi", saisir(c, "materiel", 800_000)).json()["etapes"] == ["Caisse"]


@pytest.mark.parametrize(
    ("circuit", "raison"),
    [
        (replace(CIRCUIT, somme="montant", libelle_somme="Montant"), "complète une liste"),
        (replace(DEUX, libelle_somme=""), "libelle_somme"),
        (replace(DEUX, somme="prix"), "n'a pas de champ « prix »"),
        (replace(DEUX, somme="taux"), "n'est pas une somme d'argent"),
    ],
)
def test_une_somme_mal_declaree_empeche_de_demarrer(circuit: Circuit, raison: str) -> None:
    with pytest.raises(DroitMalDeclareError, match=raison):
        creer_api(REGLAGES, modules=[Module("Dépenses", A_PORTEE, APIRouter(), circuit=circuit)])
