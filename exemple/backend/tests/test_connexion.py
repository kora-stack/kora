"""Parcours de connexion par l'API, sur un vrai PostgreSQL."""

import asyncio
import logging
import re
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx2 import ASGITransport, AsyncClient
from pyotp.totp import TOTP

from app.base.audit import Trace
from app.base.connexion import Base
from app.comptes import double, gestion, liens, motdepasse, sessions
from app.comptes.acces import connecte
from app.comptes.modeles import Compte, SessionOuverte
from app.droits.modeles import ADMINISTRATEUR
from app.installable.choix import CHOIX
from app.principal import assembler
from tests.donnees import (
    SECRET,
    Adresses,
    Horloge,
    Relais,
    creer_compte,
    ouverte,
    par_un_relais,
    socle,
)
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter, proteger

TELEPHONE = CHOIX.pour_la_page().model_dump()
"""Ce que la page reçoit avec chaque session."""


def test_se_connecter_puis_se_deconnecter(scene: Scene, visite: TestClient) -> None:
    compte = scene.inscrire()
    assert visite.get("/api/session").json() == {
        "manque": "connexion",
        "compte": None,
        "secours": False,
        "telephone": TELEPHONE,
    }
    refus = visite.get("/api/essai")
    assert (refus.status_code, refus.json()["type"]) == (401, "kora:connexion-necessaire")

    # L'adresse se tape comme on veut.
    reponse = connecter(visite, " Awa@Exemple.CI ")

    assert reponse.json() == {
        "manque": "rien",
        "compte": {
            "id": str(compte.id),
            "email": EMAIL,
            "nom": "awa",
            "roles": ["Membre"],
            "droits": [],
            "limites": [],
            "double_active": False,
            "double_obligatoire": False,
            "codes_restants": 0,
        },
        "secours": False,
        "telephone": TELEPHONE,
    }
    cookie = reponse.headers["set-cookie"].lower()
    assert cookie.startswith("__host-session=")
    for attribut in ("httponly", "secure", "samesite=lax", "path=/", "max-age=604800"):
        assert attribut in cookie
    assert "domain" not in cookie
    assert visite.get("/api/essai").json() == "ouvert"

    jeton = visite.cookies["__Host-session"]
    assert visite.delete("/api/session").status_code == 204
    assert "__Host-session" not in visite.cookies
    # Le jeton gardé ailleurs ne sert plus non plus.
    assert (
        visite.get("/api/essai", headers={"cookie": f"__Host-session={jeton}"}).status_code == 401
    )


def test_sans_domaine_le_cookie_porte_le_nom_du_projet(scene: Scene) -> None:
    async def inscrire(base: Base) -> None:
        """Ajoute un compte au client par défaut.

        Args:
            base: La base ouverte.
        """
        client = await base.trouver_client("defaut")
        assert client
        empreinte = await motdepasse.empreinte(MOT_DE_PASSE)
        await creer_compte(base, client, EMAIL, mot_de_passe=empreinte)

    scene.faire(inscrire)
    with scene.ouvrir(domaine=None, resolution="aucune") as visite:
        cookie = connecter(visite).headers["set-cookie"]

    assert re.match(r"session-[a-z0-9-]+=", cookie)
    # En HTTP, un cookie « Secure » ne reviendrait jamais.
    assert "secure" not in cookie.lower()


def test_les_refus_se_ressemblent_tous(
    scene: Scene, visite: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    scene.inscrire()
    scene.inscrire("invite@exemple.ci", choisi=False)
    parti = scene.inscrire("parti@exemple.ci")
    scene.inscrire("ailleurs@exemple.ci", client=scene.globex)

    async def desactiver(base: Base) -> None:
        """Désactive un compte.

        Args:
            base: La base ouverte.
        """
        async with base.session(scene.acme) as session:
            await session.execute(
                sa.update(Compte).where(Compte.id == parti.id).values(actif=False)
            )

    scene.faire(desactiver)
    with caplog.at_level(logging.INFO, "app"):
        reponses = [
            connecter(visite, EMAIL, "un mauvais mot de passe"),
            connecter(visite, "inconnue@exemple.ci"),
            connecter(visite, "invite@exemple.ci"),
            connecter(visite, "parti@exemple.ci"),
            connecter(visite, "ailleurs@exemple.ci"),
        ]

    assert {(r.status_code, r.text) for r in reponses} == {(401, reponses[0].text)}
    assert not any("set-cookie" in r.headers for r in reponses)
    assert caplog.text.count("Connexion refusée") == 5
    for secret in ("mauvais", "toit", "exemple.ci"):
        assert secret not in caplog.text


def test_trop_d_essais(scene: Scene, visite: TestClient, horloge: Horloge) -> None:
    scene.inscrire()
    for _ in range(5):
        assert connecter(visite, mot_de_passe="faux").status_code == 401

    # Même le bon mot de passe attend : dire autre chose serait un aveu.
    refus = connecter(visite)
    assert (refus.status_code, refus.headers["retry-after"]) == (429, "60")
    assert refus.json()["detail"] == "Trop d'essais. Réessayez dans 1 minute."
    horloge.avancer(timedelta(minutes=1))
    assert connecter(visite).status_code == 200


def test_un_administrateur_doit_proteger_son_compte(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    assert connecter(visite).json()["manque"] == "protection"

    refus = visite.get("/api/essai")
    assert (refus.status_code, refus.json()["type"]) == (403, "kora:protection-necessaire")
    reglage = visite.post("/api/compte/double-authentification").json()
    assert reglage["image"].startswith("data:image/svg+xml")
    faux = visite.post("/api/compte/double-authentification/activation", json={"code": "000000"})
    assert faux.status_code == 422
    assert visite.get("/api/session").json()["manque"] == "protection"

    _, codes = proteger(visite, horloge)

    assert len(set(codes)) == 10
    assert visite.get("/api/essai").status_code == 200
    etat = visite.get("/api/session").json()
    assert (etat["manque"], etat["compte"]["codes_restants"]) == ("rien", 10)
    assert visite.delete("/api/compte/double-authentification").status_code == 403


def test_en_developpement_la_protection_est_au_choix(scene: Scene, horloge: Horloge) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    with scene.ouvrir(developpement=True) as visite:
        assert connecter(visite).json()["manque"] == "rien"
        proteger(visite, horloge)
        assert visite.delete("/api/compte/double-authentification").status_code == 204
        assert not visite.get("/api/session").json()["compte"]["double_active"]


def test_le_code_du_telephone_ne_sert_qu_une_fois(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    telephone, codes = proteger(visite, horloge)
    visite.delete("/api/session")

    attente = connecter(visite)
    assert attente.json() == {
        "manque": "code",
        "compte": None,
        "secours": False,
        "telephone": TELEPHONE,
    }
    avant = visite.cookies["__Host-session"]
    # La moitié du chemin n'ouvre rien, pas même de quoi retirer la protection.
    assert visite.get("/api/essai").status_code == 401
    assert visite.delete("/api/compte/double-authentification").status_code == 401
    code = telephone.at(horloge.heure)
    assert visite.post("/api/session/code", json={"code": "123"}).status_code == 401
    reussi = visite.post("/api/session/code", json={"code": f"{code[:3]} {code[3:]}"})
    assert reussi.json()["manque"] == "rien"
    assert visite.cookies["__Host-session"] != avant

    visite.delete("/api/session")
    connecter(visite)
    rejoue = visite.post("/api/session/code", json={"code": code})
    assert rejoue.status_code == 401
    assert "heure du téléphone" in rejoue.json()["detail"]
    secours = visite.post("/api/session/code", json={"code": codes[0].upper()})
    assert secours.json()["compte"]["codes_restants"] == 9
    visite.delete("/api/session")
    connecter(visite)
    assert visite.post("/api/session/code", json={"code": codes[0]}).status_code == 401

    # Refaire les codes annule les anciens.
    visite.post("/api/session/code", json={"code": codes[1]})
    refaits = visite.post("/api/compte/double-authentification/codes").json()["codes"]
    assert not set(refaits) & set(codes)
    visite.delete("/api/session")
    connecter(visite)
    assert visite.post("/api/session/code", json={"code": codes[2]}).status_code == 401
    assert visite.post("/api/session/code", json={"code": refaits[0]}).status_code == 200


def test_qui_a_le_mot_de_passe_n_essaie_pas_tous_les_codes(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    proteger(visite, horloge)
    visite.delete("/api/session")

    codes: list[int] = []
    for numero in range(8):
        # Redonner le mot de passe entre deux codes n'efface pas les échecs.
        connecter(visite)
        codes.append(visite.post("/api/session/code", json={"code": f"{numero:06}"}).status_code)
    assert codes == [401] * 5 + [429] * 3


def test_le_journal_dit_quel_code_a_servi(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    scene.inscrire()
    connecter(visite)
    telephone, codes = proteger(visite, horloge)
    for code, attendu in (
        (telephone.at(horloge.heure), "avec le code du téléphone"),
        (codes[0], "avec un code de secours"),
    ):
        visite.delete("/api/session")
        connecter(visite)
        caplog.clear()
        with caplog.at_level("INFO", logger="app"):
            assert visite.post("/api/session/code", json={"code": code}).status_code == 200
        assert attendu in caplog.text
        assert code not in caplog.text


def test_le_code_expire_apres_dix_minutes(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    telephone, _ = proteger(visite, horloge)
    visite.delete("/api/session")
    connecter(visite)
    horloge.avancer(timedelta(minutes=11))

    refus = visite.post("/api/session/code", json={"code": telephone.at(horloge.heure)})

    assert (refus.status_code, refus.json()["type"]) == (401, "kora:connexion-necessaire")


def test_le_secret_de_l_application_a_change(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    telephone, codes = proteger(visite, horloge)

    with scene.ouvrir(secret=SECRET[::-1]) as apres:
        connecter(apres)
        refus = apres.post("/api/session/code", json={"code": telephone.at(horloge.heure)})
        assert refus.status_code == 409
        assert "code de secours" in refus.json()["detail"]
        assert apres.post("/api/session/code", json={"code": codes[0]}).status_code == 200


def test_un_geste_sensible_redemande_le_mot_de_passe(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    horloge.avancer(timedelta(minutes=16))
    nouveau = {"mot_de_passe": "la pluie tombe sur la mer"}

    refus = visite.put("/api/compte/mot-de-passe", json=nouveau)
    assert (refus.status_code, refus.json()["type"]) == (403, "kora:preuve-necessaire")
    assert visite.post("/api/compte/double-authentification").status_code == 403
    faux = visite.post("/api/session/preuve", json={"mot_de_passe": "faux"})
    assert (faux.status_code, faux.json()["type"]) == (403, "about:blank")
    assert (
        visite.post("/api/session/preuve", json={"mot_de_passe": MOT_DE_PASSE}).status_code == 204
    )
    assert visite.put("/api/compte/mot-de-passe", json=nouveau).status_code == 204

    visite.delete("/api/session")
    assert connecter(visite).status_code == 401
    assert connecter(visite, mot_de_passe=nouveau["mot_de_passe"]).status_code == 200


def test_changer_de_mot_de_passe_ferme_les_autres_sessions(
    scene: Scene, visite: TestClient
) -> None:
    scene.inscrire()
    connecter(visite)
    with scene.ouvrir() as ailleurs:
        connecter(ailleurs)
        faible = visite.put("/api/compte/mot-de-passe", json={"mot_de_passe": "azertyuiop123"})
        assert faible.status_code == 422
        assert faible.json()["erreurs"][0]["champ"] == "body.mot_de_passe"
        assert ailleurs.get("/api/essai").status_code == 200

        visite.put("/api/compte/mot-de-passe", json={"mot_de_passe": "la pluie tombe sur la mer"})
        assert ailleurs.get("/api/essai").status_code == 401
        assert visite.get("/api/essai").status_code == 200


def test_voir_et_fermer_ses_sessions(scene: Scene, visite: TestClient) -> None:
    scene.inscrire()
    scene.inscrire("ali@exemple.ci")
    connecter(visite)
    with scene.ouvrir() as ailleurs, scene.ouvrir() as d_ali:
        ailleurs.headers["user-agent"] = "Navigateur du telephone"
        connecter(ailleurs)
        connecter(d_ali, "ali@exemple.ci")
        liste = visite.get("/api/compte/sessions").json()
        assert [s["courant"] for s in liste].count(True) == 1
        assert len(liste) == 2
        autre = next(s for s in liste if not s["courant"])
        assert autre["navigateur"] == "Navigateur du telephone"

        # Ali ne peut pas fermer celle d'Awa, ni apprendre qu'elle existe.
        assert d_ali.delete(f"/api/compte/sessions/{autre['id']}").status_code == 404
        assert visite.delete(f"/api/compte/sessions/{autre['id']}").status_code == 204
        assert ailleurs.get("/api/essai").status_code == 401
        assert visite.delete(f"/api/compte/sessions/{autre['id']}").status_code == 404


def test_un_lien_donne_un_mot_de_passe_une_seule_fois(
    scene: Scene, visite: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    compte = scene.inscrire(choisi=False)
    remplace, jeton = scene.lien(compte), scene.lien(compte)
    emploi = {"jeton": jeton, "nom": " Awa Koné ", "mot_de_passe": MOT_DE_PASSE}

    with caplog.at_level(logging.INFO, "app"):
        for _ in range(2):
            lu = visite.post("/api/liens/lecture", json={"jeton": jeton})
            assert lu.json() == {"email": EMAIL, "nom": "awa"}
        assert visite.post("/api/liens/lecture", json={"jeton": remplace}).status_code == 404
        for champ, valeur in (("mot_de_passe", "court"), ("nom", "   ")):
            refus = visite.post("/api/liens/emploi", json={**emploi, champ: valeur})
            assert refus.json()["erreurs"][0]["champ"] == f"body.{champ}"

        reponse = visite.post("/api/liens/emploi", json=emploi)
        assert reponse.json()["compte"]["nom"] == "Awa Koné"
        assert visite.get("/api/essai").status_code == 200
        assert visite.post("/api/liens/emploi", json=emploi).status_code == 404

    async def auteurs(base: Base) -> list[UUID | None]:
        """Lit qui a changé le compte, d'après le journal d'audit.

        Args:
            base: La base ouverte.

        Returns:
            L'auteur de chaque changement.
        """
        demande = sa.select(Trace.auteur).where(Trace.source == "comptes", Trace.geste == "modifie")
        async with base.session(scene.acme) as session:
            return list(await session.scalars(demande))

    # Personne n'était encore connecté : c'est le lien qui dit de qui vient ce geste.
    assert scene.faire(auteurs) == [compte.id]
    assert re.search(r"choisi avec un lien du \d\d/\d\d/\d{4} à \d\d:\d\d UTC", caplog.text)
    for secret in (jeton, "toit", EMAIL):
        assert secret not in caplog.text


def test_un_lien_ne_sert_ni_ailleurs_ni_trop_tard(scene: Scene, horloge: Horloge) -> None:
    jeton = scene.lien(scene.inscrire(choisi=False))

    with scene.ouvrir("globex") as ailleurs:
        assert ailleurs.post("/api/liens/lecture", json={"jeton": jeton}).status_code == 404
    with scene.ouvrir() as visite:
        horloge.avancer(timedelta(hours=23, minutes=59))
        assert visite.post("/api/liens/lecture", json={"jeton": jeton}).status_code == 200
        horloge.avancer(timedelta(minutes=1))
        assert visite.post("/api/liens/lecture", json={"jeton": jeton}).status_code == 404


def test_un_lien_ne_retire_pas_la_double_authentification(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    compte = scene.inscrire()
    connecter(visite)
    proteger(visite, horloge)

    with scene.ouvrir() as ailleurs:
        reponse = ailleurs.post(
            "/api/liens/emploi",
            json={"jeton": scene.lien(compte), "nom": "Awa", "mot_de_passe": MOT_DE_PASSE},
        )
        assert reponse.json()["manque"] == "code"
        assert ailleurs.get("/api/essai").status_code == 401
    # Et les sessions d'avant sont fermées.
    assert visite.get("/api/essai").status_code == 401


def test_la_session_d_un_client_est_refusee_chez_un_autre(scene: Scene, visite: TestClient) -> None:
    scene.inscrire()
    scene.inscrire(client=scene.globex)
    connecter(visite)
    jeton = visite.cookies["__Host-session"]

    with scene.ouvrir("globex") as ailleurs:
        reponse = ailleurs.get("/api/essai", headers={"cookie": f"__Host-session={jeton}"})
        assert reponse.status_code == 401


def test_une_erreur_de_forme_ne_repete_pas_le_mot_de_passe(
    visite: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    reponse = visite.post("/api/session", json={"email": EMAIL, "mot_de_passe": [MOT_DE_PASSE]})

    assert reponse.status_code == 422
    assert "toit" not in reponse.text + caplog.text


@pytest.mark.anyio
async def test_deux_demandes_ensemble_ne_font_servir_un_code_qu_une_fois(
    scene: Scene, horloge: Horloge
) -> None:
    async with ouverte(scene.adresses.application) as base:
        compte = await creer_compte(base, scene.acme, EMAIL)
        async with base.session(scene.acme) as session:
            compte = await session.merge(compte)
            _, secret = await double.preparer(session, compte, scene.reglages)
            codes = await double.activer(
                session, compte, TOTP(secret).at(horloge.heure), scene.reglages
            )
            lien = await liens.creer(session, compte.id)
        assert codes
        horloge.avancer(timedelta(minutes=1))

        async def essayer(code: str) -> bool:
            """Présente un code dans son propre travail.

            Args:
                code: Le code.

            Returns:
                Vrai s'il est accepté.
            """
            async with base.session(scene.acme) as session:
                lu = await session.get_one(Compte, (scene.acme, compte.id))
                return await double.accepter(session, lu, code, scene.reglages) is not None

        async def employer() -> bool:
            """Emploie le lien dans son propre travail.

            Returns:
                Vrai s'il servait encore.
            """
            async with base.session(scene.acme) as session:
                return await liens.employer(session, lien) is not None

        for code in (TOTP(secret).at(horloge.heure), codes[0]):
            resultats = await asyncio.gather(*(essayer(code) for _ in range(6)))
            assert resultats.count(True) == 1
        assert (await asyncio.gather(*(employer() for _ in range(6)))).count(True) == 1


@pytest.fixture
async def relais(base_a_jour: Adresses) -> AsyncGenerator[Relais]:
    """Donne un relais devant PostgreSQL, qui peut être coupé.

    Args:
        base_a_jour: Adresses de la base.

    Yields:
        Le relais ouvert.
    """
    relais = Relais(base_a_jour.application)
    await relais.ouvrir()
    yield relais
    await relais.couper()


@pytest.mark.anyio
async def test_postgresql_tombe_pendant_une_connexion(
    scene: Scene, relais: Relais, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with ouverte(scene.adresses.application) as base:
        await creer_compte(
            base, scene.acme, EMAIL, mot_de_passe=await motdepasse.empreinte(MOT_DE_PASSE)
        )
    convient = motdepasse.convient

    async def puis_couper(empreinte: str | None, mot_de_passe: str) -> bool:
        """Vérifie le mot de passe, puis arrête PostgreSQL.

        Args:
            empreinte: Empreinte gardée.
            mot_de_passe: Mot de passe saisi.

        Returns:
            Vrai s'il est bon.
        """
        correct = await convient(empreinte, mot_de_passe)
        await relais.couper()
        return correct

    monkeypatch.setattr(motdepasse, "convient", puis_couper)
    reglages = replace(scene.reglages, base=par_un_relais(scene.adresses.application, relais.port))
    api = socle(reglages)
    adresse = "https://acme.exemple.ci"
    # Dans la même boucle que le relais, contrairement à « navigateur ».
    async with (
        api.router.lifespan_context(api),
        AsyncClient(
            transport=ASGITransport(assembler(api, reglages)),
            base_url=adresse,
            headers={"origin": adresse},
        ) as visite,
    ):
        reponse = await visite.post(
            "/api/session", json={"email": EMAIL, "mot_de_passe": MOT_DE_PASSE}
        )

    assert reponse.status_code == 503
    assert "set-cookie" not in reponse.headers


NOUVEAU = "la pluie tombe sur la mer"

type Geste = Callable[[], Coroutine[Any, Any, object]]


@asynccontextmanager
async def ensemble(scene: Scene) -> AsyncGenerator[Callable[[], AsyncClient]]:
    """Lance l'application dans la boucle du test, pour des demandes simultanées.

    Args:
        scene: L'application.

    Yields:
        De quoi ouvrir un navigateur de plus.
    """
    api = socle(scene.reglages)
    api.add_api_route("/api/essai", lambda: "ouvert", dependencies=[connecte()])
    app = assembler(api, scene.reglages)
    adresse = "https://acme.exemple.ci"
    async with api.router.lifespan_context(api):
        yield lambda: AsyncClient(
            transport=ASGITransport(app), base_url=adresse, headers={"origin": adresse}
        )


def pendant_le_calcul(monkeypatch: pytest.MonkeyPatch, fonction: str, geste: Geste) -> None:
    """Fait un geste juste après le prochain calcul de mot de passe, avant sa suite.

    C'est le moment où la demande en cours ne réserve rien dans la base.

    Args:
        monkeypatch: Outil de pytest.
        fonction: « convient » ou « empreinte ».
        geste: Ce que fait quelqu'un d'autre à ce moment. Une seule fois.
    """
    vraie = getattr(motdepasse, fonction)
    gestes = [geste]

    async def puis_agir(*arguments: Any) -> Any:  # noqa: ANN401
        """Calcule, puis laisse l'autre agir.

        Args:
            *arguments: Ceux de la vraie fonction.

        Returns:
            Ce que rend la vraie fonction.
        """
        rendu = await vraie(*arguments)
        if gestes:
            await gestes.pop()()
        return rendu

    monkeypatch.setattr(motdepasse, fonction, puis_agir)


@pytest.mark.anyio
@pytest.mark.parametrize("geste", ["mot de passe", "double", "lien", "desactive"])
async def test_une_connexion_en_cours_ne_survit_pas_a_un_changement(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, geste: str
) -> None:
    async with (
        ouverte(scene.adresses.application) as base,
        ensemble(scene) as ouvrir,
        ouvrir() as victime,
        ouvrir() as pirate,
    ):
        compte = await creer_compte(
            base, scene.acme, EMAIL, mot_de_passe=await motdepasse.empreinte(MOT_DE_PASSE)
        )
        identifiants = {"email": EMAIL, "mot_de_passe": MOT_DE_PASSE}
        assert (await victime.post("/api/session", json=identifiants)).status_code == 200
        reglage = (await victime.post("/api/compte/double-authentification")).json()
        async with base.session(scene.acme) as session:
            jeton = await liens.creer(session, compte.id)

        async def agir() -> None:
            """Fait le geste de la victime, ou de son administrateur."""
            if geste == "mot de passe":
                fait = await victime.put("/api/compte/mot-de-passe", json={"mot_de_passe": NOUVEAU})
            elif geste == "double":
                fait = await victime.post(
                    "/api/compte/double-authentification/activation",
                    json={"code": TOTP(reglage["secret"]).now()},
                )
            elif geste == "lien":
                fait = await victime.post(
                    "/api/liens/emploi", json={"jeton": jeton, "nom": "A", "mot_de_passe": NOUVEAU}
                )
            else:
                async with base.session(scene.acme) as session:
                    await session.execute(sa.update(Compte).values(actif=False))
                return
            assert fait.is_success, fait.text

        pendant_le_calcul(monkeypatch, "convient", agir)
        recu = await pirate.post("/api/session", json=identifiants)

        if geste == "double":
            assert recu.json() == {
                "manque": "code",
                "compte": None,
                "secours": False,
                "telephone": TELEPHONE,
            }
        else:
            assert recu.status_code == 401
        assert (await pirate.get("/api/essai")).status_code == 401


@pytest.mark.anyio
async def test_un_depannage_l_emporte_sur_un_changement_en_cours(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        ouverte(scene.adresses.application) as base,
        ensemble(scene) as ouvrir,
        ouvrir() as pirate,
    ):
        await creer_compte(
            base, scene.acme, EMAIL, mot_de_passe=await motdepasse.empreinte(MOT_DE_PASSE)
        )
        identifiants = {"email": EMAIL, "mot_de_passe": MOT_DE_PASSE}
        assert (await pirate.post("/api/session", json=identifiants)).status_code == 200

        async def depanner() -> None:
            """Rend le compte à son propriétaire."""
            async with base.session(scene.acme) as session:
                await gestion.depanner(session, EMAIL)

        pendant_le_calcul(monkeypatch, "empreinte", depanner)
        refus = await pirate.put("/api/compte/mot-de-passe", json={"mot_de_passe": NOUVEAU})

        assert (refus.status_code, refus.json()["type"]) == (401, "kora:connexion-necessaire")
        identifiants["mot_de_passe"] = NOUVEAU
        assert (await pirate.post("/api/session", json=identifiants)).status_code == 401


@pytest.mark.anyio
async def test_se_deconnecter_pendant_une_preuve(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with (
        ouverte(scene.adresses.application) as base,
        ensemble(scene) as ouvrir,
        ouvrir() as onglet,
        ouvrir() as autre_onglet,
    ):
        await creer_compte(
            base, scene.acme, EMAIL, mot_de_passe=await motdepasse.empreinte(MOT_DE_PASSE)
        )
        identifiants = {"email": EMAIL, "mot_de_passe": MOT_DE_PASSE}
        await onglet.post("/api/session", json=identifiants)
        autre_onglet.cookies.update(onglet.cookies)
        pendant_le_calcul(monkeypatch, "convient", lambda: autre_onglet.delete("/api/session"))

        refus = await onglet.post("/api/session/preuve", json={"mot_de_passe": MOT_DE_PASSE})

        assert (refus.status_code, refus.json()["type"]) == (401, "kora:connexion-necessaire")


@pytest.mark.anyio
async def test_refaire_ses_codes_plusieurs_fois_ensemble_n_en_laisse_que_dix(scene: Scene) -> None:
    async with (
        ouverte(scene.adresses.application) as base,
        ensemble(scene) as ouvrir,
        ouvrir() as visite,
    ):
        await creer_compte(
            base, scene.acme, EMAIL, mot_de_passe=await motdepasse.empreinte(MOT_DE_PASSE)
        )
        await visite.post("/api/session", json={"email": EMAIL, "mot_de_passe": MOT_DE_PASSE})
        reglage = (await visite.post("/api/compte/double-authentification")).json()
        code = {"code": TOTP(reglage["secret"]).now()}
        await visite.post("/api/compte/double-authentification/activation", json=code)

        refaits = await asyncio.gather(
            *(visite.post("/api/compte/double-authentification/codes") for _ in range(4))
        )

        assert {r.status_code for r in refaits} == {200}
        assert (await visite.get("/api/session")).json()["compte"]["codes_restants"] == 10


def test_le_secret_change_pendant_l_activation(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    scene.inscrire()
    connecter(visite)
    reglage = visite.post("/api/compte/double-authentification").json()
    with scene.ouvrir(secret=SECRET[::-1]) as apres:
        connecter(apres)
        refus = apres.post(
            "/api/compte/double-authentification/activation",
            json={"code": TOTP(reglage["secret"]).at(horloge.heure)},
        )
    assert refus.status_code == 409
    assert "Recommencez" in refus.json()["detail"]


def test_un_lien_leve_aussi_l_attente_de_celui_qui_l_emploie(
    scene: Scene, visite: TestClient, horloge: Horloge
) -> None:
    del horloge
    compte = scene.inscrire()
    for _ in range(5):
        connecter(visite, mot_de_passe="faux")
    assert connecter(visite).status_code == 429

    emploi = {"jeton": scene.lien(compte), "nom": "Awa", "mot_de_passe": NOUVEAU}
    assert visite.post("/api/liens/emploi", json=emploi).status_code == 200
    visite.delete("/api/session")
    assert connecter(visite, mot_de_passe=NOUVEAU).status_code == 200


def test_le_journal_dit_pourquoi_un_compte_attend(
    scene: Scene, visite: TestClient, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    del horloge
    compte = scene.inscrire()
    for _ in range(6):
        connecter(visite, mot_de_passe="faux")
    assert f"Essai refusé sans être vérifié : compte {compte.id}" in caplog.text


@pytest.mark.parametrize("champ", ["email", "nom"])
def test_un_caractere_de_controle_est_refuse(
    scene: Scene, visite: TestClient, caplog: pytest.LogCaptureFixture, champ: str
) -> None:
    emploi = {"jeton": scene.lien(scene.inscrire(choisi=False)), "nom": "Awa\0"}
    if champ == "email":
        refus = connecter(visite, "awa\0@exemple.ci")
    else:
        refus = visite.post("/api/liens/emploi", json={**emploi, "mot_de_passe": MOT_DE_PASSE})

    assert refus.status_code == 422, refus.text
    assert refus.json()["erreurs"][0]["champ"] == f"body.{champ}"
    assert "argon2" not in caplog.text
    assert "exemple.ci" not in caplog.text


def test_un_mot_de_passe_enorme_est_refuse_sans_etre_lu(scene: Scene, visite: TestClient) -> None:
    scene.inscrire()
    # Trop long pour être le bon, mais la demande reste raisonnable : refus ordinaire.
    assert connecter(visite, mot_de_passe="a" * 10_000).status_code == 401
    refus = connecter(visite, mot_de_passe="a" * 2_000_000)
    assert refus.status_code == 413
    assert refus.json()["title"] == "Contenu trop volumineux"
    # Le bon mot de passe marche encore : rien n'est resté bloqué.
    assert connecter(visite).status_code == 200


def test_un_champ_trop_long_est_explique_en_francais(visite: TestClient) -> None:
    refus = connecter(visite, "a" * 300)
    assert refus.json()["erreurs"][0]["message"] == "254 caractères au plus."


@pytest.mark.anyio
async def test_fermer_une_session_pendant_que_le_compte_est_desactive(scene: Scene) -> None:
    compte = await asyncio.to_thread(scene.inscrire)
    api = socle(scene.reglages)
    origine = "https://acme.exemple.ci"
    async with (
        ouverte(scene.adresses.application) as base,
        AsyncClient(
            transport=ASGITransport(assembler(api, scene.reglages)),
            base_url=origine,
            headers={"origin": origine},
        ) as visite,
    ):
        api.state.base = base
        recu = {"email": EMAIL, "mot_de_passe": MOT_DE_PASSE}
        ouvertes: list[str] = []
        for _ in range(2):
            await visite.post("/api/session", json=recu)
            siennes = (await visite.get("/api/compte/sessions")).json()
            ouvertes = [s["id"] for s in siennes if not s["courant"]] or ouvertes
        async with base.session(scene.acme) as session, asyncio.TaskGroup() as groupe:
            await session.get_one(Compte, (scene.acme, compte.id), with_for_update=True)
            # L'autre session est prise la première, comme « fermer_toutes » peut le faire.
            autre = sa.select(SessionOuverte.id).where(SessionOuverte.id == UUID(ouvertes[0]))
            await session.execute(autre.with_for_update())
            demande = groupe.create_task(visite.delete(f"/api/compte/sessions/{ouvertes[0]}"))
            async with asyncio.timeout(10):
                attente = sa.text("select count(*) from pg_locks where not granted")
                while not await session.scalar(attente):
                    await session.execute(sa.text("select pg_sleep(0.02)"))
            await sessions.fermer_toutes(session, compte.id)
            await session.commit()
        assert demande.result().status_code == 401
