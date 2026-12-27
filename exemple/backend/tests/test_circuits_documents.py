"""Document exigé par une étape : demandé à l'envoi, gardé ensuite, et choisi dans le réglage."""

from collections.abc import Generator
from dataclasses import replace
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge as montre
from app.base.modeles import Modele
from app.base.verrous import VerrouilleError
from app.circuits.circuit import Circuit
from app.circuits.regles import Etape, Regles, Tranche, ecrire
from app.circuits.tables import verrouiller_avec
from app.droits.catalogue import Droit, DroitMalDeclareError
from app.fichiers.champ import Champ
from app.fichiers.modeles import LigneFichier
from app.fichiers.tables import Joint, creer_les_fichiers
from app.module import Module
from app.principal import creer_api
from tests.donnees import Adresses, Horloge
from tests.scene import Scene
from tests.test_circuits import CIRCUIT, DROITS
from tests.test_circuits_routes import (
    A_PORTEE,
    CIRCUITS,
    ELEMENTS,
    TABLE,
    Clinique,
    etape,
    ouvrir_la_clinique,
    poser,
    tranche,
)
from tests.test_modules import REGLAGES

DETAIL = f"fichiers_de_{TABLE}"
DEVIS, PHOTO = Champ(f"{TABLE}.devis"), Champ(f"{TABLE}.photo")


class FichierDeDepense(Joint, Modele):
    """Un fichier joint à une dépense."""

    __tablename__ = DETAIL


AVEC_DEVIS = replace(
    CIRCUIT, documents={"devis": "Devis", "photo": "Photo du reçu"}, fichiers=FichierDeDepense
)


def poser_avec_des_fichiers() -> None:
    """Fait ce que ferait la migration d'un module qui reçoit des fichiers et suit un circuit."""
    poser()
    creer_les_fichiers(TABLE)
    verrouiller_avec(DETAIL, TABLE, colonne="element_id")


@pytest.fixture(name="c")
def clinique(base_a_jour: Adresses, scene: Scene, horloge: Horloge) -> Generator[Clinique]:
    """Prépare une clinique où Mariam veut un devis au-delà de 100 000 F.

    Args:
        base_a_jour: Adresses de la base.
        scene: L'application.
        horloge: L'heure du test.

    Yields:
        La clinique. Awa valide d'abord, puis Mariam au-delà de 100 000 F.
    """
    module = Module("Dépenses", A_PORTEE, APIRouter(), circuit=AVEC_DEVIS)
    with ouvrir_la_clinique(
        base_a_jour, scene, horloge, tables=poser_avec_des_fichiers, module=module
    ) as prete:
        caisse = etape("Caisse", roles=(prete.caisse,))
        prete.regler(
            tranche(caisse, jusqu_a="100000"),
            tranche(caisse, etape("Direction", prete.comptes["mariam"], document="devis")),
        )
        yield prete


def joindre(c: Clinique, depense: UUID, champ: str = "devis") -> None:
    """Joint un fichier à une dépense, au nom de Koffi.

    Args:
        c: La clinique.
        depense: La dépense.
        champ: Champ qui le reçoit.
    """

    async def ajouter(session: AsyncSession) -> None:
        """Ajoute le fichier, puis son lien.

        Args:
            session: Session de Koffi.
        """
        fichier = LigneFichier(
            champ=f"{TABLE}.{champ}",
            nom="devis.pdf",
            genre="application/pdf",
            taille=10,
            empreinte="0" * 64,
            envoye_par=c.comptes["koffi"].id,
            envoye_le=montre.maintenant(),
        )
        session.add(fichier)
        await session.flush()
        session.add(
            FichierDeDepense(
                element_id=depense, champ=champ, rang=0, fichier_id=fichier.id, nom=fichier.nom
            )
        )

    c.par("koffi", ajouter)


def manquants(c: Clinique, depense: UUID) -> list[dict[str, str]]:
    """Lit ce que la page demande de joindre avant l'envoi.

    Args:
        c: La clinique.
        depense: La dépense.

    Returns:
        Les documents, avec l'étape qui les exige.
    """
    return c["koffi"].get(f"{ELEMENTS}/{depense}").json()["manquants"]


def test_sans_le_devis_la_depense_ne_part_pas(c: Clinique) -> None:
    depense = c.saisir(montant=800_000)
    assert manquants(c, depense) == [{"nom": "Devis", "etape": "Direction"}]
    refus = c.envoyer("koffi", depense)
    assert refus.status_code == 422
    (erreur,) = refus.json()["erreurs"]
    assert erreur["champ"] == "body.devis"
    assert "« Direction »" in erreur["message"]
    # Un fichier dans un autre champ ne compte pas.
    joindre(c, depense, "photo")
    assert c.envoyer("koffi", depense).status_code == 422
    joindre(c, depense)
    assert manquants(c, depense) == []
    assert c.envoyer("koffi", depense).status_code == 201


def test_seules_les_etapes_de_la_depense_comptent(c: Clinique) -> None:
    petite = c.saisir(montant=5_000)
    assert manquants(c, petite) == []
    assert c.envoyer("koffi", petite).status_code == 201


def test_le_devis_ne_se_retire_plus_une_fois_envoye(c: Clinique) -> None:
    depense = c.saisir(montant=800_000)
    joindre(c, depense)
    demande = c.envoyer("koffi", depense).json()["id"]

    async def retirer(session: AsyncSession) -> None:
        """Retire tous les fichiers de la dépense.

        Args:
            session: Session de Koffi.
        """
        await session.execute(
            sa.delete(FichierDeDepense).where(FichierDeDepense.element_id == depense)
        )

    with pytest.raises(VerrouilleError):
        c.par("koffi", retirer)
    # Renvoyée, elle se corrige : sans devis, elle ne repart pas.
    assert c.decider("awa", demande, "renvoie", motif="Mauvais devis.").status_code == 200
    c.par("koffi", retirer)
    assert manquants(c, depense) == [{"nom": "Devis", "etape": "Direction"}]
    assert c.envoyer("koffi", depense).status_code == 422


def test_un_devis_exige_deux_fois_ne_se_demande_qu_une(c: Clinique) -> None:
    c.regler(
        tranche(
            etape("Caisse", roles=(c.caisse,), document="devis"),
            etape("Magasin", roles=(c.caisse,), document="photo"),
            etape("Direction", c.comptes["mariam"], document="devis"),
        ),
        version=1,
    )
    assert manquants(c, c.saisir()) == [
        {"nom": "Devis", "etape": "Caisse"},
        {"nom": "Photo du reçu", "etape": "Magasin"},
    ]


def test_le_reglage_montre_et_garde_le_document(c: Clinique) -> None:
    (circuit,) = c["mariam"].get(CIRCUITS).json()["circuits"]
    assert circuit["documents"] == [
        {"valeur": "devis", "nom": "Devis"},
        {"valeur": "photo", "nom": "Photo du reçu"},
    ]
    exiges = [[e["document"] for e in t["etapes"]] for t in circuit["tranches"]]
    assert exiges == [[None], [None, "devis"]]
    faux = tranche(etape("Caisse", roles=(c.caisse,), document="facture"))
    refus = c["mariam"].put(f"{CIRCUITS}/{TABLE}", json={"version": 1, "tranches": [faux]})
    assert refus.json()["erreurs"][0]["champ"] == "body.tranches.0.etapes.0.document"


def test_un_document_que_le_module_ne_recoit_plus_bloque_l_envoi(c: Clinique) -> None:
    ancienne: Regles = (Tranche((Etape("Direction", roles=(c.caisse,), document="contrat"),)),)

    async def regler_autrefois(session: AsyncSession) -> None:
        """Garde une version que le module d'avant acceptait.

        Args:
            session: Session de Mariam.
        """
        await session.execute(
            sa.text(
                "insert into circuits_de_validation (id, module, numero, regles) "
                "values (gen_random_uuid(), :module, 2, :regles)"
            ).bindparams(sa.bindparam("regles", type_=sa.JSON)),
            {"module": TABLE, "regles": ecrire(ancienne)},
        )

    c.par("mariam", regler_autrefois)
    depense = c.saisir()
    refus = c.envoyer("koffi", depense)
    assert (refus.status_code, refus.json()["type"]) == (409, "kora:sans-circuit")
    # Rien à joindre : c'est le réglage qu'il faut corriger.
    assert manquants(c, depense) == []


@pytest.mark.parametrize(
    ("circuit", "droits", "raison"),
    [
        (replace(AVEC_DEVIS, fichiers=None), DROITS, "table des fichiers"),
        # Une autre table échapperait au contrôle qui cherche un verrou sur les fichiers.
        (
            replace(AVEC_DEVIS, fichiers=type("Autre", (), {"__tablename__": "pieces"})),
            DROITS,
            f"« {DETAIL} »",
        ),
        (replace(AVEC_DEVIS, documents={"facture": "Facture"}), DROITS, "« facture »"),
        (
            AVEC_DEVIS,
            (*DROITS, Droit("depenses.devis", "Voir le devis", champ=f"{TABLE}.devis")),
            "ne pourrait pas l'ouvrir",
        ),
    ],
)
def test_un_document_mal_declare_empeche_de_demarrer(
    circuit: Circuit, droits: tuple[Droit, ...], raison: str
) -> None:
    module = Module("Dépenses", droits, APIRouter(), circuit=circuit)
    with pytest.raises(DroitMalDeclareError, match=raison):
        creer_api(REGLAGES, modules=[module])
