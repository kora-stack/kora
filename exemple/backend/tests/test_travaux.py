"""Travaux de fond, faits devant un vrai PostgreSQL."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge as heure
from app import projet, services
from app.base import connexion, migrer
from app.base.connexion import Base, TravailArreteError, agir_pour
from app.forme import Forme
from app.travaux import ouvriers as fichier
from app.travaux.ouvriers import (
    DELAIS,
    ILLISIBLE,
    IMPREVU,
    INCONNU,
    INTERROMPU,
    OCCUPE,
    PAR_CLIENT,
    REPRISE,
    TROP_LONG,
    Ouvriers,
)
from app.travaux.rythme import Jour, Minutes, Mois, Rythme
from app.travaux.tables import Etat, LigneDeTravail
from app.travaux.travail import Travail, TravailMalDeclareError, TravailRefuseError
from tests.donnees import Adresses, Horloge, creer_client, creer_compte, executer, ouverte
from tests.test_corbeille import Document, ajouter, documents, noms

__all__ = ["documents"]

pytestmark = pytest.mark.anyio

ABIDJAN = ZoneInfo("Africa/Abidjan")


class Nom(Forme):
    """Données d'un travail de test.

    Attributes:
        nom: Nom du document à écrire.
    """

    nom: str = "chaque jour"


async def ecrire(session: AsyncSession, donnees: Nom) -> None:
    """Ajoute un document.

    Args:
        session: Session de la base.
        donnees: Son nom.
    """
    await ajouter(session, donnees.nom)


def travail(
    faire: Callable[[AsyncSession, Nom], Awaitable[None]] = ecrire,
    *,
    nom: str = "essais.ecrire",
    chaque: Rythme | None = None,
    essais: int = 6,
    duree: timedelta = timedelta(minutes=1),
) -> Travail[Nom]:
    """Déclare un travail de test.

    Args:
        faire: Ce qu'il fait.
        nom: Son nom.
        chaque: Quand il revient.
        essais: Nombre d'essais.
        duree: Temps donné à un essai.

    Returns:
        Le travail.
    """
    return Travail(nom, "Écrire un document", Nom, faire, chaque, essais, duree)


@asynccontextmanager
async def application(
    adresses: Adresses, *travaux: Travail[Nom], fuseau: ZoneInfo = ABIDJAN
) -> AsyncGenerator[tuple[Base, Ouvriers]]:
    """Ouvre la base comme une copie de l'application, sans lancer ses ouvriers.

    Args:
        adresses: Adresses de la base.
        *travaux: Ce que cette copie sait faire.
        fuseau: Fuseau du lieu.

    Yields:
        La base et les ouvriers.
    """
    async with ouverte(adresses.application) as base:
        yield base, Ouvriers(base, travaux, fuseau)


async def lancer(
    base: Base, client: UUID, quoi: Travail[Nom], *a_ecrire: str, le: datetime | None = None
) -> None:
    """Met des travaux dans la file d'un client.

    Args:
        base: La base ouverte.
        client: Le client.
        quoi: Le travail.
        *a_ecrire: Nom du document de chacun.
        le: Date où les faire.
    """
    async with base.session(client) as session:
        for nom in a_ecrire:
            await quoi.lancer(session, Nom(nom=nom), le=le)


async def ecrits(base: Base, client: UUID) -> list[str]:
    """Lit ce que les travaux ont écrit chez un client.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Les noms des documents.
    """
    async with base.session(client) as session:
        return await noms(session)


async def file(base: Base, client: UUID) -> list[LigneDeTravail]:
    """Lit la file d'un client.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Ses travaux, par date.
    """
    async with base.session(client) as session:
        return list(
            await session.scalars(sa.select(LigneDeTravail).order_by(LigneDeTravail.a_faire_le))
        )


async def seul(base: Base, client: UUID) -> LigneDeTravail:
    """Lit le seul travail d'un client.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Le travail.
    """
    (ligne,) = await file(base, client)
    return ligne


async def attendre(
    condition: Callable[[], Awaitable[bool]],
    reste: Callable[[], Awaitable[object]] | None = None,
) -> None:
    """Attend que les ouvriers aient fait quelque chose.

    Une minute au plus : un poste occupé reste parfois longtemps sans rien faire. Un vrai blocage,
    lui, ne se défait pas en attendant, car l'heure du test n'avance pas seule.

    Args:
        condition: Ce qui doit devenir vrai.
        reste: Ce qu'il faut montrer si le temps passe. Sans lui, « TimeoutError » ne dit pas ce
            qui bloquait.

    Raises:
        TimeoutError: Rien n'a changé à temps, et « reste » manque.
    """
    try:
        async with asyncio.timeout(60):
            while not await condition():  # noqa: ASYNC110
                await asyncio.sleep(0.02)
    except TimeoutError:
        if reste is None:
            raise
        pytest.fail(f"rien n'a changé en une minute ; il reste {await reste()}")


async def test_un_travail_se_fait_une_fois(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "rapport")
        assert await ecrits(base, acme) == []
        assert await ouvriers.tout_faire() == 1
        assert await ouvriers.tout_faire() == 0
        assert await ecrits(base, acme) == ["rapport"]
        fait = await seul(base, acme)
        assert (fait.etat, fait.essais, fait.erreur) == (Etat.FINI, 1, None)
        assert fait.fini_le is not None


async def test_pas_de_travail_si_la_demande_echoue(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()

    async def echouer(base: Base) -> None:
        """Lance un travail dans une demande qui échoue ensuite.

        Args:
            base: La base ouverte.

        Raises:
            ZeroDivisionError: Toujours.
        """
        async with base.session(acme) as session:
            await quoi.lancer(session, Nom())
            raise ZeroDivisionError

    async with application(documents, quoi) as (base, ouvriers):
        with pytest.raises(ZeroDivisionError):
            await echouer(base)
        assert await ouvriers.tout_faire() == 0
        assert await file(base, acme) == []


async def test_attend_sa_date(documents: Adresses, horloge: Horloge) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "demain", le=horloge.heure + timedelta(days=1))
        assert await ouvriers.tout_faire() == 0
        horloge.avancer(timedelta(days=1))
        assert await ouvriers.tout_faire() == 1
        assert await ecrits(base, acme) == ["demain"]


async def test_refuse_une_date_sans_fuseau(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, _), base.session(acme) as session:
        with pytest.raises(ValueError, match="fuseau"):
            await quoi.lancer(session, Nom(), le=datetime(2026, 1, 1))  # noqa: DTZ001


async def test_reste_chez_son_client(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    vus: dict[str, int] = {}

    async def compter(session: AsyncSession, donnees: Nom) -> None:
        """Compte les documents que le travail peut voir, puis en ajoute un.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        vus[donnees.nom] = len(await noms(session))
        await ajouter(session, donnees.nom)

    quoi = travail(compter)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "chez acme")
        await lancer(base, globex, quoi, "chez globex")
        assert await ouvriers.tout_faire() == 2
        assert vus == {"chez acme": 0, "chez globex": 0}
        assert await ecrits(base, acme) == ["chez acme"]
        assert await ecrits(base, globex) == ["chez globex"]
        assert len(await file(base, acme)) == 1


async def test_agit_au_nom_de_qui_l_a_lance_sans_ses_limites(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        awa = await creer_compte(base, acme, "awa@exemple.ci")
        async with base.session(acme) as session:
            await agir_pour(session, awa.id)
            await quoi.lancer(session, Nom(nom="à Awa"))
        await lancer(base, acme, quoi, "à personne")
        assert await ouvriers.tout_faire() == 2
        async with base.session(acme) as session:
            lignes = await session.execute(sa.select(Document.nom, Document.ajoute_par))
            auteurs = {nom: auteur for nom, auteur in lignes}  # noqa: C416
    assert auteurs == {"à Awa": awa.id, "à personne": None}


async def test_un_echec_defait_tout_et_recommence_plus_tard(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")

    async def echouer(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, puis échoue avec une phrase qui cite la saisie.

        Args:
            session: Session de la base.
            donnees: Nom du document.

        Raises:
            KeyError: Toujours.
        """
        await ajouter(session, donnees.nom)
        raise KeyError(donnees.nom)

    quoi = travail(echouer)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "Awa Koné")
        for essai, delai in enumerate(DELAIS, 1):
            assert await ouvriers.tout_faire() == 1
            assert await ecrits(base, acme) == []
            ligne = await seul(base, acme)
            assert (ligne.etat, ligne.essais, ligne.commence_le) == (Etat.ATTENTE, essai, None)
            assert ligne.a_faire_le == horloge.heure + delai
            # Le nom de la personne reste au journal du serveur : la page a d'autres lecteurs.
            assert ligne.erreur
            assert "KeyError" in ligne.erreur
            assert "Awa" not in ligne.erreur
            horloge.avancer(delai - timedelta(seconds=1))
            assert await ouvriers.tout_faire() == 0
            horloge.avancer(timedelta(seconds=1))
        assert await ouvriers.tout_faire() == 1
        ligne = await seul(base, acme)
        assert (ligne.etat, ligne.essais, ligne.fini_le) == (Etat.ECHEC, 6, horloge.heure)
        horloge.avancer(timedelta(days=2))
        assert await ouvriers.tout_faire() == 0


async def test_un_refus_montre_sa_phrase(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")

    async def refuser(_: AsyncSession, donnees: Nom) -> None:
        """Refuse le travail.

        Args:
            _: Session de la base.
            donnees: Données du travail.

        Raises:
            TravailRefuseError: Toujours.
        """
        del donnees
        raise TravailRefuseError("La boîte d'envoi ne répond pas.")

    quoi = travail(refuser, essais=1)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "message")
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
    assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, "La boîte d'envoi ne répond pas.")


async def test_un_code_qui_manque_se_dit(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(projet, "SERVICES", {"sms": "Clé du service de SMS"}, raising=False)
    services.regler({})
    acme = creer_client(documents, "acme")

    async def envoyer(_: AsyncSession, donnees: Nom) -> None:
        """Demande un code que personne n'a donné.

        Args:
            _: Session de la base.
            donnees: Données du travail.
        """
        del donnees
        services.secret("sms")

    quoi = travail(envoyer, essais=1)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "rappel")
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
    assert ligne.erreur is not None
    assert "Clé du service de SMS" in ligne.erreur


async def test_un_travail_trop_long_est_arrete(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")

    async def dormir(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, puis ne finit jamais.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        await ajouter(session, donnees.nom)
        await session.execute(sa.text("select pg_sleep(60)"))

    quoi = travail(dormir, essais=1, duree=timedelta(milliseconds=300))
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "long")
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
        assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, TROP_LONG)
        assert await ecrits(base, acme) == []


async def test_deux_travaux_qui_se_croisent_le_disent(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")

    async def croiser(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, puis PostgreSQL l'arrête, car un autre attend ce qu'il tient.

        Args:
            session: Session de la base.
            donnees: Nom du document.

        Raises:
            TravailArreteError: Toujours.
        """
        await ajouter(session, donnees.nom)
        raise TravailArreteError("select 1", occupe=True)

    quoi = travail(croiser, essais=1)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "croisé")
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
        # La page « Travaux » se lit plus tard : la phrase ne demande rien à une personne absente.
        assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, OCCUPE)
        assert await ecrits(base, acme) == []


async def test_un_travail_presque_fini_finit_avant_l_arret(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")
    commence = asyncio.Event()

    async def durer(session: AsyncSession, donnees: Nom) -> None:
        """Prend un peu de temps.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        commence.set()
        await asyncio.sleep(0.3)
        await ajouter(session, donnees.nom)

    async with application(documents, quoi := travail(durer)) as (base, ouvriers):
        await lancer(base, acme, quoi, "un", "deux", "trois", "quatre", "cinq")
        ouvriers.demarrer()
        await asyncio.wait_for(commence.wait(), 10)
        await ouvriers.arreter()
        # Ceux qui étaient commencés, et aucun autre.
        assert 1 <= len(await ecrits(base, acme)) <= PAR_CLIENT


async def test_repris_apres_un_arret_au_milieu(
    documents: Adresses, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "PATIENCE", 0.1)
    acme = creer_client(documents, "acme")
    commence = asyncio.Event()

    async def se_bloquer(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, puis attend que l'application s'arrête.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        await ajouter(session, donnees.nom)
        commence.set()
        await asyncio.Event().wait()

    async with application(documents, bloque := travail(se_bloquer)) as (base, ouvriers):
        await lancer(base, acme, bloque, "rapport")
        ouvriers.demarrer()
        await asyncio.wait_for(commence.wait(), 10)
        await ouvriers.arreter()

    async with application(documents, travail()) as (base, ouvriers):
        assert await ecrits(base, acme) == []
        # Une autre copie vient peut-être de le prendre : une minute lui est laissée.
        assert await ouvriers.tout_faire() == 0
        horloge.avancer(REPRISE)
        assert await ouvriers.tout_faire() == 1
        assert await ecrits(base, acme) == ["rapport"]
        assert (await seul(base, acme)).essais == 2


async def test_un_travail_qui_tue_l_application_finit_par_s_arreter(
    documents: Adresses, horloge: Horloge
) -> None:
    acme, quoi = creer_client(documents, "acme"), travail(essais=2)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "mortel")
        async with base.session(acme) as session:
            # Deux essais comptés, et aucun n'a eu le temps de dire comment il a fini.
            await session.execute(
                sa.update(LigneDeTravail).values(essais=2, commence_le=horloge.heure - REPRISE)
            )
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
        assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, INTERROMPU)
        assert await ecrits(base, acme) == []


async def test_un_travail_prend_les_suivants(documents: Adresses, horloge: Horloge) -> None:
    """Trois demandes à la même heure font un seul document. Le reste de la file n'y perd rien."""
    client = creer_client(documents, "acme")

    async def ensemble(session: AsyncSession, donnees: Nom) -> None:
        """Écrit un document pour toutes les demandes.

        Args:
            session: Session de la base.
            donnees: La première.
        """
        suivants = await quoi.prendre_les_suivants(session)
        await ajouter(session, "+".join(lu.nom for lu in (donnees, *suivants)))

    quoi, autre = travail(ensemble), travail(nom="essais.autre")
    async with application(documents, quoi, autre) as (base, ouvriers):
        await lancer(base, client, quoi, "a", "b", "c")
        await lancer(base, client, quoi, "demain", le=horloge.heure + timedelta(days=1))
        await lancer(base, client, autre, "à part")
        await lancer(base, client, quoi, "ancien")
        async with base.session(client) as session:
            ancien = LigneDeTravail.donnees["nom"].astext == "ancien"
            await session.execute(
                sa.update(LigneDeTravail).where(ancien).values(donnees={"nom": 3})
            )
        await ouvriers.tout_faire()
        assert sorted(await ecrits(base, client)) == ["a+b+c", "à part"]
        restent = {ligne.erreur for ligne in await file(base, client) if ligne.etat != Etat.FINI}
        assert restent == {None, ILLISIBLE}
        horloge.avancer(timedelta(days=1))
        await ouvriers.tout_faire()
        assert "demain" in await ecrits(base, client)


async def test_un_ensemble_qui_echoue_revient_entier(documents: Adresses, horloge: Horloge) -> None:
    """Rien n'est perdu si la fonction échoue après avoir pris les autres."""
    client, essais = creer_client(documents, "acme"), 0

    async def tomber(session: AsyncSession, donnees: Nom) -> None:
        """Prend les autres, puis échoue la première fois.

        Args:
            session: Session de la base.
            donnees: La première demande.

        Raises:
            TravailRefuseError: C'est le premier essai.
        """
        nonlocal essais
        essais += 1
        suivants = await quoi.prendre_les_suivants(session)
        if essais == 1:
            raise TravailRefuseError("La boîte d'envoi ne répond pas.")
        await ajouter(session, "+".join(lu.nom for lu in (donnees, *suivants)))

    quoi = travail(tomber)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, client, quoi, "a", "b")
        await ouvriers.tout_faire()
        horloge.avancer(timedelta(minutes=2))
        await ouvriers.tout_faire()
        assert sorted(await ecrits(base, client)) == ["a", "b"]


async def test_deux_copies_se_partagent_la_file(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    # Un seul essai permis : un travail pris deux fois finirait en échec.
    quoi = travail(essais=1)
    attendus = [f"{numero:03}" for numero in range(60)]
    async with application(documents, quoi) as (une, a), application(documents, quoi) as (_, b):
        await lancer(une, acme, quoi, *attendus)
        await lancer(une, globex, quoi, *attendus)
        a.demarrer()
        b.demarrer()

        async def finis() -> bool:
            """Dit si tout est fait.

            Returns:
                Vrai quand plus rien n'attend.
            """
            restants = [*await file(une, acme), *await file(une, globex)]
            return all(ligne.etat != Etat.ATTENTE for ligne in restants)

        await attendre(finis)
        await a.arreter()
        await b.arreter()
        for client in (acme, globex):
            assert await ecrits(une, client) == attendus
            assert {ligne.etat for ligne in await file(une, client)} == {Etat.FINI}


@pytest.mark.parametrize("echoue", [False, True])
async def test_un_verrou_d_un_instant_ne_fait_pas_perdre_l_essai(
    documents: Adresses,
    monkeypatch: pytest.MonkeyPatch,
    *,
    echoue: bool,
) -> None:
    """Un autre ouvrier peut verrouiller la ligne un instant, puis la laisser.

    PostgreSQL verrouille une ligne avant de voir qu'elle vient de changer, et garde ce verrou
    jusqu'à la fin de la transaction. L'ouvrier qui avait compté son essai sautait alors son propre
    travail : il restait une minute « en cours », sans que personne le fasse.
    """
    acme = creer_client(documents, "acme")
    retrouver = fichier._retrouver  # pyright: ignore[reportPrivateUsage]

    async def faire(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, ou refuse pour de bon.

        Args:
            session: Session de la base.
            donnees: Nom du document.

        Raises:
            TravailRefuseError: Le test veut un échec.
        """
        if echoue:
            raise TravailRefuseError("Rien à écrire.", definitif=True)
        await ecrire(session, donnees)

    async with application(documents, quoi := travail(faire)) as (base, ouvriers):
        await lancer(base, acme, quoi, "rapport")

        async def verrouiller(tenue: asyncio.Event) -> None:
            """Tient la ligne un instant, comme l'autre ouvrier, sans rien y changer.

            Args:
                tenue: Levé quand la ligne est verrouillée.
            """
            async with base.session(acme) as session:
                await session.scalar(sa.select(LigneDeTravail).with_for_update())
                tenue.set()
                await asyncio.sleep(0.2)

        async def retrouver_tenue(session: AsyncSession, pris: fichier._Pris) -> object:  # pyright: ignore[reportPrivateUsage]
            """Cherche le travail pendant qu'un autre le tient.

            Args:
                session: Session chez le client.
                pris: L'essai.

            Returns:
                Ce que rend la vraie fonction.
            """
            tenue = asyncio.Event()
            async with asyncio.TaskGroup() as taches:
                taches.create_task(verrouiller(tenue))
                await tenue.wait()
                return await retrouver(session, pris)

        monkeypatch.setattr(fichier, "_retrouver", retrouver_tenue)
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
        assert (ligne.etat, ligne.essais) == (Etat.ECHEC if echoue else Etat.FINI, 1)
        assert await ecrits(base, acme) == ([] if echoue else ["rapport"])


async def test_un_client_ne_prend_pas_toutes_les_places(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))
    libre, en_cours, le_plus = asyncio.Event(), 0, 0

    async def attendre_libre(session: AsyncSession, donnees: Nom) -> None:
        """Garde sa place jusqu'à la fin du test, sauf chez l'autre client.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        nonlocal en_cours, le_plus
        en_cours += 1
        le_plus = max(le_plus, en_cours)
        if donnees.nom != "globex":
            await libre.wait()
        en_cours -= 1
        await ajouter(session, donnees.nom)

    quoi = travail(attendre_libre)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, *map(str, range(10)))
        ouvriers.demarrer()
        await attendre(lambda: _vrai(en_cours == PAR_CLIENT))
        await lancer(base, globex, quoi, "globex")

        async def passe() -> bool:
            """Dit si l'autre client a été servi.

            Returns:
                Vrai quand son document est là.
            """
            return await ecrits(base, globex) == ["globex"]

        await attendre(passe)
        assert le_plus == PAR_CLIENT + 1
        libre.set()
        await ouvriers.arreter()


async def _vrai(valeur: bool) -> bool:
    """Donne une valeur là où une coroutine est attendue.

    Args:
        valeur: La valeur.

    Returns:
        La même.
    """
    return valeur


async def test_commence_sans_attendre_le_prochain_passage(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "RYTHME", 3600)
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        ouvriers.demarrer()
        # Le temps d'un premier regard sur une file vide : il s'endort ensuite pour une heure.
        await asyncio.sleep(0.5)
        await lancer(base, acme, quoi, "tout de suite")

        async def fait() -> bool:
            """Dit si le travail est fait.

            Returns:
                Vrai quand son document est là.
            """
            return await ecrits(base, acme) == ["tout de suite"]

        await attendre(fait)
        await ouvriers.arreter()


async def test_trop_en_retard_une_personne_decide(documents: Adresses, horloge: Horloge) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "rappel", le=horloge.heure)
        horloge.avancer(timedelta(days=1, seconds=1))
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
        assert (ligne.etat, ligne.essais) == (Etat.RETARD, 0)
        assert await ecrits(base, acme) == []


async def test_une_date_deja_passee_n_est_pas_un_retard(
    documents: Adresses, horloge: Horloge
) -> None:
    # Un rappel « trois jours avant », pour un rendez-vous pris la veille.
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "rappel", le=horloge.heure - timedelta(days=2))
        await ouvriers.tout_faire()
        assert await ecrits(base, acme) == ["rappel"]


@pytest.mark.parametrize("interrompu", [True, False])
async def test_en_retard_meme_apres_un_essai(
    documents: Adresses, horloge: Horloge, *, interrompu: bool
) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "rappel")
        async with base.session(acme) as session:
            commence = horloge.heure if interrompu else None
            await session.execute(sa.update(LigneDeTravail).values(essais=1, commence_le=commence))
        # Le serveur est resté éteint un mois.
        horloge.avancer(timedelta(days=30))
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).etat == Etat.RETARD
        assert await ecrits(base, acme) == []


async def test_un_service_qui_ne_repond_pas_va_au_journal(
    documents: Adresses, caplog: pytest.LogCaptureFixture
) -> None:
    acme = creer_client(documents, "acme")

    async def appeler(_: AsyncSession, donnees: Nom) -> None:
        """Appelle un service qui ne répond pas.

        Args:
            _: Session de la base.
            donnees: Données du travail.

        Raises:
            TimeoutError: Toujours.
        """
        raise TimeoutError(donnees.nom)

    async with application(documents, quoi := travail(appeler, essais=1)) as (base, ouvriers):
        await lancer(base, acme, quoi, "messagerie")
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).erreur == IMPREVU.format(nom="TimeoutError")
    assert "essais.ecrire" in caplog.text


async def test_une_requete_a_toute_la_duree_du_travail(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connexion, "DUREE", 1)
    acme = creer_client(documents, "acme")

    async def compter_longtemps(session: AsyncSession, donnees: Nom) -> None:
        """Fait une requête plus longue que celles d'une page.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        await session.execute(sa.text("select pg_sleep(1.3)"))
        await ajouter(session, donnees.nom)

    async with application(documents, quoi := travail(compter_longtemps)) as (base, ouvriers):
        await lancer(base, acme, quoi, "long")
        await ouvriers.tout_faire()
        assert await ecrits(base, acme) == ["long"]


async def test_un_travail_regulier_revient(documents: Adresses, horloge: Horloge) -> None:
    # Il est 8 heures : la prochaine fois est demain à 7 heures.
    acme, quoi = creer_client(documents, "acme"), travail(chaque=Jour(7))
    async with application(documents, quoi) as (base, ouvriers):
        assert await ouvriers.tout_faire() == 0
        assert (await seul(base, acme)).a_faire_le == datetime(2026, 1, 6, 7, tzinfo=UTC)
        horloge.avancer(timedelta(hours=23))
        await ouvriers.tout_faire()
        assert await ecrits(base, acme) == ["chaque jour"]
        fait, suivant = await file(base, acme)
        assert (fait.etat, suivant.etat) == (Etat.FINI, Etat.ATTENTE)
        assert suivant.a_faire_le == datetime(2026, 1, 7, 7, tzinfo=UTC)


async def test_un_travail_regulier_manque_se_fait_une_fois(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")

    async def compter(session: AsyncSession, donnees: Nom) -> None:
        """Ajoute un document numéroté.

        Args:
            session: Session de la base.
            donnees: Début de son nom.
        """
        await ajouter(session, f"{donnees.nom} {len(await noms(session)) + 1}")

    async with application(documents, travail(compter, chaque=Jour(7))) as (base, ouvriers):
        await ouvriers.tout_faire()
        horloge.avancer(timedelta(days=10))
        await ouvriers.tout_faire()
        assert await ecrits(base, acme) == ["chaque jour 1"]
        assert (await file(base, acme))[-1].a_faire_le == datetime(2026, 1, 16, 7, tzinfo=UTC)


async def test_un_travail_regulier_revient_meme_apres_un_echec(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")

    async def refuser(_: AsyncSession, donnees: Nom) -> None:
        """Refuse le travail.

        Args:
            _: Session de la base.
            donnees: Données du travail.

        Raises:
            TravailRefuseError: Toujours.
        """
        raise TravailRefuseError(donnees.nom)

    async with application(documents, travail(refuser, chaque=Jour(7), essais=1)) as (base, equipe):
        await equipe.tout_faire()
        horloge.avancer(timedelta(hours=23))
        await equipe.tout_faire()
        rate, suivant = await file(base, acme)
    assert (rate.etat, suivant.etat) == (Etat.ECHEC, Etat.ATTENTE)
    assert suivant.a_faire_le == datetime(2026, 1, 7, 7, tzinfo=UTC)


async def test_un_travail_de_quinze_minutes_ne_se_double_pas(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    # Une seule fois : l'horloge n'avance que chez lui.
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def trainer(session: AsyncSession, donnees: Nom) -> None:
        """Prend vingt minutes, plus que son rythme.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        horloge.avancer(timedelta(minutes=20))
        await ajouter(session, donnees.nom)

    async with application(documents, travail(trainer, chaque=Minutes(15))) as (base, ouvriers):
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).a_faire_le == datetime(2026, 1, 5, 8, 15, tzinfo=UTC)
        horloge.avancer(timedelta(minutes=15))
        # Il finit à 8 h 35 : le tour de 8 h 30 est sauté, et non fait en retard.
        assert await ouvriers.tout_faire() == 1
        assert (await file(base, acme))[-1].a_faire_le == datetime(2026, 1, 5, 8, 45, tzinfo=UTC)


async def test_un_travail_frequent_qui_echoue_reprend_a_son_rythme(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def refuser(_: AsyncSession, __: Nom) -> None:
        """Refuse le travail, comme un laboratoire qui ne répond pas.

        Args:
            _: Session de la base.
            __: Données du travail.

        Raises:
            TravailRefuseError: Toujours.
        """
        raise TravailRefuseError("Le laboratoire ne répond pas.")

    async with application(documents, travail(refuser, chaque=Minutes(15))) as (base, equipe):
        await equipe.tout_faire()
        horloge.avancer(timedelta(minutes=15))
        essais: list[datetime] = []
        for _ in range(6):
            await equipe.tout_faire()
            attente = next(e for e in await file(base, acme) if e.etat == Etat.ATTENTE)
            essais.append(attente.a_faire_le)
            horloge.avancer(attente.a_faire_le - heure.maintenant())
        # Une minute, cinq minutes, puis à chaque quart d'heure : jamais six heures.
        minutes = [(8, 16), (8, 21), (8, 30), (8, 45), (9, 0), (9, 15)]
        assert essais == [datetime(2026, 1, 5, h, m, tzinfo=UTC) for h, m in minutes]
        # Une nuit de panne : un seul échec à lire, le dernier.
        for _ in range(12):
            await equipe.tout_faire()
            attente = next(e for e in await file(base, acme) if e.etat == Etat.ATTENTE)
            horloge.avancer(attente.a_faire_le - heure.maintenant())
        assert [e.etat for e in await file(base, acme)].count(Etat.ECHEC) == 1


async def test_ce_que_le_code_lance_garde_ses_echecs_et_ses_attentes(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def refuser(_: AsyncSession, donnees: Nom) -> None:
        """Refuse le travail.

        Args:
            _: Session de la base.
            donnees: Données du travail.

        Raises:
            TravailRefuseError: Toujours.
        """
        raise TravailRefuseError(donnees.nom)

    releve = travail(refuser, chaque=Minutes(15), essais=3)
    async with application(documents, releve) as (base, equipe):
        await equipe.tout_faire()
        async with base.session(acme) as session:
            for nom in ("analyse 12", "analyse 13"):
                await releve.lancer(session, Nom(nom=nom))
        # 1 minute, 5 minutes, puis les tours continuent.
        for _ in range(8):
            await equipe.tout_faire()
            horloge.avancer(timedelta(minutes=5))
        rates = [e.erreur for e in await file(base, acme) if e.etat == Etat.ECHEC]
    # Aucun tour ne refera ces deux analyses : leurs échecs restent, à côté du dernier tour raté.
    assert sorted(map(str, rates)) == ["analyse 12", "analyse 13", "chaque jour"]


async def test_un_travail_frequent_interrompu_au_dernier_essai_revient_au_tour_suivant(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    async with application(documents, travail(chaque=Minutes(15), essais=1)) as (base, ouvriers):
        await ouvriers.tout_faire()
        for _ in range(3):
            attente = next(e for e in await file(base, acme) if e.etat == Etat.ATTENTE)
            horloge.avancer(attente.a_faire_le - heure.maintenant())
            # L'application s'arrête au milieu.
            async with base.session(acme) as session:
                await session.execute(
                    sa.update(LigneDeTravail)
                    .where(LigneDeTravail.id == attente.id)
                    .values(essais=1, commence_le=heure.maintenant())
                )
            horloge.avancer(REPRISE)
            await ouvriers.tout_faire()
            (rate, suivant) = await file(base, acme)
            assert (rate.etat, rate.erreur) == (Etat.ECHEC, INTERROMPU)
            assert suivant.a_faire_le - heure.maintenant() <= timedelta(minutes=15)


async def test_un_nouvel_essai_suit_le_rythme_de_la_nouvelle_version(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def refuser(_: AsyncSession, __: Nom) -> None:
        """Refuse le travail.

        Args:
            _: Session de la base.
            __: Données du travail.

        Raises:
            TravailRefuseError: Toujours.
        """
        raise TravailRefuseError("Le laboratoire ne répond pas.")

    async with application(documents, travail(refuser, chaque=Jour(9))) as (base, equipe):
        await equipe.tout_faire()
        for _ in range(4):
            attente = await seul(base, acme)
            horloge.avancer(attente.a_faire_le - heure.maintenant())
            await equipe.tout_faire()
        assert (await seul(base, acme)).a_faire_le - heure.maintenant() == timedelta(hours=2)
    async with application(documents, travail(refuser, chaque=Minutes(15))) as (base, equipe):
        await equipe.tout_faire()
        assert (await seul(base, acme)).a_faire_le - heure.maintenant() <= timedelta(minutes=15)


async def test_un_travail_frequent_ne_remplit_pas_la_page(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def relever(_: AsyncSession, __: Nom) -> None:
        """Ne laisse rien : seul le passage compte.

        Args:
            _: Session de la base.
            __: Données du travail.
        """

    souvent = travail(relever, nom="essais.souvent", chaque=Minutes(60))
    chaque_jour = travail(relever, nom="essais.chaque-jour", chaque=Jour(7))
    async with application(documents, souvent, chaque_jour) as (base, ouvriers):
        for _ in range(49):
            await ouvriers.tout_faire()
            horloge.avancer(timedelta(hours=1))
        await ouvriers.tout_faire()
        finis = [e.genre for e in await file(base, acme) if e.etat == Etat.FINI]
        # Un jour de réussites pour l'un, les sept jours habituels pour l'autre.
        assert 24 <= finis.count(souvent.nom) <= 25
        assert finis.count(chaque_jour.nom) == 2


async def test_un_travail_regulier_retire_du_code_disparait(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    async with application(documents, travail(chaque=Jour(7))) as (_, ouvriers):
        await ouvriers.tout_faire()
    horloge.avancer(timedelta(days=1))
    async with application(documents) as (base, ouvriers):
        await ouvriers.tout_faire()
        assert await file(base, acme) == []


async def test_un_nouveau_rythme_vaut_pour_la_prochaine_fois(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    async with application(documents, travail(chaque=Mois(1, 7))) as (base, ouvriers):
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).a_faire_le == datetime(2026, 2, 1, 7, tzinfo=UTC)
    async with application(documents, travail(chaque=Jour(9))) as (base, ouvriers):
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).a_faire_le == datetime(2026, 1, 5, 9, tzinfo=UTC)
    # L'application est installée à Paris, et non à Abidjan.
    ailleurs, quoi = ZoneInfo("Europe/Paris"), travail(chaque=Jour(9, 30))
    async with application(documents, quoi, fuseau=ailleurs) as (base, ouvriers):
        await ouvriers.tout_faire()
        assert (await seul(base, acme)).a_faire_le == datetime(2026, 1, 5, 8, 30, tzinfo=UTC)
        # Celui qui est manqué reste à faire : l'heure n'a pas changé, elle est passée.
        horloge.avancer(timedelta(hours=1))
        assert await ouvriers.tout_faire() == 1


async def test_une_horloge_qui_recule_ne_fait_pas_deux_fois(
    documents: Adresses, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    # Une seule fois : l'horloge ne recule que chez lui.
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")

    async def reculer(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, pendant que le serveur se remet à l'heure.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        horloge.avancer(timedelta(seconds=-2))
        await ajouter(session, donnees.nom)

    async with application(documents, travail(reculer, chaque=Jour(7))) as (base, ouvriers):
        await ouvriers.tout_faire()
        horloge.avancer(timedelta(hours=23))
        await ouvriers.tout_faire()
        assert (await file(base, acme))[-1].a_faire_le == datetime(2026, 1, 7, 7, tzinfo=UTC)


async def test_un_rythme_faux_n_arrete_pas_les_autres(documents: Adresses) -> None:
    acme, globex = (creer_client(documents, nom) for nom in ("acme", "globex"))

    class Jamais:
        """Un rythme écrit par une équipe, avec une faute."""

        def suivant(self, apres: datetime, fuseau: ZoneInfo) -> datetime:
            """Échoue.

            Args:
                apres: Date de départ.
                fuseau: Fuseau du lieu.

            Raises:
                ZeroDivisionError: Toujours.
            """
            raise ZeroDivisionError(apres, fuseau)

    bon = travail()
    faux = travail(nom="essais.faux", chaque=Jamais())
    async with application(documents, bon, faux) as (base, ouvriers):
        await lancer(base, acme, bon, "un")
        await lancer(base, globex, bon, "deux")
        ouvriers.demarrer()

        async def finis() -> bool:
            """Dit si le bon travail est fait chez les deux.

            Returns:
                Vrai quand les deux documents sont là.
            """
            return [await ecrits(base, client) for client in (acme, globex)] == [["un"], ["deux"]]

        await attendre(finis)
        await ouvriers.arreter()


async def test_un_client_ajoute_a_ses_travaux_sans_attendre(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "RYTHME", 0.05)
    async with application(documents, travail(chaque=Jour(7))) as (base, ouvriers):
        ouvriers.demarrer()
        await asyncio.sleep(0.5)
        acme = creer_client(documents, "acme")

        async def prevu() -> bool:
            """Dit si son travail régulier est dans la file.

            Returns:
                Vrai quand il y est.
            """
            return len(await file(base, acme)) == 1

        await attendre(prevu)
        await ouvriers.arreter()


async def test_un_client_ajoute_puis_ferme_un_instant_n_est_pas_oublie(
    documents: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "RYTHME", 0.05)
    acme, moteur = creer_client(documents, "acme"), migrer.ouvrir(documents.proprietaire)
    async with application(documents, travail(chaque=Jour(7))) as (base, ouvriers):
        async with moteur.begin() as remise:
            # Ce que fait « tenant restaurer » pendant qu'il remet ce client.
            await remise.execute(
                sa.text("select pg_advisory_xact_lock(:fermeture, :cle)"),
                {"fermeture": connexion.FERMETURE, "cle": connexion.cle_de_fermeture(acme)},
            )
            ouvriers.demarrer()
            await asyncio.sleep(0.5)

        async def prevu() -> bool:
            """Dit si son travail régulier est dans la file.

            Returns:
                Vrai quand il y est.
            """
            return len(await file(base, acme)) == 1

        await attendre(prevu)
        await ouvriers.arreter()
    await moteur.dispose()


async def test_une_autre_copie_reprend_un_long_travail(
    documents: Adresses, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "RYTHME", 0.05)
    acme, commence = creer_client(documents, "acme"), asyncio.Event()

    async def se_bloquer(session: AsyncSession, donnees: Nom) -> None:
        """Ne finit jamais : sa copie s'arrêtera avant.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        await ajouter(session, donnees.nom)
        commence.set()
        await asyncio.Event().wait()

    bloque = travail(se_bloquer)
    async with (
        application(documents, bloque) as (base, a),
        application(documents, travail()) as (_, b),
    ):
        await lancer(base, acme, bloque, "rapport")
        a.demarrer()
        await asyncio.wait_for(commence.wait(), 10)
        b.demarrer()
        # L'autre copie vient voir plusieurs fois, bien après la minute de grâce. Rien à faire.
        horloge.avancer(REPRISE * 5)
        await asyncio.sleep(1)
        assert await ecrits(base, acme) == []
        await a.arreter()

        async def repris() -> bool:
            """Dit si l'autre copie l'a fait.

            Returns:
                Vrai quand le document est là.
            """
            return await ecrits(base, acme) == ["rapport"]

        await attendre(repris)
        await b.arreter()


async def test_un_travail_inconnu_est_signale(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents) as (base, ouvriers):
        await lancer(base, acme, quoi, "orphelin")
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
    assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, INCONNU)


async def test_des_donnees_d_une_autre_version_sont_signalees(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail(essais=1)
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "ancien")
        async with base.session(acme) as session:
            await session.execute(sa.update(LigneDeTravail).values(donnees={"nom": 3}))
        await ouvriers.tout_faire()
        ligne = await seul(base, acme)
    assert (ligne.etat, ligne.erreur) == (Etat.ECHEC, ILLISIBLE)


async def test_rien_ne_se_fait_chez_un_client_suspendu(documents: Adresses) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, "suspendu")
        executer(documents, "update kora.tenants set actif = false")
        assert await ouvriers.tout_faire() == 0
        executer(documents, "update kora.tenants set actif = true")
        assert await ouvriers.tout_faire() == 1


async def test_un_client_suspendu_au_milieu_garde_le_reste(documents: Adresses) -> None:
    acme = creer_client(documents, "acme")

    async def suspendre(session: AsyncSession, donnees: Nom) -> None:
        """Écrit, pendant que l'administrateur du serveur suspend le client.

        Args:
            session: Session de la base.
            donnees: Nom du document.
        """
        executer(documents, "update kora.tenants set actif = false")
        await ajouter(session, donnees.nom)

    async with application(documents, quoi := travail(suspendre)) as (base, ouvriers):
        await lancer(base, acme, quoi, "un", "deux")
        assert await ouvriers.tout_faire() == 1
        assert len(await ecrits(base, acme)) == 1


async def test_les_travaux_termines_s_effacent(documents: Adresses, horloge: Horloge) -> None:
    acme = creer_client(documents, "acme")
    bon, perdu = travail(), travail(nom="essais.retire")
    async with application(documents, bon) as (base, ouvriers):
        await lancer(base, acme, bon, "bon")
        await lancer(base, acme, perdu, "perdu")
        await ouvriers.tout_faire()
        assert {ligne.etat for ligne in await file(base, acme)} == {Etat.FINI, Etat.ECHEC}
        horloge.avancer(timedelta(days=8))
        await ouvriers.tout_faire()
        assert {ligne.etat for ligne in await file(base, acme)} == {Etat.ECHEC}
        horloge.avancer(timedelta(days=83))
        await ouvriers.tout_faire()
        assert await file(base, acme) == []


async def test_les_reveils_ne_s_entassent_pas(documents: Adresses, horloge: Horloge) -> None:
    acme, quoi = creer_client(documents, "acme"), travail()
    async with application(documents, quoi) as (base, ouvriers):
        await lancer(base, acme, quoi, *map(str, range(20)))
        ouvriers.demarrer()

        async def finis() -> bool:
            """Dit si tout est fait.

            Returns:
                Vrai quand il y a vingt documents.
            """
            return len(await ecrits(base, acme)) == 20

        async def en_attente() -> list[tuple[object, ...]]:
            """Donne les travaux pas encore faits.

            Returns:
                L'état de chacun, ses essais, son début et sa dernière erreur.
            """
            return [
                (ligne.etat, ligne.essais, ligne.commence_le, ligne.erreur)
                for ligne in await file(base, acme)
                if ligne.etat != Etat.FINI
            ]

        await attendre(finis, en_attente)
        # Chaque essai a laissé un réveil, une minute plus tard. Plus rien à faire : ils partent.
        horloge.avancer(REPRISE)

        async def restants() -> int | None:
            """Compte les réveils échus.

            Returns:
                Leur nombre.
            """
            async with base.session(acme) as session:
                return await session.scalar(
                    sa.text("select count(*) from public.kora_reveils(:le)"), {"le": horloge.heure}
                )

        async def oublies() -> bool:
            """Dit s'il ne reste aucun réveil.

            Returns:
                Vrai quand il n'y en a plus.
            """
            ouvriers.reveiller()
            return await restants() == 0

        await attendre(oublies, restants)
        await ouvriers.arreter()


@pytest.mark.parametrize(
    ("declarer", "raison"),
    [
        (lambda: travail(nom="Rappel"), "le module, un point"),
        (lambda: travail(nom="essais"), "le module, un point"),
        (lambda: travail(essais=0), "au moins un essai"),
        (
            lambda: Travail("essais.lire", "Lire", Oblige, lire_oblige, chaque=Jour(7)),
            "personne ne remplit « nom »",
        ),
    ],
)
async def test_une_declaration_fausse_est_refusee(
    declarer: Callable[[], object], raison: str
) -> None:
    with pytest.raises(TravailMalDeclareError, match=raison):
        declarer()


async def test_deux_travaux_ne_portent_pas_le_meme_nom() -> None:
    with pytest.raises(TravailMalDeclareError, match=r"« essais\.ecrire »"):
        Ouvriers(Base(None), [travail(), travail()], ABIDJAN)


class Oblige(Forme):
    """Données dont un champ n'a pas de valeur de départ.

    Attributes:
        nom: Un nom.
    """

    nom: str


async def lire_oblige(_: AsyncSession, donnees: Oblige) -> None:
    """Ne fait rien.

    Args:
        _: Session de la base.
        donnees: Les données.
    """
    del donnees
