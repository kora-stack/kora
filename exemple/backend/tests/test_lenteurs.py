"""Ce que l'application note d'une page lente, et du mode détaillé."""

import asyncio
import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from sqlalchemy import bindparam, text

from app import carnet as module
from app import erreurs, horloge, lenteurs
from app.base import duree
from app.base.client import SessionDuClient
from app.base.connexion import BaseIndisponibleError
from app.carnet import Carnet
from app.comptes.acces import publique
from app.lenteurs import sans_valeurs
from app.reglages import RACINE
from tests.donnees import Horloge
from tests.scene import Scene
from tests.test_carnet import NOM, SECRETS, de_sorte, lire, tout

DOSSIER = module.DOSSIER


def allumer(donnees: Path, reste: timedelta = timedelta(minutes=30)) -> None:
    """Allume le mode détaillé, comme le fait le wrapper.

    Args:
        donnees: Dossier de l'application.
        reste: Temps avant qu'il s'éteigne.
    """
    fin = horloge.maintenant() + reste
    (donnees / module.DETAIL).write_text(json.dumps({"jusqu_a": fin.isoformat()}), encoding="utf-8")


def regarder(carnet: Carnet) -> None:
    """Fait relire au carnet le fichier du mode détaillé, sans attendre son tour.

    Args:
        carnet: Le carnet.
    """
    carnet.veiller()
    carnet.vider()


def des_essais(donnees: Path) -> list[dict[str, Any]]:
    """Lit les notes des pages ajoutées par ces tests.

    Args:
        donnees: Dossier de l'application.

    Returns:
        Les notes des adresses « /api/essai/… ».
    """
    notes = de_sorte(donnees / DOSSIER, "demande")
    return [note for note in notes if note["http.route"].startswith("/api/essai/")]


# --- Les secrets, d'abord ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "propre"),
    [
        ("select 1", "select ?"),
        ("select * from t where nom = 'Awa'", "select * from t where nom = ?"),
        ("where nom = 'Awa l''aînée' and age > 12", "where nom = ? and age > ?"),
        ("where nom = E'Awa\\' Koné' and b", "where nom = ? and b"),
        ("where nom like'Awa\\' and b = 'Koné'", "where nom like? and b = ?"),
        ("where nom = U&'\\0041wa' or x = N'Awa'", "where nom = ? or x = ?"),
        ("select $$Awa 'Koné$$, $corps$Awa $$ Koné$corps$", "select ?, ?"),
        ("select a -- pour Awa\nfrom t", "select a from t"),
        ("select a /* Awa /* Koné */ encore */ from t", "select a from t"),
        ("where nom = 'Awa Koné", "where nom = ?"),
        ("where nom = $corps$Awa", "where nom = ?"),
        ("select a /* Awa", "select a ?"),
        ('select sum(x) as "Awa Koné", "order" from t', 'select sum(x) as "?", "order" from t'),
        ('select "Awa', 'select "?"'),
        (
            "where a = 1.5e3 or b = .5 or c = 0xFF or d = 1_000",
            "where a = ? or b = ? or c = ? or d = ?",
        ),
        ("select t2.nom_3 from t2 limit $1::INTEGER", "select t2.nom_3 from t2 limit ?"),
        ("where id in ($1::UUID, $2::UUID, $3::UUID)", "where id in (?)"),
        ("where le in ($1::TIMESTAMP WITH TIME ZONE, $2::VARCHAR(20))", "where le in (?)"),
        ("values ($1, 'Awa'), ($2, 'Koné'), ($3, 'X')", "values (?)"),
        ("select a = any (array[1, 2, 3])", "select a = any (array[?])"),
        ("select   a\n\tfrom  t", "select a from t"),
        # Un texte repris à la ligne garde les règles de son début.
        ("select E'a'\n'l\\'eau Awa Koné', b", "select ?, b"),
        ("select E'a' -- x\n  -- y\n 'l\\'eau Awa' \r\n 'l\\'air Koné' from t", "select ? from t"),
        ("select E'a' 'Awa'", "select ? ?"),
        ("select 1E'l\\'eau Awa', 1e-5", "select ?, ?"),
        ("select E'a'\n'l\\'eau Awa", "select ?"),
        # Un commentaire finit aussi sur un retour chariot.
        ("select 1 -- x\r where nom = 'Awa\nKoné' and b", "select ? where nom = ? and b"),
    ],
)
def test_une_recherche_perd_toutes_ses_valeurs(sql: str, propre: str) -> None:
    assert sans_valeurs(sql) == propre


def test_une_recherche_sans_fin_est_raccourcie_sans_rien_montrer() -> None:
    liste = ", ".join(f"'{NOM} {n}'" for n in range(100_000))
    depart = time.perf_counter()

    propre = sans_valeurs("where nom in (" + liste + ")")

    assert propre.startswith("where nom in (?")
    assert not any(secret in propre for secret in SECRETS)
    assert len(sans_valeurs("select " + "colonne, " * 5000)) <= lenteurs.LONGUEUR
    # Rien ne fait chercher sans fin.
    for piege in ("E'" + "\\'" * 5000, "E'a'" + " -- b" * 2500, "E'a'" + "\n -- b" * 2000):
        assert "b" not in sans_valeurs(piege)
    assert time.perf_counter() - depart < 1


@pytest.mark.parametrize("detail", [False, True])
def test_aucune_valeur_cherchee_n_entre_dans_le_carnet(
    scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, detail: bool
) -> None:
    def ajouter(api: FastAPI) -> None:
        """Ajoute une page lente qui cherche un nom de toutes les façons.

        Args:
            api: L'API.
        """

        async def chercher(patient: str, demande: Request, session: SessionDuClient) -> None:
            """Cherche ce nom par une valeur liée, puis écrit dans le texte.

            Args:
                patient: Le nom, dans l'adresse.
                demande: La demande, pour le jeton de sa recherche.
                session: Session de la base.
            """
            jeton = demande.query_params["jeton"]
            await session.execute(text("select 1 where :nom = 'x'"), {"nom": patient})
            await session.execute(text(f"select '{NOM}', E'{NOM}\\'', $${NOM}$$ -- {NOM} {jeton}"))
            await session.execute(text(f"select 'x' as \"{NOM}\" /* {NOM} */"))
            liste = text("select 1 where 'x' in :noms").bindparams(
                bindparam("noms", expanding=True)
            )
            await session.execute(liste, {"noms": [f"{NOM} {n}" for n in range(1000)]})

        api.add_api_route("/api/essai/{patient}", chercher, dependencies=[publique()])

    if detail:
        allumer(tmp_path)
    else:
        monkeypatch.setattr(erreurs, "LENTE", 0)
    with scene.ouvrir(ajouter=ajouter, donnees=tmp_path) as visite:
        regarder(scene.api.state.carnet)
        reponse = visite.get(f"/api/essai/{NOM}?jeton={SECRETS[-1]}")
        scene.api.state.carnet.vider()

    assert reponse.status_code == 200
    [note] = des_essais(tmp_path)
    textes = [recherche["db.query.text"] for recherche in note["recherches"]]
    assert "select ? where ? in (?)" in textes, "tout n'est pas noté : ce test ne prouverait rien"
    assert 'select ? as "?"' in textes
    assert bool(note.get("detail")) is detail
    for secret in SECRETS:
        assert secret not in tout(tmp_path / DOSSIER)


# --- Une page lente ---------------------------------------------------------------------------


def page_de_l_hotel(api: FastAPI) -> None:
    """Ajoute une page qui lit chaque chambre une par une.

    Args:
        api: L'API.
    """

    async def chambres(session: SessionDuClient) -> None:
        """Fait douze fois la même recherche, puis une lente.

        Args:
            session: Session de la base.
        """
        for numero in range(12):
            await session.execute(text("select :n + 1"), {"n": numero})
        await session.execute(text("select pg_sleep(0.05)"))

    async def vide() -> None:
        """Ne fait rien."""

    api.add_api_route("/api/essai/chambres", chambres, dependencies=[publique()])
    api.add_api_route("/api/essai/vide", vide, dependencies=[publique()])


def test_une_page_lente_dit_ses_recherches_et_leur_ligne(
    scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(erreurs, "LENTE", 0.05)
    with scene.ouvrir(ajouter=page_de_l_hotel, donnees=tmp_path) as visite:
        visite.get("/api/essai/chambres")
        visite.get("/api/essai/vide")
        scene.api.state.carnet.vider()

    [note] = des_essais(tmp_path)
    assert note["http.route"] == "/api/essai/chambres"
    assert note["http.response.status_code"] == 200
    assert note["client"] == "acme"
    assert "reference" not in note
    assert note["duree_ms"] >= note["base_ms"] >= 50
    lourde = note["recherches"][0]
    assert lourde["db.query.text"] == "select pg_sleep(?)"
    assert lourde["fois"] == 1
    [repetee] = [r for r in note["recherches"] if r["db.query.text"] == "select ? + ?"]
    assert repetee["fois"] == 12
    assert 0 < repetee["max_ms"] <= repetee["ms"]
    assert repetee["code.file.path"] == "backend/tests/test_lenteurs.py"
    assert repetee["code.function.name"] == "chambres"
    assert note["recherches_faites"] >= 13
    # Celles de Kora mènent au socle, jamais à un « middleware », par où passe chaque demande.
    endroits = {r["code.file.path"] for r in note["recherches"] if "code.file.path" in r}
    assert "backend/app/erreurs.py" not in endroits


def test_l_attente_du_visiteur_ne_compte_pas(tmp_path: Path) -> None:
    carnet = Carnet(tmp_path / DOSSIER)

    async def application(scope: Any, receive: Any, send: Any) -> None:  # noqa: ANN401
        """Lit un gros fichier, puis répond en deux morceaux.

        Args:
            scope: La demande.
            receive: La suite de la demande.
            send: L'envoi de la réponse.
        """
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"x", "more_body": False})
        # Après la réponse, plus personne n'attend.
        await asyncio.sleep(0.3)
        duree.suivre(scope).ajouter("select 'après'", 10)

    async def jouer(pause: float) -> None:
        """Joue une demande dont le visiteur est lent.

        Args:
            pause: Secondes prises par chaque morceau.
        """
        morceaux = iter([True, True, False])

        async def receive() -> dict[str, Any]:
            """Rend un morceau du fichier envoyé, après une pause.

            Returns:
                Le morceau.
            """
            await asyncio.sleep(pause)
            return {"type": "http.request", "body": b"x", "more_body": next(morceaux)}

        async def send(_: object) -> None:
            """Reçoit un morceau de réponse, lentement.

            Args:
                _: Le morceau.
            """
            await asyncio.sleep(pause)

        scope: dict[str, Any] = {
            "type": "http",
            "method": "POST",
            "path": "/api/x",
            "route": type("Route", (), {"path": "/api/x"})(),
            "app": FastAPI(),
        }
        await erreurs.ErreursInternes(application, reglages=None, carnet=carnet)(  # pyright: ignore[reportArgumentType]
            scope, receive, send
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(erreurs, "LENTE", 0.2)
        asyncio.run(jouer(0.1))
    carnet.vider()

    assert de_sorte(tmp_path / DOSSIER, "demande") == []

    # Le même, quand c'est l'application qui tarde : il est noté, sans ce qui suit la réponse.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(erreurs, "LENTE", 0)
        asyncio.run(jouer(0))
    carnet.vider()

    [note] = de_sorte(tmp_path / DOSSIER, "demande")
    assert (note["base_ms"], note["recherches_faites"]) == (0, 0)


def test_une_base_arretee_n_est_pas_une_lenteur(
    scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ajouter(api: FastAPI) -> None:
        """Ajoute une page qui trouve la base arrêtée.

        Args:
            api: L'API.
        """

        async def sans_base() -> None:
            """Trouve la base arrêtée.

            Raises:
                BaseIndisponibleError: Toujours.
            """
            raise BaseIndisponibleError

        api.add_api_route("/api/essai/sans-base", sans_base, dependencies=[publique()])

    monkeypatch.setattr(erreurs, "LENTE", 0)
    with scene.ouvrir(ajouter=ajouter, donnees=tmp_path) as visite:
        reponse = visite.get("/api/essai/sans-base")
        visite.get("/api/inconnue")
        scene.api.state.carnet.vider()

    assert reponse.status_code == 503
    assert not [
        n
        for n in de_sorte(tmp_path / DOSSIER, "demande")
        if n["http.route"] in ("", "/api/essai/sans-base")
    ]


def test_une_erreur_lente_donne_aussi_ses_recherches(
    scene: Scene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ajouter(api: FastAPI) -> None:
        """Ajoute une page qui cherche, puis échoue.

        Args:
            api: L'API.
        """

        async def rater(session: SessionDuClient) -> None:
            """Cherche, puis échoue.

            Args:
                session: Session de la base.

            Raises:
                LookupError: Toujours.
            """
            await session.execute(text("select 7"))
            raise LookupError(NOM)

        api.add_api_route("/api/essai/rater", rater, dependencies=[publique()])

    monkeypatch.setattr(erreurs, "LENTE", 0)
    with scene.ouvrir(ajouter=ajouter, donnees=tmp_path) as visite:
        reponse = visite.get("/api/essai/rater")
        scene.api.state.carnet.vider()

    [note] = [n for n in de_sorte(tmp_path / DOSSIER, "demande") if "reference" in n]
    assert note["reference"] == reponse.json()["reference"]
    assert "select ?" in [r["db.query.text"] for r in note["recherches"]]


# --- Ce qui est gardé d'une demande -----------------------------------------------------------


def test_vingt_recherches_au_plus_les_plus_lourdes_d_abord() -> None:
    mesure = duree.Mesure()
    for numero in range(300):
        mesure.ajouter(f"select c{numero}", numero / 1000)

    dit = lenteurs.raconter_les_recherches(mesure, RACINE)

    assert len(mesure.recherches) <= 2 * duree.TEXTES
    assert dit["recherches_faites"] == 300
    # Les dernières venues ne sont pas oubliées.
    assert dit["recherches"][0]["db.query.text"] == "select c299"
    assert len(dit["recherches"]) == lenteurs.GARDEES
    durees = [recherche["ms"] for recherche in dit["recherches"]]
    assert durees == sorted(durees, reverse=True)


def test_une_valeur_ecrite_dans_le_texte_ne_cache_pas_la_repetition() -> None:
    mesure = duree.Mesure()
    for numero in range(1500):
        sql = f"select a from t where id = {numero} and nom = '{NOM} {numero}'"  # noqa: S608
        mesure.ajouter(sql, 0.001)

    dit = lenteurs.raconter_les_recherches(mesure, RACINE)

    assert len(mesure.recherches) <= 2 * duree.TEXTES
    [recherche] = dit["recherches"]
    assert recherche["db.query.text"] == "select a from t where id = ? and nom = ?"
    assert (recherche["fois"], recherche["ms"]) == (1500, 1500)


def test_beaucoup_de_longues_recherches_ne_retiennent_pas_les_autres_visiteurs() -> None:
    mesure = duree.Mesure()
    for numero in range(400):
        mesure.ajouter(f"select c{numero}, " + "'x', " * 2000, 0.001)

    depart = time.perf_counter()
    dit = lenteurs.raconter_les_recherches(mesure, RACINE)

    assert dit["recherches_faites"] == 400
    assert time.perf_counter() - depart < 0.5


def test_ce_qui_suit_la_reponse_ne_compte_pas() -> None:
    mesure = duree.compter()
    mesure.ajouter("select a", 0.1)
    mesure.arreter()
    mesure.ajouter("select b", 10)
    with duree.attendre():
        time.sleep(0.01)

    assert (mesure.secondes, mesure.faites, list(mesure.recherches)) == (0.1, 1, ["select a"])


def test_les_memes_recherches_se_reunissent_une_fois_nettoyees() -> None:
    mesure = duree.Mesure()
    mesure.ajouter("select a where id in ($1, $2)", 0.1)
    mesure.ajouter("select a where id in ($1, $2, $3)", 0.3)
    mesure.ajouter("select a where id in ($1, $2, $3)", 0.1)

    dit = lenteurs.raconter_les_recherches(mesure, RACINE)

    [recherche] = dit["recherches"]
    assert recherche["db.query.text"] == "select a where id in (?)"
    assert (recherche["fois"], recherche["ms"], recherche["max_ms"]) == (3, 500, 300)


# --- Le mode détaillé -------------------------------------------------------------------------


def test_le_mode_detaille_note_chaque_demande_puis_s_eteint_seul(
    scene: Scene, tmp_path: Path, horloge: Horloge
) -> None:
    def notees() -> list[str]:
        """Compte les demandes notées en détail.

        Returns:
            Leurs routes.
        """
        scene.api.state.carnet.vider()
        return [n["http.route"] for n in lire(tmp_path / DOSSIER) if n.get("detail")]

    allumer(tmp_path)
    with scene.ouvrir(ajouter=page_de_l_hotel, donnees=tmp_path) as visite:
        regarder(scene.api.state.carnet)
        visite.get("/api/essai/vide")
        visite.get("/api/inconnue")
        assert notees() == ["/api/essai/vide"]

        horloge.avancer(timedelta(minutes=31))
        visite.get("/api/essai/vide")
        assert len(notees()) == 1


@pytest.mark.parametrize("developpement", [True, False])
def test_avec_kora_dev_chaque_demande_est_notee_sans_saisie(
    scene: Scene, tmp_path: Path, developpement: bool
) -> None:
    with scene.ouvrir(
        ajouter=page_de_l_hotel, donnees=tmp_path, developpement=developpement
    ) as visite:
        visite.get("/api/essai/vide", params={"recherche": NOM})
        scene.api.state.carnet.vider()

    notees = [n["http.route"] for n in des_essais(tmp_path)]
    assert notees == (["/api/essai/vide"] if developpement else [])
    assert NOM not in tout(tmp_path / DOSSIER)


@pytest.mark.parametrize(
    "contenu",
    [
        "",
        "{",
        "[]",
        '{"jusqu_a": 12}',
        '{"jusqu_a": "2999-01-01T00:00:00+00:00"}',
        '{"jusqu_a": "2026-01-01T00:00:00"}',
        '{"jusqu_a": "2000-01-01T00:00:00+00:00"}',
        '{"jusqu_a": "0001-01-01T00:00:00+00:00"}',
        '{"jusqu_a": "9999-12-31T23:59:59+00:00"}',
    ],
)
def test_un_fichier_faux_n_allume_rien(tmp_path: Path, contenu: str) -> None:
    (tmp_path / module.DETAIL).write_text(contenu, encoding="utf-8")
    carnet = Carnet(tmp_path / DOSSIER)
    regarder(carnet)

    assert not carnet.detaille


def test_le_mode_detaille_s_eteint_a_la_main(tmp_path: Path) -> None:
    allumer(tmp_path)
    carnet = Carnet(tmp_path / DOSSIER)
    regarder(carnet)
    assert carnet.detaille

    (tmp_path / module.DETAIL).unlink()
    regarder(carnet)
    assert not carnet.detaille


def test_le_mode_detaille_laisse_la_place_aux_erreurs(tmp_path: Path) -> None:
    allumer(tmp_path)
    carnet = Carnet(tmp_path / DOSSIER, par_jour=4000, par_detail=1000)
    regarder(carnet)
    for numero in range(50):
        carnet.detailler({"sorte": "demande", "http.route": f"/api/{numero}"})
    carnet.vider()
    for _ in range(5):
        carnet.noter({"sorte": "demande", "reference": "K7F3M2QX"})
    carnet.arreter()

    notes = lire(tmp_path / DOSSIER)
    assert 1 <= len([n for n in notes if n.get("detail")]) < 50
    assert len([n for n in notes if "reference" in n]) == 5
    assert not [n for n in notes if n["sorte"] == "perdues"], "rien d'attendu n'est perdu"


def test_avec_kora_dev_un_carnet_plein_repart_des_dernieres_demandes(tmp_path: Path) -> None:
    carnet = Carnet(tmp_path / DOSSIER, par_detail=1000, toujours=True)
    for numero in range(50):
        carnet.detailler({"sorte": "demande", "http.route": f"/api/{numero}"})
        carnet.vider()
    carnet.arreter()

    routes = [n["http.route"] for n in lire(tmp_path / DOSSIER) if n.get("detail")]
    assert routes[-1] == "/api/49", "la carte en direct s'éteindrait"
    assert len(routes) < 50, "le fichier grandirait toute la journée"
