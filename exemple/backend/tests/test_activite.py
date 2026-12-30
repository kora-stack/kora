"""Nom donné à chaque demande, pour la surveillance en direct."""

import time
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.activite import (
    DU_SOCLE,
    ENTETE_BASE,
    ENTETE_CLIENT,
    ENTETE_PAGE,
    ENTETE_ROUTE,
    titres_de_l_api,
    titres_des_pages,
)
from app.base import duree
from app.base.client import SessionDuClient
from app.comptes.acces import publique
from app.module import Module
from app.principal import assembler
from app.reglages import Reglages
from tests.donnees import SECRET, socle
from tests.scene import Scene


def ouvrir(front: Path, *, activite: bool = True) -> TestClient:
    """Ouvre une application qui a deux routes d'essai.

    Args:
        front: Front compilé.
        activite: Vrai si le wrapper attend le nom de chaque demande.

    Returns:
        Un navigateur simulé, qui reçoit une erreur 500 au lieu de l'exception.
    """
    reglages = Reglages(hote="127.0.0.1", port=1, secret=SECRET, front=front, activite=activite)
    api = socle(reglages)

    def servir(numero: int) -> int:
        """Rend son numéro, ou échoue avec zéro.

        Args:
            numero: Numéro de la consultation.

        Returns:
            Un quotient sans importance.
        """
        return 10 // numero

    for chemin in ("/api/consultations/{numero}", "/api/journal/essai/{numero}"):
        api.add_api_route(chemin, servir, dependencies=[publique()])
    return TestClient(assembler(api, reglages), raise_server_exceptions=False)


def vise(reponse: Response) -> tuple[str, str]:
    """Lit ce qu'une réponse dit au wrapper.

    Args:
        reponse: Réponse reçue.

    Returns:
        La route, puis le nom de la page.
    """
    entetes = reponse.headers
    return unquote(entetes.get(ENTETE_ROUTE, "")), unquote(entetes.get(ENTETE_PAGE, ""))


def test_nomme_les_demandes_de_l_api(front: Path) -> None:
    visite = ouvrir(front)

    assert vise(visite.get("/api/journal/essai/7")) == ("/api/journal/essai/{numero}", "Journal")
    # Une erreur garde son nom : c'est elle qu'on cherchera.
    panne = visite.get("/api/journal/essai/0")
    assert panne.status_code == 500
    assert vise(panne) == ("/api/journal/essai/{numero}", "Journal")
    # Une route ajoutée hors d'un module n'a pas de nom, mais se reconnaît.
    assert vise(visite.get("/api/consultations/7")) == ("/api/consultations/{numero}", "")


def test_nomme_les_pages_et_met_les_fichiers_a_part(front: Path) -> None:
    page = front / "exemple" / "index.html"
    page.write_text("<head><title>L&#x27;été &amp; nous</title></head>", encoding="utf-8")
    visite = ouvrir(front)

    assert vise(visite.get("/")) == ("/", "Accueil")
    assert vise(visite.get("/exemple/")) == ("/exemple", "L'été & nous")
    assert vise(visite.get("/_next/static/a1b2.js")) == ("fichier", "")


def test_dit_le_temps_passe_dans_la_base(scene: Scene) -> None:
    def ajouter(api: FastAPI) -> None:
        """Ajoute une route qui attend la base, et une autre qui s'en passe.

        Args:
            api: L'API.
        """

        async def attendre(session: SessionDuClient) -> None:
            """Fait attendre la base cinquante millisecondes, en deux fois.

            Args:
                session: Session de la base.
            """
            for _ in range(2):
                await session.execute(text("select pg_sleep(0.025)"))

        async def trop_attendre(session: SessionDuClient) -> None:
            """Fait arrêter une requête par PostgreSQL, au bout de cinquante millisecondes.

            Args:
                session: Session de la base.
            """
            await session.execute(text("set local statement_timeout = 50"))
            await session.execute(text("select pg_sleep(5)"))

        async def mal_finir(session: SessionDuClient) -> None:
            """Rend la validation du travail longue, comme un contrôle fait à la fin.

            Args:
                session: Session de la base.
            """

            def trainer(_: Session) -> None:
                """Prend cinquante millisecondes.

                Args:
                    _: La session.
                """
                time.sleep(0.05)

            event.listen(session.sync_session, "before_commit", trainer)
            await session.execute(text("select 1"))

        api.add_api_route("/api/essai/lente", attendre, dependencies=[publique()])
        api.add_api_route("/api/essai/arretee", trop_attendre, dependencies=[publique()])
        api.add_api_route("/api/essai/validation", mal_finir, dependencies=[publique()])
        api.add_api_route("/api/essai/seule", lambda: None, dependencies=[publique()])

    with scene.ouvrir(activite=True, ajouter=ajouter) as visite:
        lente = visite.get("/api/essai/lente")
        arretee = visite.get("/api/essai/arretee")
        validation = visite.get("/api/essai/validation")
        seule = visite.get("/api/essai/seule")

    assert arretee.status_code == 503
    for reponse in (lente, arretee, validation):
        assert 50 <= float(reponse.headers[ENTETE_BASE]) < 4000
    # Chaque demande compte la sienne, et pas celle d'avant.
    assert ENTETE_BASE not in seule.headers


def test_ne_compte_pas_deux_fois_une_requete() -> None:
    mesure = duree.compter()

    with duree.attendre():
        time.sleep(0.02)
        # La requête d'un bloc, mesurée de son côté.
        mesure.secondes += 0.02

    assert 0.02 <= mesure.secondes < 0.04


def test_ne_nomme_pas_ce_qu_il_ne_connait_pas(front: Path) -> None:
    visite = ouvrir(front)

    for adresse in ("/wp-login.php", "/api/inconnue", "/api"):
        reponse = visite.get(adresse)
        assert reponse.status_code == 404
        assert vise(reponse) == ("", "")
    # Refusée avant d'arriver à une route.
    refus = visite.post("/api/session", headers={"origin": "https://ailleurs.example"})
    assert refus.status_code == 403
    assert vise(refus) == ("", "")


def test_se_tait_si_le_wrapper_ne_demande_rien(front: Path) -> None:
    visite = ouvrir(front, activite=False)

    for adresse in ("/", "/api/journal/essai/7"):
        assert vise(visite.get(adresse)) == ("", "")


def test_chaque_route_du_socle_a_un_nom() -> None:
    api = socle(Reglages(hote="127.0.0.1", port=1, secret=SECRET))

    parties = {(route.path or "").split("/")[2] for route in iter_route_contexts(api.routes)}
    assert parties == set(DU_SOCLE), "complétez DU_SOCLE, dans app/activite.py"


def test_un_module_donne_son_titre() -> None:
    routeur = APIRouter(prefix="/api/seances")
    routeur.add_api_route("/{id}", lambda: None)

    titres = titres_de_l_api([Module("Séances", (), routeur)])

    assert titres["seances"] == "Séances"
    assert titres["journal"] == "Journal"


def test_une_page_sans_titre_garde_son_adresse(front: Path) -> None:
    (front / "exemple" / "index.html").write_text("<p>rien</p>", encoding="utf-8")

    assert titres_des_pages(front) == {"": "Accueil", "/exemple": "exemple"}


def test_nomme_le_client_que_la_base_connait(scene: Scene) -> None:
    with scene.ouvrir("acme", activite=True) as visite:
        assert visite.get("/api/session").headers[ENTETE_CLIENT] == "acme"
    # Un visiteur écrit le nom qu'il veut dans une adresse.
    with scene.ouvrir("koffi-konan", activite=True) as visite:
        reponse = visite.get("/api/session")
        assert reponse.status_code == 404
        assert ENTETE_CLIENT not in reponse.headers
