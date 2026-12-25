"""Commande des comptes, sur une vraie base."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
import sqlalchemy as sa

from app.comptes import double, gestion, liens, sessions
from app.comptes.__main__ import executer
from app.comptes.modeles import Compte
from app.comptes.sessions import Visiteur
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE, Role
from tests.donnees import Adresses, Horloge, creer_client, creer_compte, creer_role, ouverte

pytestmark = pytest.mark.anyio

EMAIL = "awa@exemple.ci"
VISITEUR = Visiteur("192.0.2.7", "essai")


@pytest.fixture
def adresses(base_a_jour: Adresses, horloge: Horloge) -> Adresses:
    """Prépare une base avec un client « acme ».

    Args:
        base_a_jour: Base avec toutes ses tables.
        horloge: Heure des essais, la même partout.

    Returns:
        Les adresses de la base.
    """
    del horloge
    creer_client(base_a_jour, "acme")
    return base_a_jour


async def demander(adresses: Adresses, *arguments: str) -> Any:  # noqa: ANN401
    """Lance la commande comme « kora-wrapper » le fait.

    Args:
        adresses: Adresses de la base.
        *arguments: Ordre, e-mail et options.

    Returns:
        La réponse JSON.
    """
    environnement = {"KORA_BASE_PROPRIETAIRE": adresses.proprietaire}
    return json.loads(await executer([*arguments, "--json"], environnement))


async def refus_de(adresses: Adresses, *arguments: str) -> str:
    """Lance une commande qui doit être refusée, dans une tâche s'il le faut.

    Un SystemExit qui sort d'une tâche arrêterait tout le test : il est rendu en texte.

    Args:
        adresses: Adresses de la base.
        *arguments: Ordre, e-mail et options.

    Returns:
        Le message du refus.
    """
    with pytest.raises(SystemExit) as refus:
        await demander(adresses, *arguments)
    return str(refus.value)


async def test_inviter_cree_le_compte_chez_le_bon_client(adresses: Adresses) -> None:
    donne = await demander(adresses, "inviter", " Awa@Exemple.ci ", "--client", "acme")
    chemin = donne.pop("chemin")
    assert donne == {"email": EMAIL, "client": "acme", "role": ADMINISTRATEUR, "heures": 24}
    assert chemin.startswith("/activer/#")

    async with ouverte(adresses.application) as base:
        acme, defaut = await base.trouver_client("acme"), await base.trouver_client("defaut")
        assert acme
        assert defaut
        jeton = chemin.partition("#")[2]
        async with base.session(acme) as session:
            compte = await liens.lire(session, jeton)
            assert compte
            assert (compte.email, compte.mot_de_passe) == (EMAIL, None)
        async with base.session(defaut) as session:
            assert await liens.lire(session, jeton) is None


async def test_inviter_deux_fois_remplace_le_lien(adresses: Adresses) -> None:
    premier = await demander(adresses, "inviter", EMAIL, "--role", MEMBRE)
    second = await demander(adresses, "inviter", EMAIL)
    troisieme = await demander(adresses, "inviter", EMAIL, "--role", LECTEUR)
    # Sans --role, celui déjà donné reste.
    assert [d["role"] for d in (premier, second, troisieme)] == [MEMBRE, MEMBRE, LECTEUR]

    async with ouverte(adresses.application) as base:
        client = await base.trouver_client("defaut")
        assert client
        async with base.session(client) as session:
            lus = [
                await liens.lire(session, d["chemin"].partition("#")[2])
                for d in (premier, second, troisieme)
            ]
    assert [lu is not None for lu in lus] == [False, False, True]


async def test_inviter_avec_un_role_du_client(adresses: Adresses) -> None:
    async with ouverte(adresses.application) as base:
        acme = await base.trouver_client("acme")
        assert acme
        cle = await creer_role(base, acme, "Comptable principal")
        nomme = await demander(
            adresses, "inviter", EMAIL, "--client", "acme", "--role", "comptable PRINCIPAL"
        )
        assert nomme["role"] == "Comptable principal"
        async with base.session(acme) as session:
            compte = await liens.lire(session, nomme["chemin"].partition("#")[2])
            assert compte
            assert compte.cle_du_role == cle
        # Sans --role, il le garde ; un dépannage aussi.
        for ordre in ("inviter", "depanner"):
            donne = await demander(adresses, ordre, EMAIL, "--client", "acme")
            assert donne["role"] == "Comptable principal"
    # Ce rôle n'existe pas chez l'autre client.
    with pytest.raises(SystemExit, match="administrateur, membre, lecteur\\."):
        await demander(adresses, "inviter", EMAIL, "--role", "Comptable principal")
    with pytest.raises(SystemExit, match="lecteur, Comptable principal"):
        await demander(adresses, "inviter", EMAIL, "--client", "acme", "--role", "chef")


def test_deux_invitations_en_meme_temps(adresses: Adresses) -> None:
    def inviter(_: int) -> str:
        """Invite la même personne.

        Args:
            _: Numéro de l'essai.

        Returns:
            La réponse, ou le message de refus.
        """
        try:
            return asyncio.run(demander(adresses, "inviter", EMAIL))["email"]
        except SystemExit as refus:
            return str(refus)

    with ThreadPoolExecutor(4) as fils:
        assert list(fils.map(inviter, range(4))) == [EMAIL] * 4


async def test_depanner_rend_l_acces_et_ferme_tout(adresses: Adresses) -> None:
    async with ouverte(adresses.application) as base:
        client = await base.trouver_client("acme")
        assert client
        compte = await creer_compte(base, client, EMAIL, role=MEMBRE, mot_de_passe="empreinte")
        async with base.session(client) as session:
            compte = await session.get_one(Compte, (client, compte.id))
            compte.secret_du_code = b"secret"
            await double.refaire_les_codes(session, compte.id)
            jeton = await sessions.ouvrir(session, compte, VISITEUR, complete=True)

        with pytest.raises(SystemExit, match="dépannez son compte"):
            await demander(adresses, "inviter", EMAIL, "--client", "acme")
        donne = await demander(adresses, "depanner", EMAIL, "--client", "acme")
        assert donne["role"] == MEMBRE

        async with base.session(client) as session:
            compte = await session.get_one(Compte, (client, compte.id))
            # L'ancien mot de passe suffirait, maintenant que le code n'est plus demandé.
            assert (compte.mot_de_passe, compte.secret_du_code) == (None, None)
            assert await double.codes_restants(session, compte.id) == 0
            assert await sessions.retrouver(session, jeton) is None
            assert await liens.lire(session, donne["chemin"].partition("#")[2])


async def test_premier_se_tait_des_que_quelqu_un_entre(adresses: Adresses) -> None:
    assert (await demander(adresses, "premier", EMAIL))["email"] == EMAIL
    assert (await demander(adresses, "premier", EMAIL))["email"] == EMAIL
    async with ouverte(adresses.application) as base:
        client = await base.trouver_client("defaut")
        assert client
        await creer_compte(base, client, "autre@exemple.ci", mot_de_passe="empreinte")
    assert await demander(adresses, "premier", EMAIL) is None
    # Un autre client garde son premier lien.
    assert await demander(adresses, "premier", EMAIL, "--client", "acme")


async def test_sans_json_la_reponse_se_lit(adresses: Adresses) -> None:
    environnement = {"KORA_BASE_PROPRIETAIRE": adresses.proprietaire}
    texte = await executer(["premier", EMAIL], environnement)
    assert texte.startswith(f"Lien de {EMAIL}, valable une fois pendant 24 heures :\n/activer/#")


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["inviter", EMAIL, "--client", "inconnu"], "« inconnu » n'existe pas"),
        (["inviter", EMAIL, "--client", "ferme"], "« ferme » est suspendu"),
        (["inviter", EMAIL, "--role", "chef"], "administrateur, membre, lecteur"),
        (["inviter", "awa"], "pas une adresse e-mail"),
        (["inviter", "awa konan@exemple.ci"], "pas une adresse e-mail"),
        (["depanner", EMAIL], "Aucun compte"),
        (["depanner", EMAIL, "--role", MEMBRE], "ne change pas le rôle"),
        (["inviter", "parti@exemple.ci"], "désactivé"),
        (["depanner", "parti@exemple.ci"], "désactivé"),
        (["effacer", EMAIL], "Commande des comptes"),
        (["inviter"], "Commande des comptes"),
    ],
)
async def test_les_refus_disent_pourquoi(
    adresses: Adresses, arguments: list[str], message: str
) -> None:
    creer_client(adresses, "ferme", actif=False)
    async with ouverte(adresses.application) as base:
        client = await base.trouver_client("defaut")
        assert client
        parti = await creer_compte(base, client, "parti@exemple.ci")
        async with base.session(client) as session:
            (await session.get_one(Compte, (client, parti.id))).actif = False
    with pytest.raises(SystemExit, match=message):
        await demander(adresses, *arguments)


async def test_sans_base_prete(base_vide: Adresses) -> None:
    with pytest.raises(SystemExit, match="KORA_BASE_PROPRIETAIRE"):
        await executer(["inviter", EMAIL], {})
    with pytest.raises(SystemExit, match="pas à jour"):
        await demander(base_vide, "inviter", EMAIL)
    absente = Adresses("", "postgresql://personne:rien@127.0.0.1:1/rien")
    with pytest.raises(SystemExit, match="ne répond pas"):
        await demander(absente, "inviter", EMAIL)


async def test_inviter_attend_un_role_en_cours_de_suppression(adresses: Adresses) -> None:
    async with ouverte(adresses.application) as base:
        acme = await base.trouver_client("acme")
        assert acme
        await creer_role(base, acme, "Caisse")
        async with base.session(acme) as session:
            await gestion.reserver_les_droits(session)
            ordre = ("inviter", EMAIL, "--client", "acme", "--role", "Caisse")
            demande = asyncio.create_task(refus_de(adresses, *ordre))
            async with asyncio.timeout(10):
                attente = sa.text("select count(*) from pg_locks where not granted")
                while not await session.scalar(attente):
                    await session.execute(sa.text("select pg_sleep(0.02)"))
            await session.execute(sa.delete(Role))
            await session.commit()
        assert "Rôle « Caisse » inconnu" in await demande
