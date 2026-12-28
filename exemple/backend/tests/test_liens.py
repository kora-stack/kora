"""Liens entre deux modules, sur un vrai PostgreSQL."""

from collections.abc import Collection
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.corbeille import jeter
from app.base.liens import (
    ABSENT,
    INTERDIT,
    Lien,
    designer,
    lire_les_noms,
    nommer,
    verifier,
)
from app.base.tables import creer_table_du_client, relier
from app.saisie import SaisieRefuseeError
from tests.charge import compter
from tests.donnees import Adresses, creer_client, en_transaction, jouer, ouverte
from tests.test_corbeille import Document, ajouter, chez, documents

__all__ = ["documents"]


class Page(BaseModel):
    """Une page, qui désigne un document et peut en citer un autre.

    Attributes:
        document: Le document.
        source: Celui qu'elle cite.
    """

    document: UUID
    source: UUID | None = None


async def trouver(session: AsyncSession, id: UUID) -> Document | None:
    """Trouve un document, comme le « public.py » d'un module.

    Args:
        session: Session de la base.
        id: Son identifiant.

    Returns:
        Le document, ou None.
    """
    return await session.scalar(sa.select(Document).where(Document.id == id))


async def nommer_les_documents(session: AsyncSession, ids: Collection[UUID]) -> dict[UUID, str]:
    """Nomme des documents, comme le « public.py » d'un module.

    Args:
        session: Session de la base.
        ids: Leurs identifiants.

    Returns:
        Les noms.
    """
    return await nommer(session, Document, Document.nom, ids, "supprimé")


LIEN = Lien(trouver, nommer_les_documents, "documents.lire")
LIENS = {"document": LIEN, "source": LIEN}


def tout(_droit: str) -> bool:
    """Donne tous les droits.

    Args:
        _droit: Non lu.

    Returns:
        Vrai.
    """
    return True


@pytest.mark.anyio
async def test_les_noms_d_une_page_viennent_d_une_requete(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base, chez(base, acme) as session:
        a, b, c = await ajouter(session, "a", "b", "c")
        pages = [Page(document=a, source=b), Page(document=c), Page(document=a)]
        with compter() as travail:
            noms = await lire_les_noms(session, LIENS, pages)
        assert noms == [
            {"document": "a", "source": "b"},
            {"document": "c", "source": None},
            {"document": "a", "source": None},
        ]
        assert travail.requetes == 1
        # Hors de la portée de la personne, la base ne le donne pas : la page le dit.
        [caches] = await lire_les_noms(session, LIENS, [Page(document=uuid7())])
        assert caches == {"document": "(non visible)", "source": None}
        with compter() as travail:
            assert await lire_les_noms(session, LIENS, []) == []
        assert travail.requetes == 0


@pytest.mark.anyio
async def test_un_element_supprime_garde_son_nom(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    async with ouverte(documents.application) as base:
        async with chez(base, acme) as session:
            a, b = await ajouter(session, "a", "b")
            await jeter(session, Document, b, 1)
            noms = await nommer_les_documents(session, [a, b, uuid7()])
            assert noms == {a: "a", b: "b (supprimé)"}
            # La corbeille est refermée.
            assert await trouver(session, b) is None
        async with chez(base, globex) as session:
            assert await nommer_les_documents(session, [a, b]) == {}


@pytest.mark.anyio
async def test_un_nom_ecrit_mene_a_l_element_qui_le_porte(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    async with ouverte(documents.application) as base:
        async with chez(base, globex) as session:
            await ajouter(session, "Koffi")
        async with chez(base, acme) as session:
            awa, awa_sans, awa_bis, kone, jete = await ajouter(
                session, "Awa Traoré", "Awa Traore", "AWA TRAORÉ", "L'œuvre d’Koné", "Parti"
            )
            await jeter(session, Document, jete, 1)
            ecrits = ["Awa Traoré", "awa traoré", "l'oeuvre d'kone", "Parti", "Koffi", "%", ""]
            with compter() as travail:
                trouves = await designer(session, Document, Document.nom, ecrits)
            assert trouves == {
                # Le nom exact, puisqu'un seul le porte.
                "Awa Traoré": [awa],
                "awa traoré": [awa, awa_sans, awa_bis],
                "l'oeuvre d'kone": [kone],
            }
            assert travail.requetes == 1
            assert await designer(session, Document, Document.nom, []) == {}


@pytest.mark.anyio
async def test_un_lien_mene_a_un_element_du_client_en_place(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    async with ouverte(documents.application) as base:
        async with chez(base, globex) as session:
            (ailleurs,) = await ajouter(session, "x")
        async with chez(base, acme) as session:
            a, jete = await ajouter(session, "a", "b")
            await jeter(session, Document, jete, 1)
            await verifier(session, tout, LIENS, Page(document=a))
            for mauvais in (ailleurs, jete, uuid7()):
                with pytest.raises(SaisieRefuseeError) as refus:
                    await verifier(session, tout, LIENS, Page(document=mauvais, source=mauvais))
                assert refus.value.refus == {"document": ABSENT, "source": ABSENT}
            # Déjà en place, le lien vers un élément supprimé depuis ne gêne pas une correction.
            saisie = Page(document=jete, source=a)
            await verifier(session, tout, LIENS, saisie, {"document": jete, "source": None})


@pytest.mark.anyio
async def test_choisir_un_element_demande_le_droit_de_le_voir(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    async with ouverte(documents.application) as base, chez(base, acme) as session:
        a, b = await ajouter(session, "a", "b")
        demandes: list[str] = []

        def rien(droit: str) -> bool:
            """Ne donne aucun droit.

            Args:
                droit: Le droit demandé.

            Returns:
                Faux.
            """
            demandes.append(droit)
            return False

        avant = {"document": a, "source": None}
        await verifier(session, rien, LIENS, Page(document=a), avant)
        assert demandes == []
        with pytest.raises(SaisieRefuseeError) as refus:
            await verifier(session, rien, LIENS, Page(document=b), avant)
        assert (refus.value.refus, demandes) == ({"document": INTERDIT}, ["documents.lire"])


def creer_les_citations() -> None:
    """Crée une table qui désigne deux documents."""
    creer_table_du_client(
        "citations_de_test",
        sa.Column("document", sa.Uuid, nullable=False),
        sa.Column("source", sa.Uuid),
    )
    for champ in ("document", "source"):
        relier("citations_de_test", champ, "documents_de_test")


@pytest.mark.anyio
async def test_la_base_refuse_l_element_d_un_autre_client(documents: Adresses) -> None:
    jouer(documents, creer_les_citations)
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    ajout = sa.text(
        "insert into citations_de_test (id, document, source)"
        " values (gen_random_uuid(), :document, :source)"
    )
    async with ouverte(documents.application) as base:
        async with chez(base, globex) as session:
            (ailleurs,) = await ajouter(session, "x")
        async with chez(base, acme) as session:
            (ici,) = await ajouter(session, "a")
            await session.execute(ajout, {"document": ici, "source": None})
        for document, source in ((ailleurs, None), (ici, ailleurs), (ici, uuid7())):
            with pytest.raises(IntegrityError):
                async with chez(base, acme) as session:
                    await session.execute(ajout, {"document": document, "source": source})


def test_chaque_lien_a_son_index(documents: Adresses) -> None:
    # Sans lui, vider la corbeille des clients lirait toutes les factures.
    jouer(documents, creer_les_citations)
    lecture = sa.text("select indexdef from pg_indexes where tablename = 'citations_de_test'")
    index = en_transaction(documents, lambda base: base.scalars(lecture).all())
    for champ in ("document", "source"):
        assert sum(f"(tenant_id, {champ})" in definition for definition in index) == 1
