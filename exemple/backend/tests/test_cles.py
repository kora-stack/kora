"""Clés d'accès par l'API, sur un vrai PostgreSQL et avec un faux appareil."""

import logging
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.base.audit import Trace
from app.base.connexion import Base
from app.comptes import cles, gestion, limites
from app.comptes.modeles import Compte, Echecs
from app.droits.modeles import ADMINISTRATEUR
from tests.cle import ADRESSE, FausseCle, ajouter_une_cle, en_texte, entrer
from tests.donnees import Horloge
from tests.scene import EMAIL, Scene, connecter, proteger


def test_entrer_avec_son_doigt(scene: Scene, visite: TestClient, horloge: Horloge) -> None:
    scene.inscrire()
    connecter(visite)
    # Le mot de passe demanderait maintenant un code. La clé vaut les deux.
    proteger(visite, horloge)
    cle, numero = ajouter_une_cle(visite)
    visite.delete("/api/session")
    horloge.avancer(timedelta(hours=1))

    reponse = entrer(visite, cle)

    assert reponse.status_code == 200, reponse.text
    assert (reponse.json()["manque"], reponse.json()["compte"]["email"]) == ("rien", EMAIL)
    assert reponse.headers["set-cookie"].lower().startswith("__host-session=")
    [sienne] = visite.get("/api/compte/cles").json()
    assert (sienne["id"], sienne["nom"], sienne["ici"]) == (numero, "Téléphone", True)
    assert sienne["employee_le"] is not None
    assert faits(scene)[-2:] == ["Déconnexion", "Connexion, avec une clé d'accès"]


def test_une_reponse_ne_sert_qu_une_fois(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    scene.inscrire()
    connecter(visite)
    # Partagée entre deux appareils, elle n'a pas de compteur pour trahir la copie.
    cle, _ = ajouter_une_cle(visite, FausseCle(avance=0))
    horloge.avancer(timedelta(seconds=1))
    reponse = cle.signer(visite.get("/api/session/cle").json())

    assert visite.post("/api/session/cle", json=reponse).status_code == 200
    with caplog.at_level(logging.INFO):
        refus = visite.post("/api/session/cle", json=reponse)

    assert (refus.status_code, refus.json()["detail"]) == (
        409,
        "Cette demande a trop attendu. Recommencez.",
    )
    # La bibliothèque écrirait « authenticated », avant que nous ayons fini de contrôler.
    assert "authenticated" not in caplog.text
    horloge.avancer(timedelta(seconds=1))
    assert entrer(visite, cle).status_code == 200


def test_un_defi_dure_cinq_minutes(scene: Scene, visite: TestClient, horloge: Horloge) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    trop_tard = visite.get("/api/session/cle").json()
    horloge.avancer(timedelta(seconds=1))
    a_temps = visite.get("/api/session/cle").json()

    # Le plus ancien d'abord : aucun n'a encore servi, seule la durée peut le refuser.
    horloge.avancer(cles.DUREE_DU_DEFI)
    assert visite.post("/api/session/cle", json=cle.signer(trop_tard)).status_code == 409
    assert visite.post("/api/session/cle", json=cle.signer(a_temps)).status_code == 200


def test_un_defi_invente_ou_d_un_autre_usage(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    connexion = visite.get("/api/session/cle").json()
    preuve = visite.get("/api/session/preuve/cle").json()
    ajout = visite.post("/api/compte/cles/defi").json()

    for defi in (en_texte(bytes(56)), en_texte(b"court"), preuve["defi"], ajout["defi"]):
        reponse = visite.post("/api/session/cle", json=cle.signer(connexion | {"defi": defi}))
        assert reponse.status_code == 409, defi
    for defi in (connexion["defi"], ajout["defi"]):
        reponse = visite.post("/api/session/preuve/cle", json=cle.signer(preuve | {"defi": defi}))
        assert reponse.status_code == 409
    autre = FausseCle(b"une autre")
    recue = autre.creer(ajout | {"defi": connexion["defi"]})
    assert visite.post("/api/compte/cles", json=recue).status_code == 409


def test_les_refus_se_ressemblent_tous(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    compte = scene.inscrire()
    connecter(visite)
    bonne, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    defi = visite.get("/api/session/cle").json()
    sans_doigt = FausseCle(bonne.numero, verifiee=False, secret=bonne.secret, compteur=10)
    voisine = FausseCle(bonne.numero, secret=bonne.secret, personne=en_texte(bytes(16)))

    def signee(**client: object) -> dict[str, object]:
        """Signe vraiment autre chose que ce qu'un navigateur écrirait ici.

        Args:
            **client: Ce qui change.

        Returns:
            La demande.
        """
        return FausseCle(bonne.numero, secret=bonne.secret, compteur=10, client=client).signer(defi)

    # Un navigateur l'envoie, et il suffit ailleurs à reconnaître une page de l'application.
    visite.headers["sec-fetch-site"] = "same-origin"
    demandes = {
        "inconnue": FausseCle(b"jamais vue").signer(defi),
        "autre secret": FausseCle(bonne.numero).signer(defi),
        "personne non vérifiée": sans_doigt.signer(defi),
        "autre personne": voisine.signer(defi),
        "faux site": bonne.signer(defi, "https://acme.exemple.ci.pirate.test"),
        "client voisin": bonne.signer(defi, "https://globex.exemple.ci"),
        "autre domaine": bonne.signer(defi | {"domaine": "globex.exemple.ci"}),
        "réponse d'une création": signee(type="webauthn.create"),
        "page cachée dans une autre": signee(crossOrigin=True),
        "sans adresse": signee(origin=None),
        "octets abîmés": bonne.signer(defi) | {"appareil": "AAAA"},
        "pas des octets": bonne.signer(defi) | {"cle": "é"},
    }
    reponses = {
        nom: visite.post("/api/session/cle", json=demande) for nom, demande in demandes.items()
    }

    assert {(r.status_code, r.text) for r in reponses.values()} == {
        (401, reponses["inconnue"].text)
    }, {nom: r.text for nom, r in reponses.items()}
    # La vraie clé marche encore : ces refus n'ont rien consommé.
    assert visite.post("/api/session/cle", json=bonne.signer(defi)).status_code == 200

    async def desactiver(base: Base) -> None:
        """Désactive le compte.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(
                sa.update(Compte).where(Compte.id == compte.id).values(actif=False)
            )

    scene.faire(desactiver)
    horloge.avancer(timedelta(seconds=1))
    assert entrer(visite, bonne).text == reponses["inconnue"].text
    assert EMAIL not in caplog.text


def test_une_cle_copiee_se_voit(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    copie = FausseCle(cle.numero, personne=cle.personne, secret=cle.secret)
    cle.compteur = 5
    assert entrer(visite, cle).status_code == 200

    horloge.avancer(timedelta(seconds=1))
    with caplog.at_level(logging.ERROR, "app"):
        assert entrer(visite, copie).status_code == 401

    assert "son compteur recule de 6 à 1" in caplog.text


def test_la_cle_d_un_client_n_ouvre_rien_chez_le_voisin(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    scene.inscrire(client=scene.globex)
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))

    with scene.ouvrir("globex") as voisin:
        defi = voisin.get("/api/session/cle").json()
        reponse = voisin.post(
            "/api/session/cle", json=cle.signer(defi, "https://globex.exemple.ci")
        )

        assert (defi["domaine"], reponse.status_code) == ("globex.exemple.ci", 401)


def test_un_geste_sensible_avec_sa_cle(scene: Scene, visite: TestClient, horloge: Horloge) -> None:
    scene.inscrire()
    scene.inscrire("ali@exemple.ci")
    connecter(visite)
    # Sans clé, la page ne propose que le mot de passe.
    assert visite.get("/api/session/preuve/cle").json()["cles"] == []
    cle, numero = ajouter_une_cle(visite)
    horloge.avancer(timedelta(minutes=16))
    refus = visite.delete(f"/api/compte/cles/{numero}")
    assert (refus.status_code, refus.json()["type"]) == (403, "kora:preuve-necessaire")
    defi = visite.get("/api/session/preuve/cle").json()
    assert defi["cles"] == [en_texte(cle.numero)]

    with scene.ouvrir() as d_ali:
        connecter(d_ali, "ali@exemple.ci")
        a_ali, _ = ajouter_une_cle(d_ali, FausseCle(b"celle d'Ali"))
        # Ni la clé d'une autre personne, ni le défi d'une autre session.
        reponse = visite.post("/api/session/preuve/cle", json=a_ali.signer(defi))
        assert reponse.status_code == 403
        assert d_ali.post("/api/session/preuve/cle", json=a_ali.signer(defi)).status_code == 409
        assert d_ali.delete(f"/api/compte/cles/{numero}").status_code == 404

    assert visite.post("/api/session/preuve/cle", json=cle.signer(defi)).status_code == 204
    assert visite.delete(f"/api/compte/cles/{numero}").status_code == 204
    assert visite.delete(f"/api/compte/cles/{numero}").status_code == 404
    assert visite.get("/api/compte/cles").json() == []
    assert faits(scene)[-1] == "Clé d'accès retirée : Téléphone"


def test_ajouter_une_cle(
    scene: Scene, visite: TestClient, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene.inscrire()
    connecter(visite)
    premiere, _ = ajouter_une_cle(visite)
    a_creer = visite.post("/api/compte/cles/defi").json()
    assert a_creer["deja"] == [en_texte(premiere.numero)]
    assert (a_creer["domaine"], a_creer["email"], a_creer["nom"]) == (
        "acme.exemple.ci",
        EMAIL,
        "awa",
    )

    neuve = FausseCle(b"neuve")
    refus = {
        "vide": (neuve.creer(a_creer, "  "), 422),
        "faux site": (neuve.creer(a_creer, adresse="https://pirate.test"), 422),
        "abîmée": (neuve.creer(a_creer) | {"attestation": "AAAA"}, 422),
        "sans doigt": (FausseCle(b"neuve", verifiee=False).creer(a_creer), 422),
        "déjà là": (premiere.creer(a_creer), 409),
        "numéro trop long": (FausseCle(bytes(1024)).creer(a_creer), 422),
    }
    for nom, (demande, code) in refus.items():
        assert visite.post("/api/compte/cles", json=demande).status_code == code, nom
    assert len(visite.get("/api/compte/cles").json()) == 1

    with monkeypatch.context() as limite:
        limite.setattr(cles, "NOMBRE_MAXIMAL", 1)
        assert visite.post("/api/compte/cles/defi").status_code == 409
        assert visite.post("/api/compte/cles", json=neuve.creer(a_creer)).status_code == 409

    horloge.avancer(timedelta(minutes=16))
    assert visite.post("/api/compte/cles", json=neuve.creer(a_creer)).status_code == 403


def test_telephone_perdu_retire_les_cles(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)

    async def depanner(base: Base) -> None:
        """Fait comme « kora-wrapper compte depanner ».

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await gestion.depanner(session, EMAIL)

    scene.faire(depanner)
    horloge.avancer(timedelta(seconds=1))

    assert entrer(visite, cle).status_code == 401


def test_la_double_authentification_exigee_le_reste(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecter(visite)
    # La clé s'ajoute avant : la page du compte est la seule ouverte.
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))

    # Sans elle, le mot de passe seul suffirait encore à entrer.
    assert entrer(visite, cle).json()["manque"] == "protection"


def test_activer_le_code_du_telephone_retire_les_cles_d_avant(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    with scene.ouvrir() as intrus:
        connecter(intrus)
        # Le mot de passe d'Awa a été vu, et il suffisait pour ajouter une clé.
        volee, _ = ajouter_une_cle(intrus)
    connecter(visite)

    telephone, _ = proteger(visite, horloge)

    assert entrer(visite, volee).status_code == 401
    assert faits(scene)[-2:] == ["Clés d'accès retirées", "Double authentification activée"]
    # Changer de téléphone n'y touche pas : il fallait déjà l'ancien pour en ajouter une.
    connecter(visite)
    visite.post("/api/session/code", json={"code": telephone.at(horloge.heure)})
    sienne, _ = ajouter_une_cle(visite)
    proteger(visite, horloge)
    assert entrer(visite, sienne).status_code == 200


def test_une_cle_survit_au_mot_de_passe_change_et_aux_essais_d_un_autre(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    neuf = {"mot_de_passe": "une pirogue sur la lagune"}
    assert visite.put("/api/compte/mot-de-passe", json=neuf).status_code == 204
    assert entrer(visite, cle).status_code == 200

    async def bloquer(base: Base) -> None:
        """Fait comme cent essais ratés.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await limites.compter(session, EMAIL, "192.0.2.1")
            await session.execute(
                sa.update(Echecs).where(Echecs.sorte == "compte").values(nombre=100)
            )

    scene.faire(bloquer)
    horloge.avancer(timedelta(seconds=1))
    assert entrer(visite, cle).status_code == 200


def test_sur_un_autre_port(scene: Scene, visite: TestClient, horloge: Horloge) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(seconds=1))
    port = f"{ADRESSE}:8443"
    visite.headers.update({"host": "acme.exemple.ci:8443", "origin": port})
    defi = visite.get("/api/session/cle").json()

    assert defi["domaine"] == "acme.exemple.ci"
    assert visite.post("/api/session/cle", json=cle.signer(defi)).status_code == 401
    assert visite.post("/api/session/cle", json=cle.signer(defi, port)).status_code == 200


def test_l_heure_du_serveur_recule(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    scene.inscrire()
    connecter(visite)
    cle, _ = ajouter_une_cle(visite)
    horloge.avancer(timedelta(days=30))
    assert entrer(visite, cle).status_code == 200
    horloge.avancer(timedelta(days=-29))

    assert entrer(visite, cle).status_code == 409
    assert "l'heure du serveur a reculé" in caplog.text


def test_par_une_adresse_ip(scene: Scene) -> None:
    with scene.ouvrir(domaine=None, resolution="aucune") as visite:
        visite.headers["host"] = "192.168.1.10:8080"
        visite.headers["origin"] = "http://192.168.1.10:8080"

        refus = visite.get("/api/session/cle")

        assert refus.status_code == 409
        assert "adresse IP" in refus.json()["detail"]


def test_une_ancienne_adresse(scene: Scene, visite: TestClient) -> None:
    scene.inscrire()
    connecter(visite)
    ajouter_une_cle(visite)

    async def demenager(base: Base) -> None:
        """Fait comme si la clé datait d'une autre adresse du serveur.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(sa.update(cles.Cle).values(domaine="ancien.exemple.ci"))

    scene.faire(demenager)

    [ancienne] = visite.get("/api/compte/cles").json()
    assert (ancienne["domaine"], ancienne["ici"]) == ("ancien.exemple.ci", False)
    # L'appareil peut en créer une pour la nouvelle adresse.
    assert visite.post("/api/compte/cles/defi").json()["deja"] == []


def faits(scene: Scene) -> list[str]:
    """Lit ce que le journal d'audit raconte des comptes d'« acme ».

    Args:
        scene: L'application.

    Returns:
        Les faits, du plus ancien au plus récent.
    """

    async def lire(base: Base) -> list[str]:
        """Lit le journal.

        Args:
            base: La base ouverte.

        Returns:
            Les faits.
        """
        async with base.session(scene.acme) as session:
            lus = await session.scalars(
                sa.select(Trace.fait).where(Trace.fait.is_not(None)).order_by(Trace.id)
            )
            return [fait for fait in lus if fait]

    return scene.faire(lire)
