"""Sessions des personnes connectées, sur un vrai PostgreSQL."""

from datetime import timedelta
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.base.connexion import Base
from app.comptes import jetons, sessions
from app.comptes.modeles import Compte, SessionOuverte
from app.comptes.sessions import Visiteur
from tests.donnees import Adresses, Horloge, creer_client, creer_compte, ouverte

VISITEUR = Visiteur(adresse="192.0.2.7", navigateur="Firefox")


async def connecter(base: Base, client: UUID, compte: Compte, *, complete: bool = True) -> str:
    """Ouvre une session pour un compte, dans son propre travail.

    Args:
        base: La base ouverte.
        client: Client du compte.
        compte: Compte qui se connecte.
        complete: Faux si le code du téléphone est encore attendu.

    Returns:
        Le jeton du navigateur.
    """
    async with base.session(client) as session:
        return await sessions.ouvrir(session, compte, VISITEUR, complete=complete)


async def qui(base: Base, client: UUID, jeton: str) -> str | None:
    """Dit à qui est un jeton.

    Args:
        base: La base ouverte.
        client: Client chez qui le jeton est présenté.
        jeton: Jeton du navigateur.

    Returns:
        L'e-mail du compte, ou None si le jeton n'ouvre rien.
    """
    async with base.session(client) as session:
        trouvee = await sessions.retrouver(session, jeton)
        return trouvee.compte.email if trouvee else None


@pytest.mark.anyio
async def test_un_jeton_ouvre_le_compte_chez_son_client_seulement(base_a_jour: Adresses) -> None:
    acme, globex = (creer_client(base_a_jour, nom) for nom in ("acme", "globex"))

    async with ouverte(base_a_jour.application) as base:
        # La même adresse chez deux clients : deux comptes qui s'ignorent.
        chez_acme = await creer_compte(base, acme, "awa@exemple.ci")
        chez_globex = await creer_compte(base, globex, "awa@exemple.ci")
        jeton = await connecter(base, acme, chez_acme)

        assert chez_acme.id != chez_globex.id
        assert await qui(base, acme, jeton) == "awa@exemple.ci"
        assert await qui(base, globex, jeton) is None
        assert await qui(base, acme, "autre") is None
        async with base.session(acme) as session:
            ligne = (await session.scalars(sa.select(SessionOuverte))).one()
            assert ligne.jeton == jetons.empreinte(jeton)
            assert (ligne.adresse, ligne.navigateur) == ("192.0.2.7", "Firefox")
        with pytest.raises(IntegrityError):
            await creer_compte(base, acme, "awa@exemple.ci")
        with pytest.raises(IntegrityError):
            await creer_compte(base, acme, "Majuscule@exemple.ci")


@pytest.mark.anyio
async def test_une_session_finit_sans_activite_ou_apres_sept_jours(
    base_a_jour: Adresses, horloge: Horloge
) -> None:
    client = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        compte = await creer_compte(base, client, "awa@exemple.ci")
        oubliee, tenue = (
            await connecter(base, client, compte),
            await connecter(base, client, compte),
        )
        for _ in range(7 * 24 // 7 - 1):
            horloge.avancer(timedelta(hours=7))
            assert await qui(base, client, tenue)
        assert await qui(base, client, oubliee) is None
        horloge.avancer(timedelta(hours=7, seconds=1))
        assert await qui(base, client, tenue) is None

        # Les sessions finies s'effacent à la connexion suivante.
        await connecter(base, client, compte)
        async with base.session(client) as session:
            assert await session.scalar(sa.select(sa.func.count()).select_from(SessionOuverte)) == 1


@pytest.mark.anyio
async def test_l_activite_s_ecrit_une_fois_par_minute(
    base_a_jour: Adresses, horloge: Horloge
) -> None:
    client = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        jeton = await connecter(base, client, await creer_compte(base, client, "awa@exemple.ci"))
        vues: list[bool] = []
        for ecart in (30, 29, 2):
            horloge.avancer(timedelta(seconds=ecart))
            await qui(base, client, jeton)
            async with base.session(client) as session:
                vue_le = (await session.scalars(sa.select(SessionOuverte.vue_le))).one()
                vues.append(vue_le == horloge.heure)

        assert vues == [False, False, True]


@pytest.mark.anyio
async def test_en_attente_du_code_la_session_dure_dix_minutes(
    base_a_jour: Adresses, horloge: Horloge
) -> None:
    client = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        compte = await creer_compte(base, client, "awa@exemple.ci")
        perdue = await connecter(base, client, compte, complete=False)
        horloge.avancer(timedelta(minutes=9))
        attente = await connecter(base, client, compte, complete=False)
        horloge.avancer(timedelta(minutes=2))
        assert await qui(base, client, perdue) is None

        async with base.session(client) as session:
            trouvee = await sessions.retrouver(session, attente)
            assert trouvee
            assert not trouvee.complete
            complet = await sessions.completer(session, trouvee)
        # Le jeton change : celui d'avant le code n'ouvre plus rien.
        assert await qui(base, client, attente) is None
        horloge.avancer(timedelta(hours=1))
        async with base.session(client) as session:
            trouvee = await sessions.retrouver(session, complet)
            assert trouvee
            assert trouvee.complete


@pytest.mark.anyio
async def test_fermer(base_a_jour: Adresses) -> None:
    client = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        awa = await creer_compte(base, client, "awa@exemple.ci")
        ali = await creer_compte(base, client, "ali@exemple.ci")
        premier, second, d_ali = [await connecter(base, client, c) for c in (awa, awa, ali)]
        async with base.session(client) as session:
            gardee = await sessions.retrouver(session, premier)
            assert gardee
            await sessions.fermer_les_autres(session, gardee)
        assert await qui(base, client, premier)
        assert await qui(base, client, second) is None
        assert await qui(base, client, d_ali)

        # Un compte désactivé perd l'accès tout de suite.
        async with base.session(client) as session:
            await session.execute(sa.update(Compte).where(Compte.id == ali.id).values(actif=False))
        assert await qui(base, client, d_ali) is None

        async with base.session(client) as session:
            await sessions.fermer_toutes(session, awa.id)
        assert await qui(base, client, premier) is None


@pytest.mark.anyio
async def test_le_mot_de_passe_se_redemande_apres_un_quart_d_heure(
    base_a_jour: Adresses, horloge: Horloge
) -> None:
    client = creer_client(base_a_jour, "acme")

    async with ouverte(base_a_jour.application) as base:
        jeton = await connecter(base, client, await creer_compte(base, client, "awa@exemple.ci"))
        recentes: list[bool] = []
        for ecart in (14, 2):
            horloge.avancer(timedelta(minutes=ecart))
            async with base.session(client) as session:
                trouvee = await sessions.retrouver(session, jeton)
                assert trouvee
                recentes.append(sessions.preuve_recente(trouvee))
        assert recentes == [True, False]


def test_un_jeton_ne_se_devine_pas() -> None:
    jeton, empreinte = jetons.nouveau()

    assert len(jeton) == 43
    assert empreinte == jetons.empreinte(jeton)
    assert len(empreinte) == 32
    assert jetons.nouveau()[0] != jeton
