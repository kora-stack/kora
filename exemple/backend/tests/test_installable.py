"""Application installée : son nom, ses icônes, et la page « Pas de connexion »."""

import asyncio
import contextlib
import io
import json
import random
import re
import struct
import threading
import zlib
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import Request
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from app import horloge, projet
from app.base.connexion import Base
from app.contrats.installable import FormeDIcone
from app.droits.modeles import LECTEUR, MEMBRE
from app.erreurs import ProblemeError
from app.fichiers import envoi
from app.fichiers.antivirus import AntivirusMuetError, Controle, VirusError
from app.fichiers.rangement import Attente
from app.installable import choix, gestion, icone, routes, veilleur
from app.installable.choix import Choix
from app.installable.droits import REGLER
from app.installable.identite import empreinte
from app.installable.modeles import Identite
from app.securite import LIMITE, Limite
from tests.donnees import creer_role, executer, relais_a_part
from tests.scene import Scene, connecter

VERT, ROUGE = (11, 110, 79), (200, 30, 30)
MANIFESTE = "/api/installable/manifeste"
FORMES = {"petite": 192, "grande": 512, "pleine": 512, "apple": 180}


def image(
    couleur: tuple[int, ...] = VERT, taille: tuple[int, int] = (300, 300), genre: str = "PNG"
) -> bytes:
    """Fabrique une image d'une seule couleur.

    Args:
        couleur: Sa couleur : rouge, vert, bleu, et l'opacité si elle en a une.
        taille: Sa largeur et sa hauteur.
        genre: Son format, au nom que Pillow lui donne.

    Returns:
        Le fichier.
    """
    sortie = io.BytesIO()
    Image.new("RGBA" if len(couleur) == 4 else "RGB", taille, couleur).save(sortie, genre)
    return sortie.getvalue()


def ouvrir(contenu: bytes) -> Image.Image:
    """Ouvre une image, décodée jusqu'au bout.

    Args:
        contenu: Le fichier.

    Returns:
        L'image, en couleurs et avec son opacité.
    """
    with Image.open(io.BytesIO(contenu)) as lue:
        assert lue.format == "PNG"
        return lue.convert("RGBA")


def donner(scene: Scene, client: UUID, contenu: bytes) -> None:
    """Donne son icône à un client.

    Args:
        scene: La scène.
        client: Le client.
        contenu: L'image, telle qu'il l'enverrait.
    """
    faite = icone.refaire(contenu)

    async def ajouter(base: Base) -> None:
        """Écrit la ligne.

        Args:
            base: La base ouverte.
        """
        async with base.session(client) as session:
            session.add(
                Identite(icone=faite, empreinte=empreinte(faite), change_le=horloge.maintenant())
            )

    scene.faire(ajouter)


@pytest.fixture
def eteinte(monkeypatch: pytest.MonkeyPatch) -> None:
    """Éteint la fonction, comme INSTALLABLE = False.

    Args:
        monkeypatch: Remplace le réglage le temps du test.
    """
    monkeypatch.setattr(routes, "CHOIX", Choix(installable=False))


# --- Le nom et l'icône ---------------------------------------------------------------------------


def test_chaque_client_a_son_nom_et_son_icone(scene: Scene, front: Path) -> None:
    (front / "apple-icon.png").write_bytes(image((0, 0, 0)))
    executer(scene.adresses, "update kora.tenants set nom = 'Chez ' || identifiant")
    donner(scene, scene.acme, image(VERT))
    donner(scene, scene.globex, image(ROUGE))

    for client, couleur in (("acme", VERT), ("globex", ROUGE)):
        with scene.ouvrir(client) as visite:
            recu = visite.get(MANIFESTE)
            assert recu.headers["content-type"] == "application/manifest+json"
            # Un relais ne doit rien garder : le client suivant recevrait le nom du précédent.
            assert recu.headers["cache-control"] == "no-store"
            manifeste = recu.json()
            assert manifeste["name"] == manifeste["short_name"] == f"Chez {client}"
            assert (manifeste["display"], manifeste["start_url"]) == ("standalone", "/")
            assert {i["purpose"] for i in manifeste["icons"]} == {"any", "maskable"}
            adresses = [i["src"] for i in manifeste["icons"]]
            for adresse in [*adresses, "/api/installable/icones/apple", "/apple-icon.png?x1"]:
                reponse = visite.get(adresse)
                assert reponse.status_code == 200, adresse
                assert reponse.headers["cache-control"] == "no-store", adresse
                points = ouvrir(reponse.content)
                milieu = points.getpixel((points.width // 2, points.height // 2))
                assert milieu == (*couleur, 255), (client, adresse)


def test_sans_icone_du_client_celle_du_projet(scene: Scene, front: Path) -> None:
    (front / "apple-icon.png").write_bytes(image(ROUGE, (180, 180)))
    donner(scene, scene.globex, image(VERT))

    with scene.ouvrir("acme") as visite:
        for forme, cote in FORMES.items():
            points = ouvrir(visite.get(f"/api/installable/icones/{forme}").content)
            assert points.size == (cote, cote)
            assert points.getpixel((cote // 2, cote // 2)) == (*ROUGE, 255)


def test_l_adresse_de_l_icone_change_avec_elle(scene: Scene, front: Path) -> None:
    (front / "apple-icon.png").write_bytes(image(ROUGE))

    def adresses() -> list[str]:
        with scene.ouvrir() as visite:
            return [i["src"] for i in visite.get(MANIFESTE).json()["icons"]]

    avant = adresses()
    assert adresses() == avant
    donner(scene, scene.acme, image(VERT))
    assert set(adresses()).isdisjoint(avant)


def test_un_projet_sans_icone_montre_son_initiale(scene: Scene) -> None:
    with scene.ouvrir() as visite:
        points = ouvrir(visite.get("/api/installable/icones/grande").content)
    assert points.size == (512, 512)
    # Le fond et la lettre.
    assert len(points.getcolors(100_000) or []) > 1


@pytest.mark.parametrize("chemin", [MANIFESTE, "/api/installable/icones/petite"])
def test_un_client_inconnu_ou_suspendu_ne_recoit_rien(scene: Scene, chemin: str) -> None:
    executer(scene.adresses, "update kora.tenants set actif = false where identifiant = 'globex'")
    for client in ("personne", "globex"):
        with scene.ouvrir(client) as visite:
            assert visite.get(chemin).status_code == 404


def test_une_page_sans_client_garde_l_icone_du_projet(scene: Scene, front: Path) -> None:
    # La page s'affiche à toute adresse, et annonce cette icône : ce n'est celle d'aucun client.
    (front / "apple-icon.png").write_bytes(image(ROUGE))
    donner(scene, scene.globex, image(VERT))
    executer(scene.adresses, "update kora.tenants set actif = false where identifiant = 'globex'")
    for client in ("personne", "globex"):
        with scene.ouvrir(client) as visite:
            reponse = visite.get("/apple-icon.png")
            assert (reponse.status_code, reponse.content) == (200, image(ROUGE)), client
            # Revérifiée à chaque visite : le client qui revient à cette adresse retrouve la sienne.
            assert reponse.headers["cache-control"] == "no-cache", client
            # Un projet qui n'a pas ce fichier répond comme pour toute page absente.
            assert visite.get("/apple-icon.jpg").status_code == 404


def test_base_arretee_personne_ne_recoit_l_identite_du_projet(scene: Scene) -> None:
    with (
        relais_a_part(scene.adresses.application) as base,
        scene.ouvrir(base=base.adresse) as visite,
    ):
        assert visite.get(MANIFESTE).status_code == 200
        base.couper()
        for chemin in (MANIFESTE, "/api/installable/icones/grande", "/apple-icon.png"):
            reponse = visite.get(chemin)
            assert reponse.status_code == 503, chemin
            assert projet.NOM not in reponse.text
        # Le veilleur, lui, n'en a pas besoin.
        assert visite.get(veilleur.ADRESSE).status_code == 200


def test_le_client_dans_un_en_tete(scene: Scene, front: Path) -> None:
    (front / "apple-icon.png").write_bytes(image(ROUGE))
    donner(scene, scene.acme, image(VERT))
    with scene.ouvrir(resolution="en-tete") as visite:
        # Un navigateur n'ajoute pas l'en-tête : c'est l'identité du projet, et celle de personne.
        assert visite.get(MANIFESTE).json()["name"] == projet.NOM
        points = ouvrir(visite.get("/api/installable/icones/petite").content)
        assert points.getpixel((96, 96)) == (*ROUGE, 255)
        # Un relais qui l'ajoute donne celle du client.
        avec = visite.get("/api/installable/icones/petite", headers={"x-kora-client": "acme"})
        assert ouvrir(avec.content).getpixel((96, 96)) == (*VERT, 255)
        for nom in ("personne", "acme_ci"):
            refus = visite.get(MANIFESTE, headers={"x-kora-client": nom})
            assert refus.status_code == 404


def test_un_seul_client_porte_le_nom_du_projet(scene: Scene) -> None:
    with scene.ouvrir(resolution="aucune", client_par_defaut="acme") as visite:
        assert visite.get(MANIFESTE).json()["name"] == projet.NOM


# --- Une image envoyée ---------------------------------------------------------------------------


@pytest.mark.parametrize("genre", ["PNG", "JPEG", "WEBP"])
def test_une_image_est_ecrite_a_neuf(genre: str) -> None:
    faite = ouvrir(icone.refaire(image(genre=genre, taille=(800, 800))))

    assert faite.size == (512, 512)
    assert faite.getpixel((256, 256))[3] == 255  # type: ignore[index]


def test_rien_du_fichier_recu_ne_passe_sauf_ses_points() -> None:
    dit = PngImagePlugin.PngInfo()
    dit.add_text("Comment", "<script>alert(1)</script>")
    sortie = io.BytesIO()
    Image.new("RGB", (300, 300), VERT).save(sortie, "PNG", pnginfo=dit)
    recue = sortie.getvalue() + b"<script>vol()</script>"

    faite = icone.refaire(recue)

    assert b"script" in recue
    assert b"script" not in faite
    assert b"tEXt" not in faite


def test_une_photo_est_redressee() -> None:
    couchee = Image.new("RGB", (600, 600), VERT)
    couchee.paste(ROUGE, (0, 0, 600, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    sortie = io.BytesIO()
    couchee.save(sortie, "JPEG", exif=exif, quality=95)

    faite = ouvrir(icone.refaire(sortie.getvalue()))

    # Le haut de la photo passe à droite.
    assert faite.getpixel((500, 256))[0] > 150  # type: ignore[index]
    assert faite.getpixel((10, 256))[0] < 100  # type: ignore[index]


def test_un_gris_tres_fin_garde_ses_nuances() -> None:
    sortie = io.BytesIO()
    Image.new("I;16", (300, 300), 40_000).save(sortie, "PNG")
    assert ouvrir(icone.refaire(sortie.getvalue())).getpixel((256, 256)) == (156, 156, 156, 255)


@pytest.mark.parametrize("genre", ["PNG", "JPEG", "WEBP"])
def test_un_fichier_abime_est_toujours_un_refus(genre: str) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "Appareil"
    exif.get_ifd(0x8769)[0x9003] = "2026:12:29 10:00:00"
    sortie = io.BytesIO()
    Image.new("RGB", (200, 200), VERT).save(sortie, genre, exif=exif)
    sain = sortie.getvalue()
    hasard = random.Random(2026)  # noqa: S311 -- pour abîmer un fichier, pas pour un secret
    for _ in range(300):
        abime = bytearray(sain)
        for _ in range(3):
            abime[hasard.randrange(12, min(len(abime), 400))] = hasard.randrange(256)
        with contextlib.suppress(icone.IconeRefuseeError):
            icone.refaire(bytes(abime))


@pytest.mark.parametrize("genre", ["JPEG", "MPO"])
def test_des_passes_sans_fin_sont_refusees_sans_etre_lues(genre: str) -> None:
    # « MPO » est la photo double de certains téléphones : un JPEG, dont l'en-tête en annonce deux.
    double = {"save_all": True, "append_images": [Image.new("RGB", (300, 300), ROUGE)]}
    sortie = io.BytesIO()
    Image.new("RGB", (300, 300), VERT).save(
        sortie, genre, progressive=True, **(double if genre == "MPO" else {})
    )
    sain = sortie.getvalue()
    with Image.open(io.BytesIO(sain)) as lue:
        assert lue.format == genre
    vert = ouvrir(icone.refaire(sain)).getpixel((256, 256))
    assert vert[1] > vert[0]  # type: ignore[index]

    # La dernière passe, répétée : chacune ne pèse que quelques octets, et relit toute l'image.
    premiere = sain[: sain.index(b"\xff\xd9")]
    passe = premiere[premiere.rindex(b"\xff\xda") :]
    piege = premiere + passe * 200 + b"\xff\xd9"
    assert len(piege) < 50_000
    with pytest.raises(icone.IconeRefuseeError, match="trop compliquée à lire"):
        icone.refaire(piege)


@pytest.mark.anyio
async def test_une_icone_se_dessine_hors_des_fils_communs(monkeypatch: pytest.MonkeyPatch) -> None:
    def dire(_: bytes) -> bytes:
        """Dit quel fil travaille.

        Args:
            _: L'image, inutile ici.

        Returns:
            Son nom.
        """
        return threading.current_thread().name.encode()

    monkeypatch.setattr(icone, "refaire", dire)
    fils = await asyncio.gather(*(icone.refaire_a_part(b"") for _ in range(20)))
    assert fils == [b"icone_0"] * 20


@pytest.mark.anyio
@pytest.mark.parametrize("part", [True, False], ids=["elle part", "elle se tait"])
async def test_un_envoi_arrete_ne_retient_rien(
    monkeypatch: pytest.MonkeyPatch, *, part: bool
) -> None:
    monkeypatch.setattr(gestion, "SILENCE", 0.01)
    morceaux = [{"type": "http.request", "body": b"debut", "more_body": True}]

    async def recevoir() -> dict[str, Any]:
        """Donne le début de l'image, puis plus rien.

        Returns:
            Un message, au sens de la norme ASGI.
        """
        if morceaux:
            return morceaux.pop()
        if not part:
            await asyncio.sleep(60)
        return {"type": "http.disconnect"}

    requete = Request({"type": "http", LIMITE: Limite(0)}, recevoir)
    with pytest.raises(ProblemeError) as refus:
        await gestion._recevoir(requete)  # pyright: ignore[reportPrivateUsage]
    assert refus.value.status_code == 408


def test_une_personne_n_envoie_pas_trop_d_icones_a_la_fois(
    patronne: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert patronne.post(ICONE, content=image(VERT)).status_code == 200
    monkeypatch.setattr(envoi, "ENSEMBLE", 0)
    assert patronne.post(ICONE, content=image(ROUGE)).status_code == 429


def test_une_image_large_est_posee_au_milieu() -> None:
    faite = ouvrir(icone.refaire(image(VERT, (600, 200))))

    assert faite.getpixel((256, 256)) == (*VERT, 255)
    assert faite.getpixel((256, 10)) == (0, 0, 0, 0)


def bombe() -> bytes:
    """Fabrique un PNG de quelques octets qui annonce 3,6 milliards de points.

    Returns:
        Le fichier.
    """
    entete = b"IHDR" + struct.pack(">IIBBBBB", 60_000, 60_000, 8, 2, 0, 0, 0)
    bloc = struct.pack(">I", 13) + entete + struct.pack(">I", zlib.crc32(entete))
    return b"\x89PNG\r\n\x1a\n" + bloc + struct.pack(">I", 8) + b"IDAT" + bytes(12)


@pytest.mark.parametrize(
    ("recue", "dit"),
    [
        (b"", "ni un PNG"),
        (b"<svg xmlns='http://www.w3.org/2000/svg' onload='vol()'/>", "ni un PNG"),
        (b"<!doctype html><script>vol()</script>", "ni un PNG"),
        (image(genre="GIF"), "ni un PNG"),
        (image(genre="TIFF"), "ni un PNG"),
        (image(taille=(100, 400)), "trop petite (100 × 400 points)"),
        (image(taille=(4097, 200)), "trop grande (4097 × 200 points)"),
        (bombe(), "trop grande"),
        (image()[:-40], "abîmée"),
        (image(genre="JPEG")[:400], "abîmée"),
        (image() + bytes(icone.TAILLE_MAX), "trop lourde"),
    ],
    ids=[
        "vide",
        "svg",
        "page",
        "gif",
        "tiff",
        "petite",
        "grande",
        "bombe",
        "coupee",
        "jpeg",
        "lourde",
    ],
)
def test_une_image_refusee_dit_pourquoi(recue: bytes, dit: str) -> None:
    with pytest.raises(icone.IconeRefuseeError, match=re.escape(dit)):
        icone.refaire(recue)


def test_l_icone_gardee_est_deja_la_grande() -> None:
    icone.decliner.cache_clear()
    gardee = icone.refaire(image(VERT))
    assert icone.decliner(gardee, FormeDIcone.grande) is gardee


def test_les_formes_d_une_icone_transparente() -> None:
    recue = icone.refaire(image((*VERT, 0)))

    # Un iPhone mettrait du noir derrière.
    assert ouvrir(icone.decliner(recue, FormeDIcone.apple)).getpixel((90, 90)) == (
        255,
        255,
        255,
        255,
    )
    assert ouvrir(icone.decliner(recue, FormeDIcone.pleine)).getpixel((0, 0)) == (
        255,
        255,
        255,
        255,
    )
    assert ouvrir(icone.decliner(recue, FormeDIcone.petite)).getpixel((0, 0))[3] == 0  # type: ignore[index]
    # Un logo posé sur du vert garde du vert jusqu'au bord.
    plein = icone.decliner(icone.refaire(image(VERT)), FormeDIcone.pleine)
    assert ouvrir(plein).getpixel((0, 0)) == (*VERT, 255)


# --- La page « Application » ---------------------------------------------------------------------

ICONE = "/api/installable/icone"


@pytest.fixture
def patronne(scene: Scene, front: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Connecte l'administratrice d'acme. Aucun module n'y reçoit de fichiers.

    Args:
        scene: La scène.
        front: Dossier des pages, avec l'icône du projet.
        monkeypatch: Retire les champs de fichiers du projet, ou d'un autre test.

    Yields:
        Son navigateur.
    """
    monkeypatch.setattr(envoi, "DECLARES", set[str]())
    (front / "apple-icon.png").write_bytes(image(ROUGE))
    scene.inscrire(role=scene.faire(lambda base: creer_role(base, scene.acme, "Patronne", REGLER)))
    with scene.ouvrir() as visite:
        connecter(visite)
        yield visite


def couleur_de(visite: TestClient, adresse: str) -> object:
    """Donne la couleur au milieu d'une icône servie.

    Args:
        visite: Le navigateur.
        adresse: Adresse de l'icône.

    Returns:
        La couleur, avec son opacité.
    """
    points = ouvrir(visite.get(adresse).content)
    return points.getpixel((points.width // 2, points.height // 2))


def test_un_client_met_son_icone_puis_reprend_celle_du_projet(
    scene: Scene, patronne: TestClient
) -> None:
    depart = patronne.get(ICONE).json()
    assert depart["change_le"] is None
    assert couleur_de(patronne, depart["image"]) == (*ROUGE, 255)

    mise = patronne.post(ICONE, content=image(VERT))
    assert mise.status_code == 200, mise.text
    assert mise.json()["change_le"] is not None
    assert mise.json()["image"] != depart["image"]
    assert mise.json() == patronne.get(ICONE).json()
    assert couleur_de(patronne, mise.json()["image"]) == (*VERT, 255)
    # Personne d'autre ne la reçoit.
    with scene.ouvrir("globex") as voisin:
        assert couleur_de(voisin, "/api/installable/icones/grande") == (*ROUGE, 255)

    # Une seconde remplace la première.
    seconde = patronne.post(ICONE, content=image((0, 0, 255), genre="WEBP"))
    assert couleur_de(patronne, seconde.json()["image"]) == (0, 0, 255, 255)

    assert patronne.delete(ICONE).json() == depart
    assert patronne.delete(ICONE).json() == depart

    async def lire_les_faits(base: Base) -> list[str]:
        """Lit ce que le journal d'acme garde de ces gestes.

        Args:
            base: La base ouverte.

        Returns:
            Les faits, dans l'ordre.
        """
        async with base.session(scene.acme) as session:
            lus = await session.scalars(
                sa.text("select fait from audit where fait like 'Icône%' order by le")
            )
            return list(lus)

    # Retirer deux fois ne s'écrit qu'une.
    assert scene.faire(lire_les_faits) == [
        "Icône de l'application changée",
        "Icône de l'application changée",
        "Icône de l'application retirée",
    ]


@pytest.mark.parametrize(
    ("recue", "code", "dit"),
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg' onload='vol()'/>", 415, "SVG"),
        (image(taille=(100, 100)), 415, "trop petite"),
        (bytes(icone.TAILLE_MAX + 1), 413, "2 Mo au plus"),
        (bytes(8 * 1024 * 1024), 413, ""),
        (b"", 415, "ni un PNG"),
    ],
    ids=["svg", "petite", "lourde", "enorme", "vide"],
)
def test_une_mauvaise_image_ne_change_rien(
    patronne: TestClient, recue: bytes, code: int, dit: str
) -> None:
    avant = patronne.post(ICONE, content=image(VERT)).json()

    refus = patronne.post(ICONE, content=recue)

    assert refus.status_code == code, refus.text
    assert dit in refus.json()["detail"]
    assert patronne.get(ICONE).json() == avant


@pytest.mark.parametrize("role", [MEMBRE, LECTEUR])
def test_sans_le_droit_l_icone_ne_change_pas(scene: Scene, role: str) -> None:
    scene.inscrire(role=role)
    with scene.ouvrir() as visite:
        assert visite.get(ICONE).status_code == 401
        connecter(visite)
        refus = [
            visite.get(ICONE),
            visite.post(ICONE, content=image(VERT)),
            visite.delete(ICONE),
        ]
        assert [reponse.status_code for reponse in refus] == [403, 403, 403]


def test_l_icone_passe_par_l_antivirus_si_l_application_recoit_des_fichiers(
    scene: Scene, patronne: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lus: list[bytes] = []
    muet = False

    async def controler(fichier: Path) -> None:
        """Joue l'antivirus du serveur.

        Args:
            fichier: Le fichier reçu.

        Raises:
            AntivirusMuetError: Il est arrêté.
            VirusError: Il trouve un virus dans tout ce qu'il lit.
        """
        lus.append(await asyncio.to_thread(fichier.read_bytes))
        if muet:
            raise AntivirusMuetError("arrêté")
        raise VirusError("Essai")

    etat = scene.api.state
    monkeypatch.setattr(cast("Controle", etat.antivirus), "controler", controler)
    etat.attente = Attente(tmp_path / "attente")
    # Aucun module ne reçoit de fichiers : ce serveur n'a peut-être pas d'antivirus.
    assert patronne.post(ICONE, content=image(VERT)).status_code == 200
    assert lus == []

    monkeypatch.setattr(envoi, "DECLARES", {"factures.scan"})
    assert patronne.post(ICONE, content=image(ROUGE)).status_code == 415
    muet = True
    assert patronne.post(ICONE, content=image(ROUGE)).status_code == 503
    assert lus == [image(ROUGE)] * 2
    # Rien ne reste de ce qui est refusé, et l'icône d'avant sert toujours.
    assert list((tmp_path / "attente").iterdir()) == []
    assert couleur_de(patronne, "/api/installable/icones/grande") == (*VERT, 255)
    etat.attente = None
    assert patronne.post(ICONE, content=image(ROUGE)).status_code == 503


# --- Le veilleur ---------------------------------------------------------------------------------


def test_le_veilleur_ne_garde_rien() -> None:
    code = veilleur.programme(installable=True)

    # Le seul mot « cache » permis est dans « cache-control » et « no-store ».
    sans = code.replace("cache-control", "").replace('cache: \\"no-store\\"', "")
    for interdit in ("cache", "indexedDB", "localStorage", "sessionStorage", "importScripts"):
        assert interdit not in sans, interdit
    assert "__" not in code


def test_le_veilleur_sert_a_toute_l_application(client: TestClient) -> None:
    reponse = client.get(veilleur.ADRESSE)

    assert reponse.headers["content-type"].startswith("text/javascript")
    assert reponse.headers["service-worker-allowed"] == "/"
    # Un navigateur doit toujours redemander ce programme, sinon rien ne le corrigerait.
    assert reponse.headers["cache-control"] == "no-store"
    assert reponse.headers["content-security-policy"] == "default-src 'none'; connect-src 'self'"


def test_la_page_sans_connexion_est_dedans() -> None:
    code = veilleur.programme(installable=True)
    trouve = re.search(r"^const PAGE = (.*);$", code, re.MULTILINE)
    assert trouve is not None
    page = json.loads(trouve[1])

    assert "Pas de connexion" in page
    assert "Ce que vous avez enregistré est en sécurité sur le serveur." in page
    # Sans réseau, elle ne peut rien aller chercher.
    assert re.search(r"(src|href)=", page) is None


@pytest.mark.usefixtures("eteinte")
def test_eteindre_retire_le_veilleur_deja_pose(scene: Scene, front: Path) -> None:
    (front / "apple-icon.png").write_bytes(image(ROUGE))
    with scene.ouvrir() as visite:
        code = visite.get(veilleur.ADRESSE).text
        manifeste = visite.get(MANIFESTE).json()
        # Le fichier du projet, tel quel.
        assert visite.get("/apple-icon.png").content == image(ROUGE)

    assert "unregister()" in code
    assert "fetch" not in code
    assert (manifeste["display"], manifeste["icons"]) == ("browser", [])


# --- Les réglages du développeur -----------------------------------------------------------------


def test_un_projet_d_avant_n_a_rien_a_ecrire() -> None:
    assert choix.lire(SimpleNamespace()) == Choix(installable=True, menus=())


def test_les_reglages_du_projet() -> None:
    menus = ("/rendez-vous/", "/clients/")
    lus = choix.lire(SimpleNamespace(INSTALLABLE=False, MENUS_DU_TELEPHONE=menus))
    assert (lus.installable, lus.menus) == (False, menus)
    # La virgule oubliée : pour Python, ("/clients/") est un texte.
    assert choix.lire(SimpleNamespace(MENUS_DU_TELEPHONE="/clients/")).menus == ("/clients/",)


@pytest.mark.parametrize(
    ("reglages", "dit"),
    [
        ({"INSTALLABLE": "non"}, "True ou False"),
        ({"MENUS_DU_TELEPHONE": ("clients",)}, "« clients »"),
        ({"MENUS_DU_TELEPHONE": ("https://pirate.test/",)}, "« https://pirate.test/ »"),
        ({"MENUS_DU_TELEPHONE": ("//pirate.test/",)}, "« //pirate.test/ »"),
        ({"MENUS_DU_TELEPHONE": ("/a/", "/b/", "/c/", "/d/", "/e/")}, "5 adresses"),
        ({"MENUS_DU_TELEPHONE": ("/a/", "/a/")}, "chacune une fois"),
    ],
)
def test_un_reglage_mal_ecrit_dit_comment_l_ecrire(reglages: dict[str, object], dit: str) -> None:
    with pytest.raises(ValueError, match=re.escape(dit)):
        choix.lire(SimpleNamespace(**reglages))
