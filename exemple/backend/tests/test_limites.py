"""Limites des essais de connexion, sur un vrai PostgreSQL."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import timedelta
from uuid import UUID

import pytest
import sqlalchemy as sa

from app.base.connexion import Base
from app.comptes import limites
from app.comptes.limites import TropDEssaisError
from app.comptes.modeles import Echecs
from tests.donnees import Adresses, Horloge, creer_client, ouverte

EMAIL = "awa@exemple.ci"
ADRESSE = "192.0.2.7"


@pytest.fixture
async def base(base_a_jour: Adresses) -> AsyncGenerator[Base]:
    """Ouvre la base de test.

    Args:
        base_a_jour: Adresses de la base.

    Yields:
        La base, comme l'application la voit.
    """
    async with ouverte(base_a_jour.application) as ouvert:
        yield ouvert


@pytest.fixture
def client(base_a_jour: Adresses) -> UUID:
    """Crée le client des essais.

    Args:
        base_a_jour: Adresses de la base.

    Returns:
        Son identifiant.
    """
    return creer_client(base_a_jour, "acme")


async def attente(
    base: Base, client: UUID, email: str = EMAIL, adresse: str = ADRESSE
) -> timedelta | None:
    """Fait un essai raté.

    Args:
        base: La base ouverte.
        client: Client visé.
        email: Compte visé.
        adresse: Adresse du visiteur.

    Returns:
        Zéro si l'essai était permis, sinon l'attente demandée ; None si le compte
        est bloqué jusqu'à un nouveau lien.
    """
    try:
        async with base.session(client) as session:
            await limites.compter(session, email, adresse)
    except TropDEssaisError as refus:
        return refus.attente
    return timedelta(0)


@pytest.mark.anyio
async def test_cinq_echecs_puis_une_attente_qui_double(
    base: Base, client: UUID, horloge: Horloge
) -> None:
    for _ in range(5):
        assert await attente(base, client) == timedelta(0)
    for minutes in (1, 2, 4, 8, 15, 15):
        assert await attente(base, client) == timedelta(minutes=minutes)
        horloge.avancer(timedelta(minutes=minutes, seconds=-1))
        # Un essai refusé n'allonge pas l'attente.
        assert await attente(base, client) == timedelta(seconds=1)
        horloge.avancer(timedelta(seconds=1))
        assert await attente(base, client) == timedelta(0)

    # Un autre compte, une autre adresse ou un autre client n'attendent pas.
    assert await attente(base, client, "ali@exemple.ci") == timedelta(0)
    assert await attente(base, client, adresse="192.0.2.8") == timedelta(0)


@pytest.mark.anyio
async def test_les_clients_se_comptent_a_part(
    base: Base, client: UUID, base_a_jour: Adresses
) -> None:
    globex = creer_client(base_a_jour, "globex")
    for _ in range(6):
        await attente(base, client)

    assert await attente(base, client)
    assert await attente(base, globex) == timedelta(0)


@pytest.mark.anyio
async def test_vingt_essais_lances_ensemble(base: Base, client: UUID) -> None:
    resultats = await asyncio.gather(*(attente(base, client) for _ in range(20)))

    # Pas un de plus que s'ils étaient venus l'un après l'autre.
    assert resultats.count(timedelta(0)) == 5


@pytest.mark.anyio
async def test_une_adresse_a_trente_echecs_par_quart_d_heure(
    base: Base, client: UUID, horloge: Horloge
) -> None:
    for numero in range(30):
        assert await attente(base, client, f"{numero}@exemple.ci") == timedelta(0)
    horloge.avancer(timedelta(minutes=5))
    assert await attente(base, client, "autre@exemple.ci") == timedelta(minutes=10)
    horloge.avancer(timedelta(minutes=10))
    assert await attente(base, client, "autre@exemple.ci") == timedelta(0)


@pytest.mark.anyio
async def test_un_voisin_ipv6_est_la_meme_adresse(base: Base, client: UUID) -> None:
    # Un seul abonné dispose de tout un bloc /64 : il en changerait à chaque essai.
    for numero in range(5):
        assert await attente(base, client, adresse=f"2001:db8:1:2::{numero}") == timedelta(0)

    assert await attente(base, client, adresse="2001:db8:1:2:ffff::1")
    assert await attente(base, client, adresse="2001:db8:1:3::1") == timedelta(0)


@pytest.mark.anyio
async def test_cent_echecs_demandent_un_nouveau_lien(
    base: Base, client: UUID, horloge: Horloge
) -> None:
    for numero in range(100):
        assert await attente(base, client, adresse=f"198.51.100.{numero}") == timedelta(0)

    assert await attente(base, client, adresse="203.0.113.1") is None
    horloge.avancer(timedelta(days=400))
    assert await attente(base, client, adresse="203.0.113.1") is None

    async with base.session(client) as session:
        await limites.debloquer(session, EMAIL)
    assert await attente(base, client, adresse="203.0.113.1") == timedelta(0)


@pytest.mark.anyio
async def test_reussir_remet_le_compte_a_zero_mais_pas_l_adresse(base: Base, client: UUID) -> None:
    for _ in range(3):
        await attente(base, client)
    # Le cinquième essai est le bon : l'attente qu'il préparait n'a plus lieu d'être.
    await attente(base, client)
    await attente(base, client)
    async with base.session(client) as session:
        await limites.reussir(session, EMAIL, ADRESSE)
    async with base.session(client) as session:
        restants = {e.sorte: e.nombre for e in await session.scalars(sa.select(Echecs))}
    assert restants == {"adresse": 4}


@pytest.mark.anyio
async def test_un_bon_mot_de_passe_sans_code_ne_remet_rien_a_zero(
    base: Base, client: UUID, horloge: Horloge
) -> None:
    # Sinon, qui connaît le mot de passe essaierait tous les codes du téléphone.
    for _ in range(4):
        await attente(base, client)
    await attente(base, client)
    async with base.session(client) as session:
        await limites.annuler(session, EMAIL, ADRESSE)

    assert await attente(base, client) == timedelta(0)
    horloge.avancer(timedelta(seconds=20))
    assert await attente(base, client) == timedelta(seconds=40)


@pytest.mark.anyio
async def test_les_vieux_echecs_s_effacent_et_rien_ne_se_lit(
    base: Base, client: UUID, horloge: Horloge
) -> None:
    await attente(base, client)
    horloge.avancer(timedelta(days=2))
    await attente(base, client, "ali@exemple.ci", "192.0.2.9")

    async with base.session(client) as session:
        lignes = list(await session.scalars(sa.select(Echecs)))
    # Celui du compte reste : cent échecs de suite peuvent s'étaler.
    assert sorted(e.sorte for e in lignes) == ["adresse", "compte", "compte", "paire"]
    # Un mot de passe tapé à la place de l'e-mail ne doit pas finir ici.
    assert all(isinstance(e.cible, bytes) and len(e.cible) == 32 for e in lignes)
