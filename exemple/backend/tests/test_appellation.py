"""Façon de nommer une personne : son nom, sinon ce qui l'identifie."""

import pytest
import sqlalchemy as sa

from app.comptes.modeles import Compte
from tests.donnees import Adresses, creer_client, creer_compte, ouverte


@pytest.mark.parametrize(
    ("nom", "attendu"), [("Mariam Koné", "Mariam Koné"), ("", "mariam@exemple.ci")]
)
def test_le_nom_sinon_l_adresse(nom: str, attendu: str) -> None:
    assert Compte(nom=nom, email="mariam@exemple.ci").appellation == attendu


@pytest.mark.anyio
async def test_une_requete_nomme_comme_le_compte_lu(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        await creer_compte(base, acme, "zoe@exemple.ci", nom="Aya")
        invitee = await creer_compte(base, acme, "mariam@exemple.ci")
        async with base.session(acme) as session:
            await session.execute(sa.update(Compte).where(Compte.id == invitee.id).values(nom=""))
        async with base.session(acme) as session:
            lus = list(await session.scalars(sa.select(Compte.appellation).order_by(Compte.nom)))
            comptes = await session.scalars(sa.select(Compte).order_by(Compte.nom))

            assert lus == ["mariam@exemple.ci", "Aya"] == [compte.appellation for compte in comptes]


@pytest.mark.anyio
async def test_une_requete_groupe_par_appellation(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        for email in ("aya@exemple.ci", "aya.kone@exemple.ci"):
            await creer_compte(base, acme, email, nom="Aya")
        async with base.session(acme) as session:
            lus = await session.execute(
                sa.select(Compte.appellation, sa.func.count()).group_by(Compte.appellation)
            )

            assert [tuple(lu) for lu in lus] == [("Aya", 2)]


@pytest.mark.anyio
async def test_un_compte_disparu_n_a_pas_d_appellation(base_a_jour: Adresses) -> None:
    acme = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base, base.session(acme) as session:
        un = sa.select(sa.literal(1).label("un")).subquery()
        lu = await session.scalar(
            sa.select(Compte.appellation).select_from(un.outerjoin(Compte, sa.false()))
        )

        assert lu is None
