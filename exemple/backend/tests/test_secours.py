"""Application pendant une panne de PostgreSQL, coupé puis rétabli pour de vrai."""

import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app import horloge as heure
from app.base import connexion
from app.base.client import SessionDuClient
from app.comptes.acces import Moi, connecte, droit, publique
from app.droits.catalogue import Catalogue, Droit, declarer
from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.droits.politique import Politiques
from app.installable.choix import CHOIX
from app.secours import tenue
from app.secours.copie import ALERTE, LIMITE, Copie
from app.secours.fichiers import Fichiers
from app.secours.mode import Secours
from tests.donnees import SECRET, Horloge, Interrupteur, attendre, creer_role, relais_a_part
from tests.scene import EMAIL, Scene, connecter, proteger

TELEPHONE = CHOIX.pour_la_page().model_dump()
"""Ce que la page reçoit avec chaque session."""

SECOURS = "kora:secours"


def ajouter(api: FastAPI) -> None:
    """Ajoute un module d'exemple, qui lit ailleurs que dans la base.

    Args:
        api: API à compléter.
    """
    declarer(
        api,
        "Stock",
        [
            Droit("stock.lire", "Voir le stock", lecture=True, membre=True),
            Droit("stock.vider", "Vider le stock"),
        ],
    )

    @api.get("/api/stock", dependencies=[droit("stock.lire")])
    async def lire(moi: Moi) -> str:  # pyright: ignore[reportUnusedFunction]
        """Répond sans la base.

        Args:
            moi: Session de la personne.

        Returns:
            Son nom.
        """
        return moi.compte.nom

    @api.get("/api/stock/vide", dependencies=[droit("stock.vider")])
    async def lire_le_vide() -> str:  # pyright: ignore[reportUnusedFunction]
        return "vide"

    @api.post("/api/stock", dependencies=[droit("stock.lire")])
    async def ecrire() -> str:  # pyright: ignore[reportUnusedFunction]
        return "écrit"

    @api.get("/api/stock/base", dependencies=[connecte()])
    async def lire_la_base(_: SessionDuClient) -> str:  # pyright: ignore[reportUnusedFunction]
        """A besoin de la base.

        Args:
            _: Session de la base.

        Returns:
            « lu ».
        """
        return "lu"

    @api.get("/api/horaires", dependencies=[publique()])
    async def lire_les_horaires() -> str:  # pyright: ignore[reportUnusedFunction]
        return "8 h"


class Panne:
    """Application de la scène, dont PostgreSQL peut être coupé.

    Attributes:
        scene: L'application et ses clients.
        base: Coupe et rétablit PostgreSQL.
        fichiers: Dossier où elle écrit ses copies.
    """

    def __init__(self, scene: Scene, base: Interrupteur, donnees: Path) -> None:
        """Prépare l'application.

        Args:
            scene: Scène, dont les réglages sont changés.
            base: Interrupteur de sa base.
            donnees: Dossier de données de l'application.
        """
        scene.reglages = replace(scene.reglages, base=base.adresse, donnees=donnees)
        self.scene = scene
        self.base = base
        self.fichiers = Fichiers(donnees / "secours", SECRET)

    @contextmanager
    def connectee(self, email: str = EMAIL) -> Generator[TestClient]:
        """Lance l'application et y connecte une personne, dont la copie est écrite.

        Args:
            email: Adresse d'un compte de « acme ».

        Yields:
            Son navigateur.
        """
        with self.scene.ouvrir(ajouter=ajouter) as visite:
            assert connecter(visite, email).status_code == 200
            self.attendre_la_copie()
            yield visite

    def attendre_la_copie(self, client: UUID | None = None) -> None:
        """Attend que la copie d'un client soit écrite.

        Args:
            client: Le client, « acme » par défaut.
        """
        attendre(lambda: (client or self.scene.acme) in self.fichiers.clients())

    def fichier(self, client: UUID | None = None) -> Path:
        """Donne le fichier d'une copie.

        Args:
            client: Le client, « acme » par défaut.

        Returns:
            Le fichier.
        """
        return self.fichiers.dossier / f"{client or self.scene.acme}.copie"

    @contextmanager
    def relancee(self, ancien: TestClient, client: str = "acme") -> Generator[TestClient]:
        """Relance l'application, avec les cookies d'un navigateur déjà connecté.

        Args:
            ancien: Le navigateur.
            client: Client visité.

        Yields:
            Un navigateur qui a les mêmes cookies.
        """
        with self.scene.ouvrir(client, ajouter=ajouter) as visite:
            for nom, valeur in ancien.cookies.items():
                visite.cookies.set(nom, valeur)
            yield visite


@pytest.fixture
def panne(scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Panne]:
    """Met un interrupteur entre l'application et PostgreSQL.

    Args:
        scene: L'application.
        tmp_path: Dossier temporaire du test.
        monkeypatch: Outil de pytest.

    Yields:
        La panne, pas encore déclenchée.
    """
    monkeypatch.setattr(connexion, "PAUSE", 1)
    monkeypatch.setattr(tenue, "_REPOS", 0.05)
    with relais_a_part(scene.adresses.application) as base:
        yield Panne(scene, base, tmp_path / "donnees")


def genre(visite: TestClient, methode: str, chemin: str) -> tuple[int, str]:
    """Fait une demande qui doit être refusée.

    Args:
        visite: Le navigateur.
        methode: Méthode HTTP.
        chemin: Adresse.

    Returns:
        Le code, et le genre du refus.
    """
    reponse = visite.request(methode, chemin, json={} if methode != "GET" else None)
    return reponse.status_code, reponse.json()["type"]


def test_la_personne_reste_connectee_sans_rien_ecrire(
    panne: Panne, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="app")
    panne.scene.inscrire()
    with panne.connectee() as visite:
        avant = visite.get("/api/session").json()
        assert not avant["secours"]
        panne.base.couper()

        # Dès la première demande, sans une erreur entre les deux.
        pendant = visite.get("/api/session").json()
        assert pendant["secours"]
        assert pendant["compte"] == avant["compte"] | {"codes_restants": None}
        assert visite.get("/api/etat").json()["base"] == "indisponible"
        assert visite.get("/api/horaires").json() == "8 h"

        assert visite.get("/api/stock").json() == "awa"
        assert genre(visite, "GET", "/api/stock/base") == (503, SECOURS)
        assert genre(visite, "GET", "/api/stock/vide") == (403, "kora:droit-necessaire")
        assert genre(visite, "POST", "/api/stock") == (503, SECOURS)
        assert genre(visite, "PUT", "/api/compte/mot-de-passe")[0] == 503
        refus = visite.post("/api/session", json={"email": EMAIL, "mot_de_passe": "x"})
        assert (refus.status_code, refus.json()["type"]) == (503, SECOURS)
        assert refus.headers["retry-after"]
        assert "rien ne peut être enregistré" in refus.json()["detail"]

        panne.base.retablir()
        attendre(lambda: visite.get("/api/etat").json()["base"] == "prete")
        assert visite.get("/api/session").json() == avant
        assert visite.post("/api/stock").json() == "écrit"
        assert visite.get("/api/stock/base").json() == "lu"

    assert caplog.text.count("la base manque ; 1 client(s) servi(s)") == 1
    assert caplog.text.count("fin de la panne") == 1
    assert EMAIL not in caplog.text


def test_sans_session_personne_n_entre(panne: Panne) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        panne.base.couper()

        visite.cookies.clear()
        assert visite.get("/api/session").json() == {
            "manque": "connexion",
            "compte": None,
            "secours": True,
            "telephone": TELEPHONE,
        }
        assert genre(visite, "GET", "/api/stock") == (401, "kora:connexion-necessaire")
        visite.cookies.set("__Host-session", "invente")
        assert genre(visite, "GET", "/api/stock") == (401, "kora:connexion-necessaire")


@pytest.mark.parametrize("role", [ADMINISTRATEUR, MEMBRE, LECTEUR, "Caisse", "Lecteur et caisse"])
def test_les_droits_sont_ceux_d_avant_la_panne(panne: Panne, horloge: Horloge, role: str) -> None:
    roles = [role]
    if "aisse" in role:
        caisse = panne.scene.faire(
            lambda base: creer_role(base, panne.scene.acme, "Caisse", "stock.vider")
        )
        roles = [caisse] if role == "Caisse" else [LECTEUR, caisse]
    panne.scene.inscrire(role=roles)
    chemins = ["/api/stock", "/api/stock/vide", "/api/utilisateurs/roles", "/api/essai"]
    with panne.connectee() as visite:
        if role == ADMINISTRATEUR:
            proteger(visite, horloge)
            attendre(lambda: panne.fichiers.lire(panne.scene.acme).sessions[0].double_active)
        avant = [visite.get(chemin).status_code for chemin in chemins]
        assert 200 in avant
        panne.base.couper()
        pendant = [visite.get(chemin).status_code for chemin in chemins]

    # « /api/utilisateurs/roles » lit la base : permise, elle répond 503 au lieu de 200.
    assert pendant == [
        503 if code == 200 and "roles" in chemin else code
        for code, chemin in zip(avant, chemins, strict=True)
    ]


def test_un_droit_sensible_exige_toujours_la_double_authentification(panne: Panne) -> None:
    panne.scene.inscrire(role=ADMINISTRATEUR)
    with panne.connectee() as visite:
        panne.base.couper()

        assert visite.get("/api/session").json()["manque"] == "protection"
        assert genre(visite, "GET", "/api/stock") == (403, "kora:protection-necessaire")


def test_demarre_sans_base_d_apres_la_copie(panne: Panne) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        pass
    panne.base.couper()

    with panne.relancee(visite) as relancee:
        assert relancee.get("/api/session").json()["secours"]
        assert relancee.get("/api/stock").json() == "awa"
        # Le cookie d'« acme » n'ouvre rien chez « globex », qui n'a pas de copie.
        with panne.relancee(visite, "globex") as ailleurs:
            assert genre(ailleurs, "GET", "/api/stock") == (503, "about:blank")

        panne.base.retablir()
        attendre(lambda: not relancee.get("/api/session").json()["secours"])
        assert relancee.post("/api/stock").json() == "écrit"


def test_un_jeton_ne_sert_pas_chez_un_autre_client(panne: Panne) -> None:
    panne.scene.inscrire()
    panne.scene.inscrire("ali@exemple.ci", client=panne.scene.globex)
    with panne.connectee() as chez_acme:
        pass
    with panne.scene.ouvrir("globex") as chez_globex:
        connecter(chez_globex, "ali@exemple.ci")
        panne.attendre_la_copie(panne.scene.globex)
    panne.base.couper()

    with panne.relancee(chez_acme, "globex") as visite:
        assert genre(visite, "GET", "/api/stock") == (401, "kora:connexion-necessaire")
    with panne.relancee(chez_globex, "globex") as visite:
        assert visite.get("/api/stock").json() == "ali"


def abimer(panne: Panne, _: Horloge) -> None:
    """Change un octet de la copie.

    Args:
        panne: L'application.
        _: L'heure, inutile ici.
    """
    contenu = panne.fichier().read_bytes()
    panne.fichier().write_bytes(contenu[:-1] + bytes([contenu[-1] ^ 1]))


def effacer(panne: Panne, _: Horloge) -> None:
    """Efface la copie.

    Args:
        panne: L'application.
        _: L'heure, inutile ici.
    """
    panne.fichier().unlink()


def donner(panne: Panne, _: Horloge) -> None:
    """Remplace la copie par celle d'un autre client.

    Args:
        panne: L'application.
        _: L'heure, inutile ici.
    """
    copie = panne.fichiers.lire(panne.scene.acme)
    panne.fichiers.ecrire(replace(copie, client=panne.scene.globex, nom="globex"))
    panne.fichier(panne.scene.globex).replace(panne.fichier())


def vieillir(_: Panne, horloge: Horloge) -> None:
    """Laisse passer plus de 7 jours.

    Args:
        _: L'application, inutile ici.
        horloge: L'heure du test.
    """
    horloge.avancer(LIMITE + timedelta(seconds=1))


@pytest.mark.parametrize("geste", [abimer, effacer, donner, vieillir])
@pytest.mark.parametrize("relance", [False, True])
def test_une_mauvaise_copie_ne_laisse_entrer_personne(
    panne: Panne,
    horloge: Horloge,
    caplog: pytest.LogCaptureFixture,
    geste: Callable[[Panne, Horloge], None],
    relance: bool,
) -> None:
    panne.scene.inscrire()
    refus: list[tuple[int, str]] = []
    with panne.connectee() as visite:
        if not relance:
            panne.base.couper()
            geste(panne, horloge)
            refus = [genre(visite, "GET", "/api/stock"), genre(visite, "GET", "/api/session")]
            assert visite.get("/api/horaires").json() == "8 h"
    if relance:
        panne.base.couper()
        geste(panne, horloge)
        with panne.relancee(visite) as relancee:
            refus = [genre(relancee, "GET", "/api/stock"), genre(relancee, "GET", "/api/session")]
            assert relancee.get("/api/horaires").json() == "8 h"

    # « about:blank » : la page montre la panne sans mener à la connexion.
    assert refus == [(503, "about:blank")] * 2
    if geste is not effacer:
        assert caplog.text.count(f"du client {panne.scene.acme} refusée") == 1


def test_une_copie_trop_vieille_pendant_la_panne(
    panne: Panne, horloge: Horloge, caplog: pytest.LogCaptureFixture
) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        panne.base.couper()
        assert visite.get("/api/stock").status_code == 200

        # Huit heures sans activité : comme avec la base.
        horloge.avancer(timedelta(hours=7))
        assert visite.get("/api/stock").status_code == 200
        horloge.avancer(timedelta(hours=7))
        assert visite.get("/api/stock").status_code == 200
        horloge.avancer(timedelta(hours=8))
        assert visite.get("/api/stock").status_code == 401

        horloge.avancer(ALERTE)
        secours = panne.scene.api.state.secours
        secours.surveiller()
        secours.surveiller()
        assert caplog.text.count("plus de 24 heures") == 1
        horloge.avancer(timedelta(hours=24))
        secours.surveiller()
        assert caplog.text.count("plus de 24 heures") == 2

        horloge.avancer(LIMITE)
        for _ in range(3):
            assert genre(visite, "GET", "/api/stock") == (503, "about:blank")
        assert caplog.text.count("plus de 7 jours") == 1


def test_une_longue_panne_ne_deconnecte_pas_qui_travaille(panne: Panne, horloge: Horloge) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        panne.base.couper()
        for _ in range(3):
            assert visite.get("/api/stock").status_code == 200
            horloge.avancer(timedelta(hours=5))
        panne.base.retablir()
        attendre(lambda: visite.get("/api/etat").json()["base"] == "prete")

        assert visite.get("/api/stock").status_code == 200


def test_une_page_oubliee_ne_prolonge_rien_pendant_la_panne(panne: Panne, horloge: Horloge) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        panne.base.couper()
        assert visite.get("/api/stock").status_code == 200
        for attendu in (200, 401):
            horloge.avancer(timedelta(hours=5))
            assert visite.get("/api/stock", headers={"x-kora-seule": "1"}).status_code == attendu


def test_se_deconnecter_pendant_la_panne(panne: Panne) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        jeton = visite.cookies["__Host-session"]
        panne.base.couper()
        assert visite.delete("/api/session").status_code == 204
        assert "__Host-session" not in visite.cookies

        visite.cookies.set("__Host-session", jeton)
        assert visite.get("/api/stock").status_code == 401
        assert visite.delete("/api/session").status_code == 401

    # L'application redémarre pendant la panne : la copie s'en souvient.
    with panne.relancee(visite) as relancee:
        assert relancee.get("/api/stock").status_code == 401
    # Elle s'arrête, et la base revient avant elle.
    panne.base.retablir()
    with panne.relancee(visite) as relancee:
        assert relancee.get("/api/session").json() == {
            "manque": "connexion",
            "compte": None,
            "secours": False,
            "telephone": TELEPHONE,
        }
        attendre(lambda: panne.fichiers.clients() == [])


def test_une_deconnexion_se_reporte_avant_la_premiere_demande(panne: Panne) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        jeton = visite.cookies["__Host-session"]
        panne.base.couper()
        assert visite.delete("/api/session").status_code == 204
        visite.cookies.set("__Host-session", jeton)
        panne.base.retablir()

        codes: set[int] = set()

        def revenue() -> bool:
            """Présente l'ancien jeton sans arrêt jusqu'au retour de la base.

            Returns:
                Vrai quand la base répond de nouveau.
            """
            codes.add(visite.get("/api/stock").status_code)
            return visite.get("/api/etat").json()["base"] == "prete"

        attendre(revenue)
        codes.add(visite.get("/api/stock").status_code)
        assert codes == {401}


def test_toutes_les_connexions_occupees_n_est_pas_une_panne(
    panne: Panne, caplog: pytest.LogCaptureFixture
) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        base = panne.scene.api.state.base

        async def refuser(_: str) -> None:
            """Imite une attente trop longue, base prête.

            Args:
                _: Nom du client.

            Raises:
                BaseIndisponibleError: Toujours.
            """
            raise connexion.BaseIndisponibleError

        with pytest.MonkeyPatch.context() as change:
            change.setattr(base, "trouver_client", refuser)
            assert genre(visite, "GET", "/api/stock") == (503, "about:blank")
        assert visite.get("/api/stock").status_code == 200
    assert "la base manque" not in caplog.text


@pytest.mark.parametrize("pendant", [False, True])
def test_une_horloge_reculee_ne_rouvre_pas_une_session(
    panne: Panne, horloge: Horloge, pendant: bool
) -> None:
    panne.scene.inscrire()
    with panne.connectee() as visite:
        jeton = visite.cookies["__Host-session"]
        panne.base.couper()
        assert visite.delete("/api/session").status_code == 204
        visite.cookies.set("__Host-session", jeton)

    # La copie est alors « datée du futur » : elle ne sert plus, mais dit toujours ce qui
    # est à fermer.
    horloge.avancer(-timedelta(hours=1))
    if not pendant:
        panne.base.retablir()
    with panne.relancee(visite) as relancee:
        if pendant:
            assert genre(relancee, "GET", "/api/stock") == (503, "about:blank")
            panne.base.retablir()
            attendre(lambda: relancee.get("/api/etat").json()["base"] == "prete")
        assert relancee.get("/api/stock").status_code == 401


@pytest.mark.parametrize("geste", [abimer, vieillir])
def test_une_copie_inutile_est_effacee_au_retour(
    panne: Panne,
    horloge: Horloge,
    caplog: pytest.LogCaptureFixture,
    geste: Callable[[Panne, Horloge], None],
) -> None:
    panne.scene.inscrire()
    with panne.connectee():
        pass
    geste(panne, horloge)

    # Personne de ce client ne revient : son nom et son adresse ne restent pas pour autant.
    with panne.scene.ouvrir("globex", ajouter=ajouter):
        assert panne.fichiers.clients() == []
    assert caplog.text.count(f"du client {panne.scene.acme} effacée") == 1


def test_une_deconnexion_pendant_le_report_est_reportee(tmp_path: Path) -> None:
    fichiers = Fichiers(tmp_path, SECRET)
    premiere, seconde, client = UUID(int=1), UUID(int=2), UUID(int=3)
    fichiers.ecrire(Copie(client, "acme", heure.maintenant(), 0, (), (), (premiere,)))
    secours = Secours(Politiques(Catalogue()), fichiers)
    ordres: list[str] = []

    class Session:
        """Session de la base, qui note seulement ce qu'elle reçoit."""

        async def execute(self, ordre: sa.Delete) -> None:
            """Note les sessions à fermer.

            Args:
                ordre: Ordre SQL.
            """
            ordres.extend(str(v) for v in ordre.compile().params.values())

    @asynccontextmanager
    async def ouvrir(_: UUID) -> AsyncGenerator[AsyncSession]:
        """Ouvre la session, et déconnecte une seconde personne pendant ce temps.

        Args:
            _: Le client, inutile ici.

        Yields:
            La session.
        """
        yield cast("AsyncSession", Session())
        if len(ordres) == 1:
            servi = secours.du_client(client)
            assert servi is not None
            secours.fermer(servi, seconde)

    asyncio.run(secours.finir(ouvrir))

    assert str(seconde) in " ".join(ordres)
