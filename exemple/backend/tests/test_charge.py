"""Les listes des modules du projet, pleines, avec plusieurs personnes à la fois."""

from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from threading import Barrier, BrokenBarrierError
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import FastAPI, Response

from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.corbeille import ouvrir_la_corbeille
from app.base.periodes import interdire_les_chevauchements
from app.base.tables import (
    ajouter_une_corbeille,
    limiter,
    rendre_unique,
    reserver,
    suivre_les_changements,
)
from app.comptes.acces import connecte
from app.droits.modeles import ADMINISTRATEUR
from app.modules.registre import MODULES
from tests import charge, conformite
from tests.attaques import CORBEILLE
from tests.charge import (
    NON_MESUREE,
    PEINE,
    Lecture,
    RemplissageError,
    lectures,
    recopier,
    regarder,
    remplir,
)
from tests.conformite import Operation, operations
from tests.donnees import Facture, creer_factures, executer, jouer
from tests.scene import Scene, connecter

RECHERCHE = {"name": "recherche", "in": "query", "schema": {"type": "string"}}


def test_les_listes_tiennent_la_charge(
    scene: Scene, record_property: Callable[[str, object], None]
) -> None:
    ajouts = {o.chemin for o in operations() if o.methode == "POST"}
    trouvees = lectures()
    scene.inscrire(role=ADMINISTRATEUR)
    with scene.ouvrir(modules=MODULES, developpement=True) as visite:
        connecter(visite)
        dites: set[str] = set()
        # Toutes d'abord : une page peut lire les données d'un autre module. Les corbeilles à la
        # fin : elles se remplissent de copies d'un élément de leur liste.
        for lecture in sorted(trouvees, key=lambda lecture: _corbeille(lecture)):
            chemin = lecture.operation.chemin
            if chemin in ajouts or _corbeille(lecture):
                try:
                    remplir(scene, visite, lecture.operation)
                except RemplissageError as erreur:
                    dites.add(chemin)
                    record_property(
                        NON_MESUREE, f"{lecture.module} : {chemin}, non remplie : {erreur}"
                    )
        for lecture in trouvees:
            for genre, phrase in regarder(visite, lecture, dite=lecture.operation.chemin in dites):
                record_property(genre, phrase)


def _corbeille(lecture: Lecture) -> bool:
    """Dit si une lecture est la corbeille d'un module.

    Args:
        lecture: La lecture.

    Returns:
        Vrai pour « /api/factures/corbeille ».
    """
    return lecture.operation.chemin.endswith(CORBEILLE)


async def ajouter(base: Base, client: UUID) -> UUID:
    """Ajoute une facture d'essai.

    Args:
        base: La base ouverte.
        client: Son client.

    Returns:
        Son identifiant.
    """
    async with base.session(client) as session:
        facture = Facture(numero="F-1", montant=Decimal("12.50"))
        session.add(facture)
        await session.flush()
        return facture.id


def test_un_element_est_recopie_sans_casser_ses_regles(scene: Scene) -> None:
    creer_factures(scene.adresses)

    async def compter(base: Base) -> list[tuple[int, int, Decimal]]:
        """Compte les factures de chaque client.

        Args:
            base: La base ouverte.

        Returns:
            Pour chacun : les factures, les numéros différents, le plus grand montant.
        """
        element = await ajouter(base, scene.acme)
        assert await recopier(base, scene.acme, element, nombre=30) == "factures_de_test"
        comptes: list[tuple[int, int, Decimal]] = []
        numero = Facture.numero
        for client in (scene.acme, scene.globex):
            async with base.session(client) as session:
                ligne = await session.execute(
                    sa.select(
                        sa.func.count(),
                        sa.func.count(numero.distinct()),
                        sa.func.coalesce(sa.func.max(Facture.montant), 0),
                    )
                )
                nombre, numeros, montant = ligne.one()
                comptes.append((nombre, numeros, montant))
        return comptes

    # Le numéro est unique : il change. Le montant ne l'est pas : il reste.
    assert scene.faire(compter) == [(31, 31, Decimal("12.50")), (0, 0, Decimal(0))]


def test_une_valeur_unique_sans_ses_majuscules_change_aussi(scene: Scene) -> None:
    creer_factures(scene.adresses)
    # Sa règle d'origine nomme la colonne : la nouvelle ne connaît que « lower(numero) ».
    sans = "alter table factures_de_test drop constraint factures_de_test_tenant_id_numero_key"
    executer(scene.adresses, sans)

    def migrer() -> None:
        """Rend le numéro unique, comme la migration d'un module."""
        suivre_les_changements("factures_de_test")
        ajouter_une_corbeille("factures_de_test")
        rendre_unique("factures_de_test", "numero")

    jouer(scene.adresses, migrer)

    async def remplir_les_deux(base: Base) -> None:
        """Remplit la liste, puis la corbeille, où une facture a le même numéro.

        Args:
            base: La base ouverte.
        """
        jetee = await ajouter(base, scene.acme)
        async with base.session(scene.acme) as session, ouvrir_la_corbeille(session):
            jeter = "update factures_de_test set supprime_le = now() where id = :id"
            await session.execute(sa.text(jeter), {"id": jetee})
        element = await ajouter(base, scene.acme)
        await recopier(base, scene.acme, element, nombre=5)
        assert await recopier(base, scene.acme, jetee, nombre=5, jetee=True) == "factures_de_test"

    scene.faire(remplir_les_deux)


def test_une_periode_se_recopie_sans_en_chevaucher_une_autre(scene: Scene) -> None:
    creer_factures(scene.adresses)

    def migrer() -> None:
        """Fait de chaque facture une location, comme la migration d'un module."""
        for colonne in ("lieu text", "debut timestamp", "fin timestamp"):
            op.execute(f"alter table factures_de_test add column {colonne}")
        suivre_les_changements("factures_de_test")
        ajouter_une_corbeille("factures_de_test")
        interdire_les_chevauchements("factures_de_test", "lieu", debut="debut", fin="fin")

    jouer(scene.adresses, migrer)

    async def remplir_la_liste(base: Base) -> None:
        """Recopie une location d'un jour, puis compte les jours différents.

        Args:
            base: La base ouverte.
        """
        element = await ajouter(base, scene.acme)
        louer = (
            "update factures_de_test set lieu = 'S', debut = '2027-03-12 08:00',"
            " fin = '2027-03-13 08:00' where id = :id"
        )
        async with base.session(scene.acme) as session:
            await session.execute(sa.text(louer), {"id": element})
        await recopier(base, scene.acme, element, nombre=30)
        async with base.session(scene.acme) as session:
            debuts = "select count(distinct debut) from factures_de_test where lieu = 'S'"
            assert await session.scalar(sa.text(debuts)) == 31

    scene.faire(remplir_la_liste)


def test_les_dates_d_un_element_avancent_ensemble(scene: Scene) -> None:
    """Un jour unique change d'une copie à l'autre, et le retour doit rester après lui."""
    creer_factures(scene.adresses)
    for ajout in (
        "add column jour date",
        "add column retour date",
        "add column depart time",
        "add column vu timestamptz",
        "add constraint retour_apres check (retour >= jour)",
    ):
        executer(scene.adresses, f"alter table factures_de_test {ajout}")
    jouer(
        scene.adresses,
        lambda: suivre_les_changements("factures_de_test"),
        lambda: ajouter_une_corbeille("factures_de_test"),
        lambda: rendre_unique("factures_de_test", "jour"),
    )

    async def remplir_la_liste(base: Base) -> None:
        """Recopie une tournée de deux jours, puis compare ses dates.

        Args:
            base: La base ouverte.
        """
        element = await ajouter(base, scene.acme)
        partir = (
            "update factures_de_test set jour = '2027-03-12', retour = '2027-03-14',"
            " depart = '23:30', vu = '2027-03-12 08:00+00' where id = :id"
        )
        async with base.session(scene.acme) as session:
            await session.execute(sa.text(partir), {"id": element})
        await recopier(base, scene.acme, element, nombre=2000)
        async with base.session(scene.acme) as session:
            vues = await session.execute(
                sa.text(
                    "select count(distinct jour), max(retour - jour), min(retour - jour),"
                    " count(distinct depart), count(distinct vu) from factures_de_test"
                )
            )
            assert tuple(vues.one()) == (2001, 2, 2, 1, 1)

    scene.faire(remplir_la_liste)


def test_un_element_se_recopie_meme_si_les_droits_se_limitent(scene: Scene) -> None:
    """Un module montre à chacun ses éléments, et en cache un champ : la copie voit tout."""
    creer_factures(scene.adresses)
    executer(scene.adresses, "alter table factures_de_test alter column montant drop not null")
    jouer(
        scene.adresses,
        lambda: suivre_les_changements("factures_de_test"),
        lambda: limiter(
            "factures_de_test",
            lire="factures.lire",
            modifier="factures.modifier",
            supprimer="factures.supprimer",
        ),
        lambda: reserver("factures_de_test", "montant", droit="factures.montant"),
    )
    scene.inscrire()
    element = scene.faire(lambda base: ajouter(base, scene.acme))
    assert scene.faire(lambda base: recopier(base, scene.acme, element, nombre=2)) == (
        "factures_de_test"
    )


def test_une_copie_refusee_dit_pourquoi(scene: Scene) -> None:
    creer_factures(scene.adresses)
    element = scene.faire(lambda base: ajouter(base, scene.acme))
    executer(scene.adresses, "alter table factures_de_test add check (numero = 'F-1')")
    with pytest.raises(RemplissageError, match=r"factures_de_test refuse la copie : .*check"):
        scene.faire(lambda base: recopier(base, scene.acme, element, nombre=2))
    with pytest.raises(RemplissageError, match="aucune table"):
        scene.faire(lambda base: recopier(base, scene.acme, scene.acme, nombre=2))


def test_un_champ_nomme_rang_se_recopie(scene: Scene) -> None:
    creer_factures(scene.adresses)
    executer(
        scene.adresses, "alter table factures_de_test add column rang bigint not null default 1"
    )
    element = scene.faire(lambda base: ajouter(base, scene.acme))
    assert scene.faire(lambda base: recopier(base, scene.acme, element, nombre=2)) == (
        "factures_de_test"
    )


def lecture(chemin: str, *parametres: dict[str, Any]) -> Lecture:
    """Décrit une lecture qui n'est dans aucun contrat.

    Args:
        chemin: Son adresse.
        *parametres: Ses paramètres, comme un contrat les écrit.

    Returns:
        La lecture.
    """
    return Lecture("Essai", Operation("x", "GET", chemin, {"parameters": list(parametres)}))


@pytest.mark.parametrize("obligatoire", [False, True])
def test_un_arbre_se_mesure_par_le_haut(scene: Scene, *, obligatoire: bool) -> None:
    """L'exemple d'un identifiant ne désigne personne : l'étage dessous serait vide."""

    def ouvrir_un_etage(sous: UUID | None = None) -> list[int]:
        """Rend un étage, vide sous un élément que personne ne connaît.

        Args:
            sous: L'élément ouvert.

        Returns:
            Des éléments.
        """
        return [] if sous else [1]

    sous = {"name": "sous", "in": "query", "schema": {"type": "string", "format": "uuid"}}
    scene.inscrire()
    with scene.ouvrir(
        ajouter=lambda api: api.add_api_route(
            "/api/etage", ouvrir_un_etage, dependencies=[connecte()]
        )
    ) as visite:
        connecter(visite)
        dites = list(regarder(visite, lecture("/api/etage", sous | {"required": obligatoire})))
    # Obligatoire, il reste : la liste est vide, et cela se dit.
    assert [(genre, "vide" in phrase) for genre, phrase in dites] == (
        [(NON_MESUREE, True)] if obligatoire else []
    )


def test_une_liste_lente_est_nommee(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    scene.inscrire()
    ouverte = lecture("/api/essai", RECHERCHE)
    with scene.ouvrir() as visite:
        genre, phrase = next(iter(regarder(visite, ouverte)))
        assert (genre, "non mesurée" in phrase) == (NON_MESUREE, True)
        connecter(visite)
        # La vitesse du poste qui joue ce test ne compte pas.
        monkeypatch.setattr(charge, "LIMITE", float("inf"))
        assert list(regarder(visite, ouverte)) == []
        monkeypatch.setattr(charge, "LIMITE", 0.0)
        dites = list(regarder(visite, ouverte))
    debut = "Essai : /api/essai"
    assert [(genre, phrase.partition("répond en")[0]) for genre, phrase in dites] == [
        (PEINE, f"{debut}, "),
        (PEINE, f"{debut}, en cherchant dans « recherche », "),
    ]


@pytest.mark.parametrize(
    ("durees", "dites"),
    [((1.1, 0.2), []), ((1.4, 1.2), ["1,2 s"]), ((0.2,), [])],
)
def test_une_liste_n_est_lente_que_si_elle_l_est_deux_fois(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, durees: tuple[float, ...], dites: list[str]
) -> None:
    """Un poste occupé un instant ne fait pas refuser une liste rapide.

    Args:
        scene: L'application.
        monkeypatch: De quoi donner les durées.
        durees: Ce que chaque mesure trouve. Une mesure de trop fait échouer le test.
        dites: Les durées annoncées.
    """
    mesures = iter(durees)

    def mesurer(*_: object) -> tuple[float, Counter[int]]:
        """Donne la mesure suivante.

        Args:
            *_: Le navigateur et la demande, sans effet ici.

        Returns:
            Sa durée, et aucun refus.
        """
        return next(mesures), Counter()

    monkeypatch.setattr(charge, "mesurer", mesurer)
    scene.inscrire()
    with scene.ouvrir() as visite:
        connecter(visite)
        phrases = [phrase for _, phrase in regarder(visite, lecture("/api/essai"))]
    assert len(phrases) == len(dites)
    assert all(dite in phrase for dite, phrase in zip(dites, phrases, strict=True))
    assert next(mesures, None) is None


def test_le_travail_demande_a_la_base_se_compte(scene: Scene) -> None:
    async def bavarde(session: SessionDuClient) -> str:
        """Fait une requête par ligne.

        Args:
            session: Session de la base.

        Returns:
            Rien d'utile.
        """
        for _ in range(50):
            await session.execute(sa.text("select 1"))
        return "fini"

    async def gourmande(session: SessionDuClient) -> str:
        """Lit toutes les lignes pour les compter elle-même.

        Args:
            session: Session de la base.

        Returns:
            Rien d'utile.
        """
        await session.execute(sa.text("select * from generate_series(1, 5000)"))
        return "fini"

    async def fichier(session: SessionDuClient) -> Response:
        """Rend toutes les lignes dans un fichier : les lire toutes est normal.

        Args:
            session: Session de la base.

        Returns:
            Le fichier.
        """
        await gourmande(session)
        return Response("fini", media_type="text/csv")

    def ajouter_les_routes(api: FastAPI) -> None:
        """Branche les trois routes.

        Args:
            api: L'API.
        """
        for route in (bavarde, gourmande, fichier):
            api.add_api_route(f"/api/{route.__name__}", route, dependencies=[connecte()])

    scene.inscrire()
    with scene.ouvrir(ajouter=ajouter_les_routes) as visite:
        connecter(visite)
        for nom, attendu in (("bavarde", "requêtes"), ("gourmande", "lit 5"), ("fichier", "")):
            dites = [phrase for _, phrase in regarder(visite, lecture(f"/api/{nom}"))]
            assert len(dites) == bool(attendu), dites
            assert attendu in "".join(dites)


def test_une_liste_qui_refuse_quand_elle_est_demandee_est_nommee(scene: Scene) -> None:
    ensemble = Barrier(2, timeout=0.2)

    def fragile(reponse: Response) -> list[int]:
        """Répond, sauf à deux personnes en même temps.

        Args:
            reponse: La réponse, pour changer son code.

        Returns:
            Des éléments.
        """
        try:
            ensemble.wait()
        except BrokenBarrierError:
            ensemble.reset()
        else:
            reponse.status_code = 503
        return [1]

    scene.inscrire()
    with scene.ouvrir(
        ajouter=lambda api: api.add_api_route("/api/fragile", fragile, dependencies=[connecte()])
    ) as visite:
        connecter(visite)
        ((genre, phrase),) = regarder(visite, lecture("/api/fragile"))
    assert genre == PEINE
    assert "refuse" in phrase
    assert "503" in phrase


def test_une_liste_restee_vide_est_nommee_une_fois(scene: Scene) -> None:
    scene.inscrire()
    vide = lecture("/api/vide")
    with scene.ouvrir(
        ajouter=lambda api: api.add_api_route(
            "/api/vide", lambda: {"total": 0, "elements": []}, dependencies=[connecte()]
        )
    ) as visite:
        connecter(visite)
        ((genre, phrase),) = regarder(visite, vide)
        assert list(regarder(visite, vide, dite=True)) == []
    assert (genre, "vide" in phrase) == (NON_MESUREE, True)


def test_une_recherche_se_trouve_meme_par_un_renvoi(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    cherchees: list[str] = []

    def chercher(nom: str = "") -> list[int]:
        """Retient ce qui est cherché.

        Args:
            nom: Le texte cherché.

        Returns:
            Des éléments.
        """
        cherchees.append(nom)
        return [1]

    scene.inscrire()
    recherche = {"name": "nom", "in": "query", "schema": {"$ref": "#/components/schemas/Nom"}}
    morceaux = {
        "parameters": {"Recherche": recherche},
        "schemas": {"Nom": {"type": ["string", "null"], "maxLength": 5}},
    }
    contrats = {**conformite.lire_les_contrats(), "x": {"components": morceaux}}
    monkeypatch.setattr(conformite, "lire_les_contrats", lambda: contrats)
    renvoi = lecture("/api/noms", {"$ref": "#/components/parameters/Recherche"})
    with scene.ouvrir(
        ajouter=lambda api: api.add_api_route("/api/noms", chercher, dependencies=[connecte()])
    ) as visite:
        connecter(visite)
        assert list(regarder(visite, renvoi)) == []
    assert {len(nom) for nom in cherchees if nom != "a"} == {5}
