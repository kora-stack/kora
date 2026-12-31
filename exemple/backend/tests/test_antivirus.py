"""Un fichier n'est gardé que si l'antivirus l'a vraiment lu."""

import asyncio
import errno
import io
import json
import logging
import marshal
import os
import socket
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any, override

import pytest

from app.fichiers import antivirus
from app.fichiers.antivirus import (
    ETAT,
    FAUX_VIRUS,
    AntivirusMuetError,
    ClamAV,
    Controle,
    NonLuError,
    Prise,
    Systeme,
    Veille,
    VirusError,
    Windows,
    trouver,
)
from app.reglages import Antivirus
from app.secours.fichiers import insister
from tests.clamav import TROP_PLEIN, VIRUS, FauxClamAV, faux_clamav

pytestmark = pytest.mark.anyio


@pytest.fixture
def service() -> Iterator[FauxClamAV]:
    """Lance un faux ClamAV.

    Yields:
        Le service.
    """
    with faux_clamav() as service:
        yield service


@pytest.fixture
def sain(tmp_path: Path) -> Path:
    """Écrit un fichier sans virus, plus grand qu'un morceau.

    Args:
        tmp_path: Dossier temporaire du test.

    Returns:
        Le fichier.
    """
    fichier = tmp_path / "sain"
    fichier.write_bytes(os.urandom(900_000))
    return fichier


async def test_un_fichier_sain_passe(
    service: FauxClamAV, sain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antivirus, "_MORCEAU", 100_000)
    controle = Controle(ClamAV(service.adresse), "exige")
    await controle.controler(sain)
    await controle.controler(sain)
    # Le faux virus n'est montré qu'une fois ; le fichier est lu en entier.
    lu = await asyncio.to_thread(sain.read_bytes)
    assert service.recus == [FAUX_VIRUS, lu, lu]


async def test_un_virus_est_refuse(service: FauxClamAV, tmp_path: Path) -> None:
    fichier = tmp_path / "virus"
    await asyncio.to_thread(fichier.write_bytes, VIRUS)
    with pytest.raises(VirusError, match=r"Essai\.Virus"):
        await Controle(ClamAV(service.adresse), "exige").controler(fichier)
    # « aucun » : personne ne regarde.
    await Controle(ClamAV("127.0.0.1:1"), "aucun").controler(fichier)


async def test_un_antivirus_aveugle_n_est_pas_cru(
    service: FauxClamAV, sain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controle = Controle(ClamAV(service.adresse), "exige")
    await controle.controler(sain)
    service.aveugle = True
    # L'essai précédent suffit encore un moment.
    await controle.controler(sain)
    monkeypatch.setattr(antivirus, "CONFIANCE", 0)
    controle = Controle(ClamAV(service.adresse), "exige")
    with pytest.raises(AntivirusMuetError, match="signatures"):
        await controle.controler(sain)


async def test_un_antivirus_muet_fait_refuser(service: FauxClamAV, sain: Path) -> None:
    with pytest.raises(AntivirusMuetError, match="ne répond pas sur"):
        await Controle(ClamAV("127.0.0.1:1"), "exige").controler(sain)
    with pytest.raises(AntivirusMuetError, match="pas installé"):
        await Controle(ClamAV(portes=("/rien/ici",)), "exige").controler(sain)
    # Une adresse mal écrite n'est pas une panne imprévue.
    for adresse in ("clamav..local:3310", f"{'a' * 64}:3310", "127.0.0.1:99999"):
        with pytest.raises(AntivirusMuetError, match="ne répond pas sur"):
            await Controle(ClamAV(adresse), "exige").controler(sain)


async def test_ce_qui_n_est_pas_lu_en_entier_est_refuse(
    service: FauxClamAV, sain: Path, tmp_path: Path
) -> None:
    controle = Controle(ClamAV(service.adresse), "exige")
    plein = tmp_path / "plein"
    await asyncio.to_thread(plein.write_bytes, TROP_PLEIN)
    with pytest.raises(NonLuError, match="en entier") as refus:
        await controle.controler(plein)
    assert "MaxRecursion" in refus.value.cause
    service.limite = 10_000
    for coupe in (False, True):
        service.coupe = coupe
        with pytest.raises(NonLuError) as refus:
            await controle.controler(sain)
        assert "StreamMaxLength" in refus.value.cause


class Lent(io.BytesIO):
    """Un contenu dont la suite n'arrive qu'après un événement.

    Attributes:
        demandee: Réglé quand la suite est demandée.
    """

    def __init__(self, suite: Event) -> None:
        """Prépare deux morceaux de 20 000 octets.

        Args:
            suite: Ce que le second attend.
        """
        super().__init__(bytes(40_000))
        self.demandee = Event()
        self._suite = suite

    def read(self, _taille: int | None = -1, /) -> bytes:
        """Lit un morceau.

        Args:
            _taille: Sans effet : un morceau a toujours la même.

        Returns:
            Le morceau.
        """
        if self.tell():
            self.demandee.set()
            assert self._suite.wait(10)
        return super().read(20_000)


@pytest.fixture
def prises(monkeypatch: pytest.MonkeyPatch) -> list[Prise]:
    """Retient chaque connexion ouverte vers ClamAV.

    Args:
        monkeypatch: Le montage de pytest.

    Returns:
        Les connexions, dans l'ordre.
    """
    ouvertes: list[Prise] = []

    class Suivie(Prise):
        """Une connexion qui s'inscrit."""

        def __init__(self, famille: int, genre: int, protocole: int) -> None:
            """Ouvre la connexion et la retient.

            Args:
                famille: IPv4 ou IPv6.
                genre: Le genre de connexion.
                protocole: Le protocole.
            """
            super().__init__(famille, genre, protocole)
            ouvertes.append(self)

    monkeypatch.setattr(antivirus, "Prise", Suivie)
    return ouvertes


async def fermees(prises: list[Prise]) -> bool:
    """Attend, deux secondes au plus, que des connexions se ferment : asyncio le fait juste après.

    Args:
        prises: Les connexions.

    Returns:
        Vrai si toutes le sont, et s'il y en a eu.
    """
    for _ in range(200):
        if prises and all(prise.fileno() == -1 for prise in prises):
            return True
        await asyncio.sleep(0.01)
    return False


async def test_chaque_adresse_est_essayee(
    service: FauxClamAV, prises: list[Prise], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Un nom comme « localhost » en donne plusieurs. IPv6 peut être coupé sur le serveur : créer la
    # connexion échoue alors déjà. Et ClamAV peut n'écouter que sur l'une d'elles.
    adresses = [(65_000, ("::1", 1)), (socket.AF_INET, ("127.0.0.1", 1))]

    async def donner(*_: object, **__: object) -> list[tuple[int, int, int, str, Any]]:
        """Remplace la recherche du nom.

        Args:
            *_: Le nom et le port, sans effet ici.
            **__: Le genre de connexion, sans effet ici.

        Returns:
            Les adresses, comme « getaddrinfo ».
        """
        return [(famille, socket.SOCK_STREAM, 0, "", adresse) for famille, adresse in adresses]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", donner)
    clamav = ClamAV("localhost:3310")
    with pytest.raises(AntivirusMuetError, match="ne répond pas sur"):
        await clamav.chercher(io.BytesIO(b"sain"))
    adresses.append((socket.AF_INET, ("127.0.0.1", service.server_address[1])))
    assert await clamav.chercher(io.BytesIO(b"sain")) is None
    assert await fermees(prises)


async def test_une_connexion_coupee_se_ferme_quand_meme(
    service: FauxClamAV, monkeypatch: pytest.MonkeyPatch
) -> None:
    ouvertes: list[Prise] = []

    class Coupee(Prise):
        """Une connexion dont le système refuse la fin, comme après une coupure.

        Après une vraie coupure, Windows ne refuse que de temps en temps, selon l'instant. Un sens
        qui n'existe pas donne le même refus à coup sûr, sur tous les systèmes.
        """

        @override
        def shutdown(self, how: int, /) -> None:
            """Demande une fin que le système refuse.

            Args:
                how: Le sens à fermer, remplacé.
            """
            ouvertes.append(self)
            super().shutdown(99)

        @override
        def close(self) -> None:
            """Ferme. Hors de Windows, asyncio n'appelle pas « shutdown » : c'est fait ici."""
            if not ouvertes:
                self.shutdown(socket.SHUT_RDWR)
            super().close()

    monkeypatch.setattr(antivirus, "Prise", Coupee)
    service.limite = 1
    with pytest.raises(NonLuError):
        await ClamAV(service.adresse).chercher(io.BytesIO(b"trop grand"))
    assert await fermees(ouvertes)


async def test_la_connexion_se_ferme_dans_tous_les_cas(
    service: FauxClamAV, prises: list[Prise]
) -> None:
    clamav = ClamAV(service.adresse)
    assert await clamav.chercher(io.BytesIO(b"sain")) is None
    assert await clamav.chercher(io.BytesIO(VIRUS)) == "Essai.Virus"
    service.limite = 1
    with pytest.raises(NonLuError):
        await clamav.chercher(io.BytesIO(b"trop grand"))
    with pytest.raises(AntivirusMuetError):
        await ClamAV("127.0.0.1:1").chercher(io.BytesIO(b"sain"))
    assert len(prises) == 4
    assert await fermees(prises)

    # La personne ferme sa page pendant l'envoi.
    suite = Event()
    contenu = Lent(suite)
    envoi = asyncio.create_task(clamav.chercher(contenu))
    assert await asyncio.to_thread(contenu.demandee.wait, 10)
    envoi.cancel()
    with pytest.raises(asyncio.CancelledError):
        await envoi
    suite.set()
    assert len(prises) == 5
    assert await fermees(prises)


def test_seule_l_erreur_de_la_fermeture_est_ignoree() -> None:
    # Une connexion jamais ouverte refuse tout, comme une connexion coupée.
    with Prise() as prise:
        prise.shutdown(socket.SHUT_RDWR)
        with pytest.raises(OSError):  # noqa: PT011
            prise.send(b"suite")


async def test_un_antivirus_qui_cache_ses_limites_n_est_pas_cru(
    service: FauxClamAV, tmp_path: Path
) -> None:
    # Avec ses réglages d'origine, il dirait « aucun virus » d'un petit classeur où un virus se
    # cache derrière 26 Mo de vide : la taille de ce qui arrive ne dit rien.
    petit = tmp_path / "petit"
    await asyncio.to_thread(petit.write_bytes, b"un classeur de quelques Ko")
    service.discret = True
    with pytest.raises(AntivirusMuetError, match="quatre lignes"):
        await Controle(ClamAV(service.adresse), "exige").controler(petit)


async def test_arrete_en_route_il_est_muet(service: FauxClamAV, sain: Path) -> None:
    controle = Controle(ClamAV(service.adresse), "exige")
    await controle.controler(sain)
    service.limite, service.coupe, service.aveugle = 10_000, True, True
    with pytest.raises(AntivirusMuetError):
        await controle.controler(sain)


def test_le_programme_livre_ne_contient_pas_le_faux_virus() -> None:
    # Seul le fichier compilé est livré : un antivirus l'y verrait, et l'effacerait.
    source = Path(antivirus.__file__).read_text("utf-8")
    livre = marshal.dumps(compile(source, "antivirus.py", "exec"))
    assert FAUX_VIRUS not in livre
    assert FAUX_VIRUS[:28] in livre


async def test_un_antivirus_trop_lent(
    service: FauxClamAV, sain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antivirus, "LIMITE", 0)
    with pytest.raises(AntivirusMuetError, match="0 secondes"):
        await Controle(ClamAV(service.adresse), "exige").controler(sain)


async def test_en_developpement_on_est_seulement_averti(
    sain: Path, caplog: pytest.LogCaptureFixture
) -> None:
    controle = Controle(ClamAV("127.0.0.1:1"), "exige", developpement=True)
    with caplog.at_level(logging.WARNING, "app"):
        await controle.controler(sain)
        await controle.controler(sain)
    assert len(caplog.records) == 1
    assert "sans antivirus" in caplog.text


async def test_la_porte_est_cherchee(tmp_path: Path) -> None:
    # Elle est là, et personne n'y répond : c'est la bonne qui est nommée.
    porte = tmp_path / "clamd.ctl"
    await asyncio.to_thread(porte.touch)
    with pytest.raises(AntivirusMuetError, match=r"clamd\.ctl"):
        await ClamAV(portes=("/rien/ici", str(porte))).chercher(io.BytesIO(b""))


class OccupeError(PermissionError):
    """L'erreur de Windows quand un autre programme tient un fichier.

    Elle a le même numéro qu'un blocage : seul « winerror » les distingue.
    """

    winerror = 32

    def __init__(self, fichier: Path) -> None:
        """Prépare l'erreur.

        Args:
            fichier: Le fichier.
        """
        super().__init__(errno.EACCES, "utilisé par un autre programme", str(fichier))


INOFFENSIF = b"faux virus, pour les tests seulement"
"""Ce que l'application pose sur le disque dans un test, à la place du texte que tout antivirus
connaît."""


class Surveillance:
    """Antivirus qui regarde chaque fichier quand on l'ouvre.

    Attributes:
        dossier: Le dossier qu'il surveille.
        etat: « bloque », « des l'écriture », « coupe », « lent » s'il laisse ouvrir avant de voir,
            « fige » s'il ne rend plus la main, « ferme » si le dossier ne s'ouvre pas à
            l'application, « occupe » si un autre programme tient le fichier, ou « en panne » si le
            disque l'est.
        vus: Combien de faux virus il a bloqués.
        lectures: Combien de fois l'application a voulu en ouvrir un.
        degel: Rend la main à ce qui est figé.
    """

    def __init__(self, dossier: Path) -> None:
        """Prépare la surveillance, réveillée.

        Args:
            dossier: Le dossier à surveiller.
        """
        self.dossier, self.etat, self.vus, self.lectures = dossier, "bloque", 0, 0
        self.degel = Event()

    def lire(self, fichier: Path) -> bytes:
        """Ouvre un fichier sous le regard de l'antivirus.

        Args:
            fichier: Le fichier à ouvrir.

        Returns:
            Son contenu.

        Raises:
            OccupeError: Un autre programme le tient.
            PermissionError: L'antivirus le bloque, ou le dossier est fermé.
            OSError: Le disque est en panne.
        """
        if self.etat == "fige":
            self.degel.wait(10)
        with fichier.open("rb") as ouvert:
            contenu = ouvert.read()
        if self.etat == "ferme":
            raise PermissionError(errno.EACCES, "fermé", str(fichier))
        if contenu == antivirus.FAUX_VIRUS:
            self.lectures += 1
            if self.etat == "occupe":
                raise OccupeError(fichier)
            if self.etat == "en panne":
                raise OSError(errno.EIO, "disque", str(fichier))
            if self.etat == "bloque" or (self.etat == "lent" and self.lectures > 1):
                self.vus += 1
                raise PermissionError(errno.EPERM, "bloqué", str(fichier))
        return contenu

    def ecrire(self, fichier: Path, contenu: bytes) -> int:
        """Écrit un fichier sous le regard de l'antivirus.

        Args:
            fichier: Le fichier.
            contenu: Ce qu'il doit contenir.

        Returns:
            Le nombre d'octets écrits.

        Raises:
            PermissionError: L'antivirus bloque ce contenu dès l'écriture.
        """
        if contenu == antivirus.FAUX_VIRUS and self.etat == "des l'écriture":
            self.vus += 1
            raise PermissionError(errno.EPERM, "bloqué", str(fichier))
        with fichier.open("wb") as ouvert:
            return ouvert.write(contenu)


@pytest.mark.parametrize("choix", ["exige", "systeme"])
@pytest.mark.parametrize("numero", [errno.EINVAL, errno.ENOENT, errno.EPERM])
async def test_l_antivirus_a_vu_le_virus_avant_nous(
    service: FauxClamAV,
    sain: Path,
    numero: int,
    choix: Antivirus,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controle = Controle(ClamAV(service.adresse), choix)

    async def ouvrir(fichier: Path | None) -> None:
        """Échoue comme « open » quand Defender bloque un fichier.

        Args:
            fichier: Le fichier. None : l'erreur vient en le lisant, et ne le nomme pas.

        Raises:
            OSError: Toujours.
        """
        async with controle.blocage(sain):
            raise OSError(numero, "refusé", fichier and str(fichier))

    monkeypatch.setattr(antivirus, "_SOUS_WINDOWS", False)
    if choix == "exige":
        # Sous Linux, ClamAV ne bloque rien lui-même : c'est une vraie panne.
        with pytest.raises(OSError, match="refusé"):
            await ouvrir(sain)
        monkeypatch.setattr(antivirus, "_SOUS_WINDOWS", True)
    for fichier in (sain, None):
        with pytest.raises(VirusError, match="ClamAV"):
            await ouvrir(fichier)
    # Un autre fichier absent ne dit rien de celui-ci.
    with pytest.raises(OSError, match="refusé"):
        await ouvrir(sain.with_name("autre"))


async def test_un_fichier_occupe_n_a_pas_de_virus(
    service: FauxClamAV, sain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antivirus, "_SOUS_WINDOWS", True)
    with pytest.raises(PermissionError, match="autre programme"):
        async with Controle(ClamAV(service.adresse), "exige").blocage(sain):
            raise OccupeError(sain)
    # Il se libère le plus souvent en un instant.
    essais = 0
    autre = sain.with_name("autre")
    autre.write_bytes(b"ailleurs")
    ouvrir_vraiment: Any = Path.open

    def ouvrir_au_troisieme(fichier: Path, *reste: Any, **options: Any) -> Any:  # noqa: ANN401
        """Remplace « Path.open », pour ce fichier seulement.

        Args:
            fichier: Le fichier.
            *reste: La suite des arguments.
            **options: Les arguments nommés.

        Returns:
            Un contenu, à la troisième fois.

        Raises:
            OccupeError: Les deux premières fois.
        """
        nonlocal essais
        if fichier != sain:
            return ouvrir_vraiment(fichier, *reste, **options)
        assert reste == ("rb",)
        essais += 1
        if essais < 3:
            raise OccupeError(fichier)
        return io.BytesIO()

    monkeypatch.setattr(Path, "open", ouvrir_au_troisieme)
    # Le carnet d'un autre test relit le sien toutes les deux secondes, dans son propre fil.
    with autre.open("rb") as contenu:
        assert contenu.read() == b"ailleurs"
    async with Controle(ClamAV(service.adresse), "exige").blocage(sain):
        assert essais == 3


@pytest.fixture
def surveille(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Surveillance]:
    """Simule un antivirus qui surveille le disque.

    Args:
        tmp_path: Dossier temporaire du test.
        monkeypatch: Remplace la lecture des fichiers.

    Yields:
        La surveillance, réveillée.
    """
    surveillance = Surveillance(tmp_path / "attente")

    def lire_surveille(fichier: Path) -> bytes:
        """Remplace « Path.read_bytes ».

        Args:
            fichier: Le fichier à ouvrir.

        Returns:
            Son contenu.
        """
        return surveillance.lire(fichier)

    def ecrire_surveille(fichier: Path, contenu: bytes) -> int:
        """Remplace « Path.write_bytes ».

        Args:
            fichier: Le fichier à écrire.
            contenu: Ce qu'il doit contenir.

        Returns:
            Le nombre d'octets écrits.
        """
        return surveillance.ecrire(fichier, contenu)

    # Le vrai antivirus du poste, comme celui de Windows, bloquerait le vrai texte avant celui-ci.
    monkeypatch.setattr(antivirus, "FAUX_VIRUS", INOFFENSIF)
    monkeypatch.setattr(Path, "read_bytes", lire_surveille)
    monkeypatch.setattr(Path, "write_bytes", ecrire_surveille)
    monkeypatch.setattr(antivirus, "REGARDS", (0.01, 0.01))
    yield surveillance
    surveillance.degel.set()
    # Un essai figé finit alors, et efface son faux virus.
    fin = time.monotonic() + 5
    while list(surveillance.dossier.glob("*")) and time.monotonic() < fin:
        time.sleep(0.01)
    assert not list(surveillance.dossier.glob("*"))


async def test_l_antivirus_du_serveur(surveille: Surveillance, sain: Path) -> None:
    controle = Controle(trouver(None, surveille=surveille.dossier), "systeme")
    assert isinstance(controle.moteur, Systeme)
    await controle.controler(sain)
    assert surveille.vus == 1
    # Dix fichiers ensemble ne font pas dix alertes chez l'administrateur.
    await asyncio.gather(*(controle.controler(sain) for _ in range(10)))
    assert surveille.vus == 1
    dit = await controle.decrire()
    assert (dit["nom"], "panne" in dit) == (Systeme.nom, False)
    # Bloquer dès l'écriture protège aussi.
    surveille.etat = "des l'écriture"
    assert "panne" not in await controle.decrire()


@pytest.mark.parametrize(
    ("etat", "phrase"),
    [
        ("coupe", "rien ne bloque un faux virus"),
        ("lent", "laisse le temps de l'ouvrir"),
        ("ferme", "ne s'écrit pas"),
        ("en panne", "ne s'écrit pas"),
        ("occupe", "ne s'écrit pas"),
    ],
)
async def test_l_antivirus_du_serveur_ne_protege_pas(
    surveille: Surveillance, sain: Path, etat: str, phrase: str
) -> None:
    surveille.etat = etat
    with pytest.raises(AntivirusMuetError, match=phrase):
        await Controle(Systeme(surveille.dossier), "systeme").controler(sain)


async def test_une_panne_n_est_apprise_qu_une_fois(surveille: Surveillance, sain: Path) -> None:
    surveille.etat = "coupe"
    controle = Controle(Systeme(surveille.dossier), "systeme")
    envois = (controle.controler(sain) for _ in range(5))
    refus = await asyncio.gather(*envois, return_exceptions=True)
    assert [type(un) for un in refus] == [AntivirusMuetError] * 5
    # Un essai, et deux regards : un antivirus qui prévient sans bloquer alerterait à chacun.
    assert surveille.lectures == 3


async def test_un_antivirus_fige_ne_bloque_pas_les_envois(
    surveille: Surveillance, sain: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controle = Controle(Systeme(surveille.dossier), "systeme")
    await controle.controler(sain)

    def ouvrir_fige(fichier: Path) -> None:
        """Attend comme l'ouverture d'un fichier que regarde un antivirus figé.

        Args:
            fichier: Le fichier.
        """
        assert fichier == sain
        surveille.degel.wait(10)

    monkeypatch.setattr(antivirus, "_ouvrir_une_fois", ouvrir_fige)
    monkeypatch.setattr(antivirus, "LIMITE", 0.05)
    monkeypatch.setattr(antivirus, "ESSAI", 0.05)
    surveille.etat = "fige"
    for phrase in ("s'est figé", "n'a pas répondu en"):
        with pytest.raises(AntivirusMuetError, match=phrase):
            async with controle.blocage(sain):
                pytest.fail("le fichier s'est ouvert")
    surveille.degel.set()


def test_les_durees_que_promet_le_manuel() -> None:
    # Une alerte par jour chez l'administrateur, une par heure au plus quand des fichiers arrivent.
    controle = Controle(ClamAV(), "systeme")
    assert (controle.rythme, controle.relance) == (86_400, 600)
    assert (antivirus.CONFIANCE_SYSTEME, antivirus.RETENU_SYSTEME) == (3_600, 60)
    controle = Controle(ClamAV(), "exige")
    assert (controle.rythme, controle.relance) == (600, 60)


async def test_decrire(
    service: FauxClamAV, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clamav = ClamAV(service.adresse)
    controle = Controle(clamav, "exige")
    # Sur une autre machine, les signatures d'ici ne disent rien : elles ne sont pas datées.
    assert not clamav.ici
    assert ClamAV().ici
    assert ClamAV("/run/clamd.ctl").ici
    clamav.ici = True
    dit = await controle.decrire(tmp_path)
    assert datetime.now(UTC) - datetime.fromisoformat(dit.pop("le")) < timedelta(minutes=1)
    assert dit == {"choix": "exige", "nom": "ClamAV"}
    for nom, le in (("daily.cvd", 1_700_000_000), ("daily.cld", 1_800_000_000)):
        await asyncio.to_thread((tmp_path / nom).touch)
        os.utime(tmp_path / nom, (le, le))
    assert (await controle.decrire(tmp_path))["signatures"] == "2027-01-15T08:00:00+00:00"
    clamav.ici = False
    service.discret = True
    dit = await controle.decrire(tmp_path)
    assert "signatures" not in dit
    assert "quatre lignes" in dit["panne"]
    assert dit["limites"] == "muettes"
    service.discret = False
    monkeypatch.setattr(controle, "_panne_jusqu_a", 0.0)
    assert "panne" not in await controle.decrire(tmp_path)
    # Il est essayé pour de bon à chaque fois, même s'il vient de réussir.
    service.aveugle = True
    assert "signatures" in (await controle.decrire(tmp_path))["panne"]
    assert sorted(await Controle(ClamAV(), "aucun").decrire()) == ["choix", "le"]


async def attendre(vrai: Callable[[], bool]) -> None:
    """Attend, cinq secondes au plus, que la veille ait fait son travail.

    Args:
        vrai: Dit si c'est fait.
    """

    def regarder() -> bool:
        """Regarde jusqu'à ce que ce soit fait.

        Returns:
            Faux si le temps est passé.
        """
        fin = time.monotonic() + 5
        while not (fait := vrai()) and time.monotonic() < fin:
            time.sleep(0.01)
        return fait

    assert await asyncio.to_thread(regarder)


def lire(etat: Path) -> dict[str, str]:
    """Lit ce que la veille a écrit.

    Args:
        etat: Le fichier.

    Returns:
        Son contenu, vide s'il n'existe pas encore.
    """
    if not etat.exists():
        return {}
    # Sous Windows, un fichier que la veille est en train de remplacer ne s'ouvre pas.
    return json.loads(insister(lambda: etat.read_text("utf-8")))


async def test_la_veille_dit_la_panne_puis_le_retour(
    service: FauxClamAV,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    monkeypatch.setattr(antivirus, "RELANCE", 0.01)
    monkeypatch.setattr(antivirus, "RETENU", 0)
    service.aveugle = True
    veille = Veille(Controle(ClamAV(service.adresse), "exige"), tmp_path)
    await veille.demarrer()
    await attendre(lambda: "signatures" in lire(tmp_path / ETAT).get("panne", ""))
    service.aveugle = False
    await attendre(lambda: "panne" not in lire(tmp_path / ETAT))
    await veille.arreter()
    # La panne dure plusieurs essais, et n'est dite qu'une fois.
    assert caplog.text.count("Aucun fichier n'est accepté") == 1
    assert "répond de nouveau" in caplog.text


async def test_la_veille_rappelle_le_choix_de_s_en_passer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    veille = Veille(Controle(ClamAV(), "aucun"), tmp_path)
    await veille.demarrer()
    await attendre(lambda: sorted(lire(tmp_path / ETAT)) == ["choix", "le"])
    await veille.arreter()
    assert "aucun antivirus" in caplog.text


async def test_la_veille_continue_sur_un_disque_plein(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    monkeypatch.setattr(antivirus, "CONFIANCE", 0.01)
    absent = tmp_path / "absent"
    veille = Veille(Controle(ClamAV(), "aucun"), absent)
    await veille.demarrer()
    await attendre(lambda: "ne s'écrit pas" in caplog.text)
    await asyncio.to_thread(absent.mkdir)
    await attendre(lambda: lire(absent / ETAT).get("choix") == "aucun")
    await veille.arreter()


async def test_la_veille_ecrit_avant_le_premier_essai(
    service: FauxClamAV, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    veille = Veille(Controle(ClamAV(service.adresse), "exige"), tmp_path)
    await veille.demarrer()
    assert (await asyncio.to_thread(lire, tmp_path / ETAT))["essai"] == "en cours"
    await veille.arreter()


async def test_un_refus_reveille_la_veille(
    service: FauxClamAV, sain: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    controle = Controle(ClamAV(service.adresse), "exige")
    veille = Veille(controle, tmp_path)
    await veille.demarrer()
    await attendre(lambda: "nom" in lire(tmp_path / ETAT))
    service.limite, service.coupe, service.aveugle = 10_000, True, True
    with pytest.raises(AntivirusMuetError):
        await controle.controler(sain)
    # Sans attendre les dix minutes d'un essai réussi.
    await attendre(lambda: "panne" in lire(tmp_path / ETAT))
    # Ni la minute d'un essai raté, si un envoi passe de nouveau.
    service.limite, service.aveugle = 1_000_000, False
    monkeypatch.setattr(controle, "_panne_jusqu_a", 0.0)
    await controle.controler(sain)
    await attendre(lambda: "panne" not in lire(tmp_path / ETAT))
    await veille.arreter()


class Casse(ClamAV):
    """ClamAV dont le contrôle a un défaut que rien ne prévoit."""

    async def signale_ses_limites(self) -> bool:
        """Échoue.

        Raises:
            RuntimeError: Toujours.
        """
        raise RuntimeError("imprévu")


async def test_la_veille_survit_a_une_erreur_imprevue(
    service: FauxClamAV,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    veille = Veille(Controle(Casse(service.adresse), "exige"), tmp_path)
    await veille.demarrer()
    await attendre(lambda: "imprévu" in lire(tmp_path / ETAT).get("panne", ""))
    await veille.arreter()
    assert "ne s'essaie pas" in caplog.text


async def test_pas_de_veille_sans_fichier_a_recevoir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    etat = tmp_path / ETAT
    await asyncio.to_thread(etat.touch)
    controle = Controle(ClamAV("127.0.0.1:1"), "exige")
    monkeypatch.setattr(antivirus, "DECLARES", {"factures.scan"})
    for veille in (
        Veille(controle, None),
        Veille(Controle(controle.moteur, "exige", developpement=True), tmp_path),
    ):
        await veille.demarrer()
        await veille.arreter()
    assert await asyncio.to_thread(etat.read_text) == ""
    # Un état laissé par une version qui en recevait ne trompe personne.
    monkeypatch.setattr(antivirus, "DECLARES", set[str]())
    await Veille(controle, tmp_path).demarrer()
    assert not await asyncio.to_thread(etat.exists)


async def test_antivirus_de_ce_systeme() -> None:
    assert isinstance(trouver("127.0.0.1:3310"), ClamAV)
    if sys.platform == "win32":
        assert isinstance(trouver(None), Windows)
    else:
        assert isinstance(trouver(None), ClamAV)
        with pytest.raises(AntivirusMuetError):
            await Windows().chercher(io.BytesIO(b""))
