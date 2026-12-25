"""Copie de secours tenue à jour par l'application, sur un vrai PostgreSQL."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.base.connexion import Base
from app.comptes import gestion, sessions
from app.comptes.modeles import SessionOuverte
from app.droits.catalogue import Catalogue
from app.droits.modeles import ADMINISTRATEUR
from app.droits.politique import Politiques
from app.secours import tenue
from app.secours.copie import Copie, SessionCopiee
from app.secours.fichiers import Fichiers
from app.secours.tenue import Tenue
from tests.donnees import SECRET, Horloge, attendre, creer_role, executer
from tests.scene import EMAIL, MOT_DE_PASSE, Scene, connecter


@pytest.fixture
def fichiers(scene: Scene, tmp_path: Path) -> Fichiers:
    """Donne un dossier de données à l'application de la scène.

    Args:
        scene: L'application.
        tmp_path: Dossier temporaire du test.

    Returns:
        Le dossier où elle écrit ses copies.
    """
    scene.reglages = replace(scene.reglages, donnees=tmp_path / "donnees")
    return Fichiers(tmp_path / "donnees" / "secours", SECRET)


def personnes(fichiers: Fichiers, client: UUID) -> list[str]:
    """Lit qui est connecté, d'après la copie.

    Args:
        fichiers: Dossier des copies.
        client: Client à lire.

    Returns:
        Les adresses e-mail, triées. Vide sans copie.
    """
    if client not in fichiers.clients():
        return []
    return sorted(copiee.email for copiee in fichiers.lire(client).sessions)


def test_la_copie_suit_les_connexions(scene: Scene, fichiers: Fichiers) -> None:
    compte = scene.inscrire()
    scene.inscrire("ali@exemple.ci", client=scene.globex)

    with scene.ouvrir() as chez_acme:
        chez_acme.get("/api/session")
        assert fichiers.clients() == []
        connecter(chez_acme)
        attendre(lambda: personnes(fichiers, scene.acme) == [EMAIL])

        copie = fichiers.lire(scene.acme)
        assert (copie.client, copie.nom, copie.version) == (scene.acme, "acme", 0)
        assert copie.sessions[0].compte == compte.id
        assert not copie.sessions[0].double_active
        assert fichiers.clients() == [scene.acme]

        assert chez_acme.delete("/api/session").status_code == 204
        attendre(lambda: fichiers.clients() == [])


def test_chaque_client_a_la_sienne(scene: Scene, fichiers: Fichiers) -> None:
    scene.inscrire()
    scene.inscrire("ali@exemple.ci", client=scene.globex)

    with scene.ouvrir() as chez_acme:
        connecter(chez_acme)
        attendre(lambda: personnes(fichiers, scene.acme) == [EMAIL])
    with scene.ouvrir("globex") as chez_globex:
        connecter(chez_globex, "ali@exemple.ci")
        attendre(lambda: personnes(fichiers, scene.globex) == ["ali@exemple.ci"])

    assert personnes(fichiers, scene.acme) == [EMAIL]
    assert fichiers.lire(scene.globex).nom == "globex"


def test_l_arret_ecrit_ce_qui_attendait(
    scene: Scene, fichiers: Fichiers, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene.inscrire()
    # La tenue se repose après son premier tour : la connexion arrive pendant ce temps.
    monkeypatch.setattr(tenue, "_REPOS", 60)

    with scene.ouvrir() as visite:
        connecter(visite)
        assert personnes(fichiers, scene.acme) == []
    assert personnes(fichiers, scene.acme) == [EMAIL]


def test_sans_dossier_l_application_marche(scene: Scene, caplog: pytest.LogCaptureFixture) -> None:
    scene.inscrire()

    with scene.ouvrir() as visite:
        assert connecter(visite).status_code == 200

    assert "KORA_DONNEES n'est pas réglé" in caplog.text


def test_apres_une_mise_a_jour_une_simple_lecture_suffit(scene: Scene, fichiers: Fichiers) -> None:
    # Connectée avant que l'application sache faire une copie : elle ne se reconnecte pas.
    scene.inscrire()
    connecte(scene)
    assert fichiers.clients() == []

    with scene.ouvrir() as visite:
        visite.get("/api/session")
        # Bien avant le prochain tour, dans une minute.
        attendre(lambda: personnes(fichiers, scene.acme) == [EMAIL])


def tenir(scene: Scene, fichiers: Fichiers, *gestes: Callable[[Base, Tenue], object]) -> None:
    """Fait des gestes dans la base, avec un tour de la tenue après chacun.

    Args:
        scene: L'application, dont « acme » est suivi.
        fichiers: Dossier des copies.
        *gestes: Fonctions, asynchrones ou non, qui reçoivent la base et la tenue.
    """

    async def tout(base: Base) -> None:
        """Enchaîne les gestes et les tours.

        Args:
            base: La base ouverte.
        """
        suivie = Tenue(base, Politiques(Catalogue()), fichiers)
        suivie.suivre(scene.acme, "acme")
        await suivie.tour()
        for geste in gestes:
            rendu = geste(base, suivie)
            if hasattr(rendu, "__await__"):
                await rendu  # pyright: ignore[reportGeneralTypeIssues]
            await suivie.tour()

    scene.faire(tout)


def connecte(scene: Scene) -> None:
    """Connecte une personne chez « acme », sans copie de secours.

    Args:
        scene: L'application.
    """
    with scene.ouvrir(donnees=None) as visite:
        assert connecter(visite).status_code == 200


def test_une_commande_du_serveur_se_voit_au_tour_suivant(scene: Scene, fichiers: Fichiers) -> None:
    scene.inscrire()
    connecte(scene)
    vues: list[list[str]] = []

    async def depanner(base: Base, _: Tenue) -> None:
        """Fait comme « kora-wrapper compte depanner », hors de l'application.

        Args:
            base: La base ouverte.
            _: La tenue, inutile ici.
        """
        vues.append(personnes(fichiers, scene.acme))
        async with base.session(scene.acme) as session:
            await gestion.depanner(session, EMAIL)

    tenir(scene, fichiers, depanner)

    assert vues == [[EMAIL]]
    assert fichiers.clients() == []


def test_la_copie_porte_les_roles_du_client(scene: Scene, fichiers: Fichiers) -> None:
    scene.inscrire()
    connecte(scene)
    cles: list[str] = []

    async def ajouter(base: Base, _: Tenue) -> None:
        """Ajoute un rôle.

        Args:
            base: La base ouverte.
            _: La tenue, inutile ici.
        """
        # « stock.retire » : le code ne le connaît plus, la copie le garde quand même.
        cles.append(await creer_role(base, scene.acme, "Caisse", "comptes.gerer", "stock.retire"))

    tenir(scene, fichiers, ajouter)

    copie = fichiers.lire(scene.acme)
    assert copie.version == 1
    assert [(role.cle, role.nom) for role in copie.roles] == [(cles[0], "Caisse")]
    assert copie.roles[0].droits == {"comptes.gerer", "stock.retire"}


def test_n_ecrit_que_si_quelque_chose_change(
    scene: Scene, fichiers: Fichiers, horloge: Horloge
) -> None:
    scene.inscrire()
    connecte(scene)
    dates: list[Copie] = []

    def attente(duree: timedelta) -> Callable[[Base, Tenue], None]:
        """Prépare un geste qui laisse passer du temps.

        Args:
            duree: Temps à laisser passer.

        Returns:
            Le geste.
        """

        def passer(_: Base, __: Tenue) -> None:
            """Garde la copie en place, puis avance l'heure.

            Args:
                _: La base, inutile ici.
                __: La tenue, inutile ici.
            """
            dates.append(fichiers.lire(scene.acme))
            horloge.avancer(duree)

        return passer

    tenir(
        scene,
        fichiers,
        attente(timedelta(minutes=59)),
        attente(timedelta(minutes=1)),
        attente(timedelta(hours=7)),
    )

    assert dates[0] == dates[1]
    assert dates[2].ecrite_le - dates[0].ecrite_le == timedelta(hours=1)
    # Huit heures sans activité : plus personne n'est connecté.
    assert fichiers.clients() == []


def test_un_client_suspendu_perd_la_sienne(scene: Scene, fichiers: Fichiers) -> None:
    scene.inscrire()
    connecte(scene)

    def suspendre(_: Base, __: Tenue) -> None:
        """Suspend le client, comme un administrateur du serveur.

        Args:
            _: La base, inutile ici.
            __: La tenue, inutile ici.
        """
        assert fichiers.clients() == [scene.acme]
        executer(scene.adresses, "update kora.tenants set actif = false where identifiant = 'acme'")

    tenir(scene, fichiers, suspendre)

    assert fichiers.clients() == []


def test_un_disque_plein_ne_gene_personne(
    scene: Scene,
    fichiers: Fichiers,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scene.inscrire(role=ADMINISTRATEUR)
    connecte(scene)
    # Un second client, dont la copie s'écrit bien : le journal n'alterne pas.
    scene.inscrire("ali@exemple.ci", client=scene.globex)
    with scene.ouvrir("globex", donnees=None) as visite:
        connecter(visite, "ali@exemple.ci")
    caplog.set_level("INFO", logger="app")
    vraie = Fichiers.ecrire
    pleine = [True]

    def ecrire(dossier: Fichiers, copie: Copie) -> None:
        """Écrit la copie si le disque a de la place.

        Args:
            dossier: Dossier des copies.
            copie: La copie.

        Raises:
            OSError: Le disque est plein.
        """
        if pleine and copie.client == scene.acme:
            raise OSError("plus de place")
        vraie(dossier, copie)

    monkeypatch.setattr(Fichiers, "ecrire", ecrire)
    tenir(
        scene,
        fichiers,
        lambda _, suivie: suivie.suivre(scene.globex, "globex"),
        lambda _, __: None,
        lambda _, __: pleine.clear(),
    )

    assert caplog.text.count("plus de place") == 1
    assert caplog.text.count("de nouveau à jour") == 1
    assert personnes(fichiers, scene.acme) == [EMAIL]
    assert personnes(fichiers, scene.globex) == ["ali@exemple.ci"]
    assert MOT_DE_PASSE not in caplog.text


@pytest.mark.parametrize("ferme", [True, False])
def test_un_disque_plein_ne_rend_pas_un_acces_retire(
    scene: Scene,
    fichiers: Fichiers,
    horloge: Horloge,
    monkeypatch: pytest.MonkeyPatch,
    ferme: bool,
) -> None:
    compte = scene.inscrire()
    scene.inscrire("ali@exemple.ci")
    connecte(scene)
    with scene.ouvrir(donnees=None) as visite:
        connecter(visite, "ali@exemple.ci")

    async def changer(base: Base, _: Tenue) -> None:
        """Remplit le disque, puis ferme la session d'une personne ou laisse passer du temps.

        Args:
            base: La base ouverte.
            _: La tenue, inutile ici.
        """
        assert personnes(fichiers, scene.acme) == ["ali@exemple.ci", EMAIL]

        def refuser(*_: object) -> None:
            """Imite un disque plein.

            Args:
                *_: Ce que « Fichiers.ecrire » reçoit.

            Raises:
                OSError: Toujours.
            """
            raise OSError("plus de place")

        monkeypatch.setattr(Fichiers, "ecrire", refuser)
        horloge.avancer(timedelta(hours=2))
        if ferme:
            async with base.session(scene.acme) as session:
                await session.execute(
                    sa.delete(SessionOuverte).where(SessionOuverte.compte_id == compte.id)
                )

    tenir(scene, fichiers, changer)

    # Rien de retiré : l'ancienne copie dit encore vrai, et sert.
    assert fichiers.clients() == ([] if ferme else [scene.acme])


def test_l_arret_pendant_une_lecture_ecrit_quand_meme(
    scene: Scene, fichiers: Fichiers, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene.inscrire()
    connecte(scene)
    vraie = sessions.copier

    async def arreter(base: Base) -> None:
        """Arrête la tenue pendant qu'elle lit la base.

        Args:
            base: La base ouverte.
        """
        lit = asyncio.Event()

        async def copier(session: AsyncSession) -> tuple[SessionCopiee, ...]:
            """Ne finit pas la première lecture.

            Args:
                session: Session de la base.

            Returns:
                Les sessions, à partir de la deuxième lecture.
            """
            if not lit.is_set():
                lit.set()
                await asyncio.sleep(60)
            return await vraie(session)

        monkeypatch.setattr(sessions, "copier", copier)
        suivie = Tenue(base, Politiques(Catalogue()), fichiers)
        await suivie.demarrer()
        await asyncio.sleep(0)
        suivie.suivre(scene.acme, "acme")
        await asyncio.wait_for(lit.wait(), 5)
        await suivie.arreter()

    monkeypatch.setattr(tenue, "_REPOS", 0)
    scene.faire(arreter)

    assert personnes(fichiers, scene.acme) == [EMAIL]
