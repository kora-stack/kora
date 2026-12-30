"""Ce que l'application note d'un travail de fond, pour la console de diagnostic."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import carnet as module
from app import projet, services
from app.base.connexion import Base
from app.carnet import Carnet
from app.travaux import ouvriers as fichier
from app.travaux.ouvriers import DELAIS, REPRISE, Ouvriers
from app.travaux.rythme import Jour, Minutes, Rythme
from app.travaux.suivi import abandonner, relancer
from app.travaux.tables import Etat
from app.travaux.travail import Travail, TravailRefuseError
from tests.donnees import Adresses, Horloge, creer_client, creer_compte, executer, ouverte
from tests.test_carnet import NOM, SECRETS, de_sorte, tout
from tests.test_corbeille import documents
from tests.test_travaux import ABIDJAN, Nom, ecrire, file, lancer, travail

__all__ = ["documents"]

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def application(
    adresses: Adresses, donnees: Path, *travaux: Travail[Nom]
) -> AsyncGenerator[tuple[Base, Ouvriers, Carnet]]:
    """Ouvre la base comme une application qui tient un carnet.

    Args:
        adresses: Adresses de la base.
        donnees: Dossier de l'application.
        *travaux: Ce qu'elle sait faire.

    Yields:
        La base, les ouvriers et le carnet.
    """
    carnet = Carnet(donnees / module.DOSSIER)
    async with ouverte(adresses.application) as base:
        base.chronometrer()
        yield base, Ouvriers(base, travaux, ABIDJAN, carnet=carnet), carnet


def notees(carnet: Carnet) -> list[dict[str, Any]]:
    """Lit les notes des travaux, une fois tout écrit.

    Args:
        carnet: Le carnet.

    Returns:
        Les notes, dans l'ordre.
    """
    carnet.vider()
    assert carnet.dossier is not None
    return de_sorte(carnet.dossier, "travail")


async def test_un_travail_rate_dit_sa_ligne_mais_aucun_nom(
    documents: Adresses, tmp_path: Path, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")

    async def rappeler(session: AsyncSession, donnees: Nom) -> None:
        """Cherche un patient, puis échoue en le nommant.

        Args:
            session: Session de la base.
            donnees: Son nom.

        Raises:
            LookupError: Toujours.
        """
        await session.execute(sa.text(f"select '{NOM}'"))
        raise LookupError(donnees.nom)

    quoi = travail(rappeler)
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, NOM)
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["travail"] == "essais.ecrire"
    assert note["titre"] == "Écrire un document"
    assert note["client.id"] == str(acme)
    assert (note["essai"], note["essais"], note["raison"]) == (1, 6, "imprevu")
    assert datetime.fromisoformat(note["prochain"]) == horloge.heure + DELAIS[0]
    assert note["exception.type"] == "LookupError"
    assert note["code.function.name"] == "rappeler"
    assert note["duree_ms"] >= note["base_ms"] >= 0
    assert "recherches" not in note
    for secret in SECRETS:
        assert secret not in tout(tmp_path / module.DOSSIER)


async def test_un_refus_ne_note_pas_la_phrase_du_service(
    documents: Adresses, tmp_path: Path
) -> None:
    acme = creer_client(documents, "acme")

    async def refuser(_: AsyncSession, donnees: Nom) -> None:
        """Refuse, avec ce que le service a répondu.

        Args:
            _: Session de la base.
            donnees: Le nom cité.

        Raises:
            TravailRefuseError: Toujours.
        """
        raise TravailRefuseError(f"Boîte de {donnees.nom} pleine", definitif=True)

    quoi = travail(refuser)
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, NOM)
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["raison"] == "refus"
    assert "prochain" not in note
    assert "exception.type" not in note
    for secret in SECRETS:
        assert secret not in tout(tmp_path / module.DOSSIER)


async def test_un_code_de_service_qui_manque_se_reconnait(
    documents: Adresses, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "rappel")
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["raison"] == "service"
    assert "prochain" not in note


async def test_un_travail_trop_long_dit_ou_il_attendait(
    documents: Adresses, tmp_path: Path
) -> None:
    acme = creer_client(documents, "acme")

    async def dormir(_: AsyncSession, donnees: Nom) -> None:
        """Ne finit jamais.

        Args:
            _: Session de la base.
            donnees: Données du travail.
        """
        del donnees
        await asyncio.sleep(60)

    quoi = travail(dormir, essais=1, duree=timedelta(milliseconds=200))
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "long")
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["raison"] == "trop_long"
    assert note["exception.type"] == "TimeoutError"
    assert note["code.function.name"] == "dormir"


async def test_un_travail_reussi_se_note_seulement_s_il_avait_rate(
    documents: Adresses, tmp_path: Path, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    ratera = [True]

    async def hesiter(session: AsyncSession, donnees: Nom) -> None:
        """Échoue la première fois.

        Args:
            session: Session de la base.
            donnees: Nom du document.

        Raises:
            LookupError: La première fois.
        """
        if ratera.pop() if ratera else False:
            raise LookupError
        await ecrire(session, donnees)

    quoi = travail(hesiter)
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "facture")
        await ouvriers.tout_faire()
        horloge.avancer(DELAIS[0])
        await ouvriers.tout_faire()
        await lancer(base, acme, quoi, "devis")
        await ouvriers.tout_faire()
        notes = notees(carnet)

    assert [(note["essai"], note["raison"]) for note in notes] == [(1, "imprevu"), (2, "")]
    assert notes[0]["travail.id"] == notes[1]["travail.id"]


async def test_un_travail_lent_dit_ses_recherches(
    documents: Adresses, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fichier, "LONG", 0)
    acme = creer_client(documents, "acme")
    quoi = travail()
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, NOM)
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["raison"] == ""
    assert any(r["db.query.text"].lower().startswith("insert") for r in note["recherches"])
    for secret in SECRETS:
        assert secret not in tout(tmp_path / module.DOSSIER)


async def test_un_travail_qui_ne_se_fera_plus_se_note(
    documents: Adresses, tmp_path: Path, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = creer_client(documents, "acme")
    quoi, retire = travail(essais=1), travail(nom="essais.retire")

    async def mourir(*_: object) -> None:
        """S'arrête au milieu, comme un serveur que l'on débranche.

        Args:
            *_: Peu importe.
        """

    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "coupé")
        with monkeypatch.context() as patch:
            patch.setattr(ouvriers, "_essayer", mourir)
            await ouvriers.tout_faire()
        horloge.avancer(REPRISE)
        await ouvriers.tout_faire()
        await lancer(base, acme, retire, "ancien")
        await ouvriers.tout_faire()
        notes = notees(carnet)

    assert [(note["travail"], note["raison"]) for note in notes] == [
        ("essais.ecrire", "interrompu"),
        ("essais.retire", "inconnu"),
    ]
    assert all("prochain" not in note for note in notes)


async def test_un_travail_regulier_dit_qu_il_reussit_le_lendemain(
    documents: Adresses, tmp_path: Path, horloge: Horloge
) -> None:
    creer_client(documents, "acme")
    ratera = [True]

    async def hesiter(_: AsyncSession, donnees: Nom) -> None:
        """Échoue le premier jour.

        Args:
            _: Session de la base.
            donnees: Nom du document.

        Raises:
            LookupError: Le premier jour.
        """
        if ratera:
            ratera.clear()
            raise LookupError

    quoi = travail(hesiter, chaque=Jour(7), essais=1)
    async with application(documents, tmp_path, quoi) as (_, ouvriers, carnet):
        horloge.avancer(timedelta(hours=23))
        for _jour in range(3):
            await ouvriers.tout_faire()
            horloge.avancer(timedelta(days=1))
        notes = notees(carnet)

    # Un autre client, sans échec, ne note rien.
    ceux = {note["client.id"] for note in notes if note["raison"]}
    assert {note["client.id"] for note in notes} == ceux
    assert notes[0]["raison"] == "imprevu"
    assert notes[-1]["raison"] == ""
    assert all(note["regulier"] for note in notes)


async def test_un_travail_devenu_trop_vieux_le_dit(
    documents: Adresses, tmp_path: Path, horloge: Horloge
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

    quoi, jamais = travail(refuser), travail(nom="essais.jamais")
    async with application(documents, tmp_path, quoi, jamais) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "facture")
        await ouvriers.tout_faire()
        await lancer(base, acme, jamais, "devis")
        horloge.avancer(timedelta(days=3))
        await ouvriers.tout_faire()
        notes = notees(carnet)

    # L'autre n'a jamais échoué : il attend une décision, et la page « Travaux » le montre.
    assert [note["raison"] for note in notes] == ["refus", "retard"]
    assert "prochain" not in notes[1]


async def test_ranger_l_echec_ne_compte_pas_dans_l_essai(
    documents: Adresses, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = creer_client(documents, "acme")

    async def echouer(session: AsyncSession, donnees: Nom) -> None:
        """Échoue aussitôt.

        Args:
            session: Session de la base.
            donnees: Données du travail.

        Raises:
            LookupError: Toujours.
        """
        raise LookupError

    quoi = travail(echouer)
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await lancer(base, acme, quoi, "facture")
        remettre = ouvriers._remettre  # pyright: ignore[reportPrivateUsage]

        async def lentement(session: AsyncSession, *recus: Any, **autres: Any) -> Any:  # noqa: ANN401
            """Range l'échec dans une base très occupée.

            Args:
                session: Session de la base.
                *recus: Ce que reçoit « _remettre ».
                **autres: De même.

            Returns:
                Ce qu'il rend.
            """
            await session.execute(sa.text("select pg_sleep(0.5)"))
            return await remettre(session, *recus, **autres)

        monkeypatch.setattr(ouvriers, "_remettre", lentement)
        await ouvriers.tout_faire()
        [note] = notees(carnet)

    assert note["base_ms"] <= note["duree_ms"]
    assert note["base_ms"] < 500


def montres(notes: list[dict[str, Any]]) -> set[str]:
    """Dit les travaux que la console montre comme ratés, comme « internal/incidents » le fait.

    Args:
        notes: Les notes, dans l'ordre.

    Returns:
        Leurs identifiants.
    """
    rates: dict[str, dict[str, Any]] = {}
    for note in notes:
        for remplace in note.get("travail.remplace", []):
            rates.pop(remplace, None)
        if note["raison"]:
            rates[note["travail.id"]] = note
            continue
        rates.pop(note["travail.id"], None)
        if note["regulier"]:
            memes = [
                n for n, r in rates.items() if r["regulier"] and r["travail"] == note["travail"]
            ]
            for meme in memes:
                del rates[meme]
    return set(rates)


async def en_echec(base: Base, client: UUID) -> set[str]:
    """Dit les travaux en échec que la page « Travaux » montre.

    Args:
        base: La base ouverte.
        client: Le client.

    Returns:
        Leurs identifiants.
    """
    return {str(ligne.id) for ligne in await file(base, client) if ligne.etat == Etat.ECHEC}


class Laboratoire:
    """Un travail qui revient, et qui rate tant que le laboratoire est en panne.

    Attributes:
        en_panne: Vrai au départ.
        quoi: Le travail.
    """

    def __init__(self, chaque: Rythme) -> None:
        """Prépare le travail.

        Args:
            chaque: Quand il revient.
        """
        self.en_panne = True
        self.quoi = travail(self.relever, chaque=chaque, essais=1)

    async def relever(self, _: AsyncSession, donnees: Nom) -> None:
        """Relève les résultats.

        Args:
            _: Session de la base.
            donnees: Données du travail.

        Raises:
            LookupError: Le laboratoire est en panne.
        """
        del donnees
        if self.en_panne:
            raise LookupError

    async def passer(self, base: Base, ouvriers: Ouvriers, client: UUID, horloge: Horloge) -> None:
        """Avance jusqu'à la prochaine fois, et la fait.

        Args:
            base: La base ouverte.
            ouvriers: Les ouvriers.
            client: Le client.
            horloge: L'heure du test.
        """
        attente = next(ligne for ligne in await file(base, client) if ligne.etat == Etat.ATTENTE)
        horloge.avancer(attente.a_faire_le - horloge.heure)
        await ouvriers.tout_faire()


@pytest.mark.parametrize("decision", ["relancer", "abandonner"])
async def test_une_nuit_d_echecs_quitte_la_console_avec_le_dernier(
    documents: Adresses, tmp_path: Path, horloge: Horloge, decision: str
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    labo = Laboratoire(Minutes(15))
    async with application(documents, tmp_path, labo.quoi) as (base, ouvriers, carnet):
        awa = await creer_compte(base, acme, "awa@acme.test")
        await ouvriers.tout_faire()
        for _ in range(12):
            await labo.passer(base, ouvriers, acme, horloge)
            # La console dit la même chose que la page « Travaux » : le dernier échec, seul.
            assert montres(notees(carnet)) == await en_echec(base, acme)
        (dernier,) = await en_echec(base, acme)

        labo.en_panne = False
        async with base.session(acme) as session:
            if decision == "relancer":
                await relancer(session, ouvriers.connus, UUID(dernier), awa.id)
            else:
                await abandonner(session, ouvriers, UUID(dernier), awa.id)
        await ouvriers.tout_faire()
        assert montres(notees(carnet)) == set()

        await labo.passer(base, ouvriers, acme, horloge)
        assert montres(notees(carnet)) == await en_echec(base, acme) == set()


async def test_un_tour_interrompu_remplace_aussi_celui_d_avant(
    documents: Adresses, tmp_path: Path, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    labo = Laboratoire(Minutes(15))

    async def mourir(*_: object) -> None:
        """S'arrête au milieu, comme un serveur que l'on débranche.

        Args:
            *_: Peu importe.
        """

    async with application(documents, tmp_path, labo.quoi) as (base, ouvriers, carnet):
        await ouvriers.tout_faire()
        await labo.passer(base, ouvriers, acme, horloge)
        with monkeypatch.context() as patch:
            patch.setattr(ouvriers, "_essayer", mourir)
            await labo.passer(base, ouvriers, acme, horloge)
        horloge.avancer(REPRISE)
        await ouvriers.tout_faire()
        notes = notees(carnet)
        assert [note["raison"] for note in notes] == ["imprevu", "interrompu"]
        assert montres(notes) == await en_echec(base, acme)


async def test_abandonner_l_echec_de_mardi_laisse_celui_de_lundi(
    documents: Adresses, tmp_path: Path, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    labo = Laboratoire(Jour(9))
    async with application(documents, tmp_path, labo.quoi) as (base, ouvriers, carnet):
        awa = await creer_compte(base, acme, "awa@acme.test")
        await ouvriers.tout_faire()
        await labo.passer(base, ouvriers, acme, horloge)
        lundi = await en_echec(base, acme)
        await labo.passer(base, ouvriers, acme, horloge)
        (mardi,) = await en_echec(base, acme) - lundi
        assert montres(notees(carnet)) == lundi | {mardi}

        async with base.session(acme) as session:
            await abandonner(session, ouvriers, UUID(mardi), awa.id)
        assert montres(notees(carnet)) == await en_echec(base, acme) == lundi


async def test_un_travail_que_le_code_ne_demande_plus_quitte_la_console(
    documents: Adresses, tmp_path: Path, horloge: Horloge
) -> None:
    acme = creer_client(documents, "acme")
    executer(documents, "update kora.tenants set actif = false where identifiant <> 'acme'")
    labo = Laboratoire(Minutes(15))
    quoi = travail(labo.relever, chaque=Minutes(15))
    async with application(documents, tmp_path, quoi) as (base, ouvriers, carnet):
        await ouvriers.tout_faire()
        await labo.passer(base, ouvriers, acme, horloge)
        assert len(montres(notees(carnet))) == 1
    # La nouvelle version l'a retiré : son prochain essai n'aura jamais lieu.
    async with application(documents, tmp_path, travail(nom="essais.autre")) as (
        base,
        ouvriers,
        carnet,
    ):
        await ouvriers.tout_faire()
        assert await file(base, acme) == []
        assert montres(notees(carnet)) == set()
