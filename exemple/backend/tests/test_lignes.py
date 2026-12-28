"""Lignes d'un élément, sur un vrai PostgreSQL."""

from decimal import Decimal
from uuid import UUID, uuid7

import pytest
import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.base.audit import tenir_le_journal
from app.base.corbeille import jeter, ouvrir_la_corbeille
from app.base.liens import ABSENT, INTERDIT
from app.base.lignes import (
    DEJA_CHOISI,
    DeLElement,
    creer_les_lignes,
    enregistrer_les_lignes,
    lire_les_lignes,
)
from app.base.modeles import Modele
from app.base.portees import dire_les_limites
from app.base.tables import limiter, relier
from app.saisie import SaisieRefuseeError
from tests.charge import compter
from tests.donnees import Adresses, creer_client, creer_compte, jouer, ouverte
from tests.test_audit import lire_chez
from tests.test_corbeille import Document, ajouter, chez, documents
from tests.test_liens import LIEN, tout

__all__ = ["documents"]


class Billet(DeLElement, Modele):
    """Table d'exemple : les billets d'un document.

    Attributes:
        place: La place.
        prix: Son prix.
        source: Un document que le billet désigne.
    """

    __tablename__ = "billets_de_test"

    place: Mapped[str]
    prix: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    source: Mapped[UUID | None]


class Saisie(BaseModel):
    """Un billet, tel que la page l'envoie.

    Attributes:
        id: Celui d'un billet à garder.
        place: La place.
        prix: Son prix.
        source: Le document qu'il désigne.
    """

    id: UUID | None = None
    place: str
    prix: Decimal = Decimal(1000)
    source: UUID | None = None


@pytest.fixture
def billets(documents: Adresses) -> Adresses:
    """Crée la table des billets.

    Args:
        documents: La base, avec la table des documents.

    Returns:
        La même base.
    """

    def creer() -> None:
        """Crée la table, son journal et son lien."""
        creer_les_lignes(
            "billets_de_test",
            sa.Column("place", sa.Text, nullable=False),
            sa.Column("prix", sa.Numeric(14, 2), nullable=False),
            sa.Column("source", sa.Uuid),
            de="documents_de_test",
        )
        relier("billets_de_test", "source", "documents_de_test")
        tenir_le_journal("billets_de_test", nom="place", element="element_id", ignores=("rang",))

    jouer(documents, creer)
    return documents


async def places(session: AsyncSession, element: UUID) -> list[str]:
    """Donne les places d'un document.

    Args:
        session: Session de la base.
        element: Le document.

    Returns:
        Les places, dans l'ordre.
    """
    [lignes] = await lire_les_lignes(session, Billet, [element])
    return [ligne.place for ligne in lignes]


@pytest.mark.anyio
async def test_les_lignes_suivent_la_saisie_et_gardent_leur_identifiant(
    billets: Adresses,
) -> None:
    acme = creer_client(billets, "acme")
    async with ouverte(billets.application) as base:
        async with chez(base, acme) as session:
            (document,) = await ajouter(session, "a")
            saisies = [Saisie(place=place) for place in ("A1", "A2", "A3")]
            await enregistrer_les_lignes(session, Billet, document, "billets", saisies)
            [(a1, a2, a3)] = await lire_les_lignes(session, Billet, [document])
            assert [a1.place, a2.place, a3.place] == ["A1", "A2", "A3"]
            ids = (a1.id, a2.id, a3.id)
        async with chez(base, acme) as session:
            # A3 passe devant, A1 change de prix, A2 s'en va, B1 arrive.
            saisies = [
                Saisie(id=ids[2], place="A3"),
                Saisie(id=ids[0], place="A1", prix=Decimal(1500)),
                Saisie(place="B1"),
            ]
            await enregistrer_les_lignes(session, Billet, document, "billets", saisies)
        async with chez(base, acme) as session:
            [lignes] = await lire_les_lignes(session, Billet, [document])
            assert [(ligne.place, ligne.prix) for ligne in lignes] == [
                ("A3", 1000),
                ("A1", 1500),
                ("B1", 1000),
            ]
            assert [ligne.id for ligne in lignes[:2]] == [ids[2], ids[0]]
        lues = await lire_chez(base, acme, "billets_de_test")
    # A3 a seulement changé de place dans la liste : le journal n'en dit rien.
    assert [(ligne["geste"], ligne["nom"], ligne["element"]) for ligne in lues] == [
        ("ajoute", "A1", document),
        ("ajoute", "A2", document),
        ("ajoute", "A3", document),
        ("supprime", "A2", document),
        ("modifie", "A1", document),
        ("ajoute", "B1", document),
    ]


@pytest.mark.anyio
async def test_une_saisie_ne_touche_que_les_lignes_de_son_element(billets: Adresses) -> None:
    acme, globex = (creer_client(billets, nom) for nom in ("acme", "globex"))
    async with ouverte(billets.application) as base:
        async with chez(base, globex) as session:
            (ailleurs,) = await ajouter(session, "x")
            await enregistrer_les_lignes(session, Billet, ailleurs, "billets", [Saisie(place="X1")])
            [[loin]] = await lire_les_lignes(session, Billet, [ailleurs])
        async with chez(base, acme) as session:
            un, deux = await ajouter(session, "a", "b")
            await enregistrer_les_lignes(session, Billet, un, "billets", [Saisie(place="A1")])
            [[pris]] = await lire_les_lignes(session, Billet, [un])
            # Un billet d'un autre élément, d'un autre client, retiré depuis, ou donné deux fois.
            volees = [Saisie(id=id, place="B") for id in (pris.id, loin.id, uuid7())]
            await enregistrer_les_lignes(session, Billet, deux, "billets", volees)
            [lignes] = await lire_les_lignes(session, Billet, [deux])
            ids = {ligne.id for ligne in lignes}
            assert len(ids) == 3
            assert not ids & {pris.id, loin.id}
            double = [Saisie(id=lignes[0].id, place="C"), Saisie(id=lignes[0].id, place="D")]
            await enregistrer_les_lignes(session, Billet, deux, "billets", double)
            assert await places(session, deux) == ["C", "D"]
            assert await places(session, un) == ["A1"]
            assert await places(session, ailleurs) == []
            # Aucune ligne : l'élément n'en a plus.
            await enregistrer_les_lignes(session, Billet, deux, "billets", [])
            assert await places(session, deux) == []
        async with chez(base, globex) as session:
            assert await places(session, ailleurs) == ["X1"]
        with pytest.raises(ProgrammingError, match="row-level security"):
            async with chez(base, globex) as session:
                await enregistrer_les_lignes(session, Billet, un, "billets", [Saisie(place="X2")])


@pytest.mark.anyio
async def test_les_lignes_d_une_page_viennent_d_une_requete(billets: Adresses) -> None:
    acme = creer_client(billets, "acme")
    async with ouverte(billets.application) as base, chez(base, acme) as session:
        ids = await ajouter(session, "a", "b", "c")
        for rang, id in enumerate(ids[:2]):
            saisies = [Saisie(place=f"{rang}-{n}") for n in range(3)]
            await enregistrer_les_lignes(session, Billet, id, "billets", saisies)
        with compter() as travail:
            lues = await lire_les_lignes(session, Billet, [*reversed(ids)])
        assert travail.requetes == 1
        assert [[ligne.place for ligne in lignes] for lignes in lues] == [
            [],
            ["1-0", "1-1", "1-2"],
            ["0-0", "0-1", "0-2"],
        ]
        with compter() as travail:
            assert await lire_les_lignes(session, Billet, []) == []
        assert travail.requetes == 0


@pytest.mark.anyio
async def test_un_refus_nomme_la_ligne_et_son_champ(billets: Adresses) -> None:
    acme = creer_client(billets, "acme")
    liens = {"source": LIEN}
    async with ouverte(billets.application) as base, chez(base, acme) as session:
        document, bon, jete = await ajouter(session, "a", "b", "c")
        garde = [Saisie(place="A1", source=jete)]
        await enregistrer_les_lignes(session, Billet, document, "billets", garde, liens, tout)
        [[ligne]] = await lire_les_lignes(session, Billet, [document])
        await jeter(session, Document, jete, 1)
        saisies = [
            # Déjà en place, un lien vers un élément supprimé depuis ne gêne pas une correction.
            Saisie(id=ligne.id, place="A1 bis", source=jete),
            Saisie(place="A2", source=bon),
            Saisie(place="A3", source=jete),
        ]
        with pytest.raises(SaisieRefuseeError) as refus:
            await enregistrer_les_lignes(session, Billet, document, "billets", saisies, liens, tout)
        assert refus.value.refus == {"billets.2.source": ABSENT}
        with pytest.raises(SaisieRefuseeError) as refus:
            await enregistrer_les_lignes(
                session, Billet, document, "billets", saisies[:2], liens, lambda _: False
            )
        assert refus.value.refus == {"billets.1.source": INTERDIT}
        await enregistrer_les_lignes(session, Billet, document, "billets", saisies[:2], liens, tout)
        assert await places(session, document) == ["A1 bis", "A2"]


@pytest.mark.anyio
async def test_un_lien_repete_ne_se_cherche_qu_une_fois(billets: Adresses) -> None:
    acme = creer_client(billets, "acme")
    async with ouverte(billets.application) as base, chez(base, acme) as session:
        document, film = await ajouter(session, "a", "film")
        travaux: list[int] = []
        for nombre in (2, 100):
            saisies = [Saisie(place=str(n), source=film if n % 2 else None) for n in range(nombre)]
            with compter() as travail:
                await enregistrer_les_lignes(
                    session, Billet, document, "billets", saisies, {"source": LIEN}, tout
                )
            travaux.append(travail.requetes)
        # La seconde fois retire aussi le billet de la première.
        assert travaux == [3, 4]


class Role(DeLElement, Modele):
    """Table d'exemple : les documents qu'un document réunit, chacun une seule fois.

    Attributes:
        source: Le document réuni.
    """

    __tablename__ = "roles_de_test"

    source: Mapped[UUID]


class Choisi(BaseModel):
    """Un document choisi, tel que la page l'envoie.

    Attributes:
        id: Celui d'une ligne à garder.
        source: Le document.
    """

    id: UUID | None = None
    source: UUID


@pytest.fixture
def roles(documents: Adresses) -> Adresses:
    """Crée la table des documents réunis.

    Args:
        documents: La base, avec la table des documents.

    Returns:
        La même base.
    """

    def creer() -> None:
        """Crée la table et son lien."""
        creer_les_lignes(
            "roles_de_test",
            sa.Column("source", sa.Uuid, nullable=False),
            de="documents_de_test",
            une_fois="source",
        )
        relier("roles_de_test", "source", "documents_de_test")

    jouer(documents, creer)
    return documents


@pytest.mark.anyio
async def test_un_element_ne_se_choisit_qu_une_fois(roles: Adresses) -> None:
    acme = creer_client(roles, "acme")
    async with ouverte(roles.application) as base:
        async with chez(base, acme) as session:
            film, autre, awa, koffi = await ajouter(session, "film", "autre", "awa", "koffi")
            for element in (film, autre):
                await enregistrer_les_lignes(
                    session,
                    Role,
                    element,
                    "roles",
                    [Choisi(source=awa), Choisi(source=koffi)],
                    une_fois="source",
                )
            [(premier, second)] = await lire_les_lignes(session, Role, [film])
            ids = (premier.id, second.id)
        async with chez(base, acme) as session:
            # Chacun prend la place de l'autre, sans changer de ligne.
            saisies = [Choisi(id=ids[0], source=koffi), Choisi(id=ids[1], source=awa)]
            await enregistrer_les_lignes(session, Role, film, "roles", saisies, une_fois="source")
        async with chez(base, acme) as session:
            [lignes] = await lire_les_lignes(session, Role, [film])
            assert [ligne.source for ligne in lignes] == [koffi, awa]
            saisies = [Choisi(source=awa), Choisi(source=koffi), Choisi(source=awa)]
            with pytest.raises(SaisieRefuseeError) as refusee:
                await enregistrer_les_lignes(
                    session, Role, film, "roles", saisies, une_fois="source"
                )
            assert refusee.value.refus == {"roles.2.source": DEJA_CHOISI}


@pytest.mark.anyio
async def test_la_base_refuse_un_doublon_ecrit_a_la_main(roles: Adresses) -> None:
    acme = creer_client(roles, "acme")
    async with ouverte(roles.application) as base:

        async def doubler() -> None:
            """Enregistre deux fois le même, sans le dire à « enregistrer_les_lignes »."""
            async with chez(base, acme) as session:
                film, awa = await ajouter(session, "film", "awa")
                saisies = [Choisi(source=awa), Choisi(source=awa)]
                await enregistrer_les_lignes(session, Role, film, "roles", saisies)

        with pytest.raises(IntegrityError):
            await doubler()


@pytest.mark.anyio
async def test_des_liens_sans_droits_sont_une_faute_du_code(billets: Adresses) -> None:
    acme = creer_client(billets, "acme")
    async with ouverte(billets.application) as base, chez(base, acme) as session:
        (document,) = await ajouter(session, "a")
        with pytest.raises(TypeError, match="peut"):
            await enregistrer_les_lignes(
                session, Billet, document, "billets", [Saisie(place="A1")], {"source": LIEN}
            )


@pytest.mark.anyio
async def test_qui_ne_voit_pas_l_element_ne_voit_pas_ses_lignes(billets: Adresses) -> None:
    acme = creer_client(billets, "acme")
    jouer(
        billets,
        lambda: limiter(
            "documents_de_test", lire="documents.lire", modifier="d.m", supprimer="d.s"
        ),
    )
    async with ouverte(billets.application) as base:
        awa = (await creer_compte(base, acme, "awa@acme.example")).id
        koffi = (await creer_compte(base, acme, "koffi@acme.example")).id
        async with chez(base, acme, awa) as session:
            await dire_les_limites(session, {})
            (document,) = await ajouter(session, "a")
            await enregistrer_les_lignes(session, Billet, document, "billets", [Saisie(place="A1")])
        total = sa.select(sa.func.count()).select_from(Billet)
        for compte, attendu in ((awa, 1), (koffi, 0)):
            async with chez(base, acme, compte) as session:
                await dire_les_limites(session, {"documents.lire": "siennes"})
                assert await session.scalar(total) == attendu
                await session.execute(sa.update(Billet).values(prix=attendu))
        async with chez(base, acme) as session:
            assert await session.scalar(sa.select(Billet.prix)) == 1


@pytest.mark.anyio
async def test_les_lignes_restent_dans_la_corbeille_et_s_effacent_avec_l_element(
    billets: Adresses,
) -> None:
    acme = creer_client(billets, "acme")
    async with ouverte(billets.application) as base:
        async with chez(base, acme) as session:
            (document,) = await ajouter(session, "a")
            await enregistrer_les_lignes(session, Billet, document, "billets", [Saisie(place="A1")])
            await jeter(session, Document, document, 1)
            # Un total écrit à la main ne compte pas ce qui est supprimé.
            assert await session.scalar(sa.select(sa.func.sum(Billet.prix))) is None
            await session.execute(sa.delete(Billet))
            async with ouvrir_la_corbeille(session):
                assert await places(session, document) == ["A1"]
        async with chez(base, acme) as session:
            async with ouvrir_la_corbeille(session):
                await session.execute(sa.delete(Document).where(Document.id == document))
            assert await places(session, document) == []
