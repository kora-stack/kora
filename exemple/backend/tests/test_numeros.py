"""Numéros donnés tout seuls : la fiche 2026-0042 d'un garage, dans un vrai PostgreSQL."""

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from uuid import UUID, uuid7
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.orm import Mapped, mapped_column

from app import horloge
from app.base import corbeille
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.modeles import Jetable, Modele
from app.base.numeros import (
    COMPTEURS,
    avancer_la_suite,
    changer_le_modele,
    creer_les_compteurs,
    ne_plus_numeroter,
    numeroter,
    retirer_les_compteurs,
)
from app.base.renommage import renommer_une_colonne
from app.base.tables import (
    MIGRATION,
    ajouter_une_corbeille,
    creer_table_du_client,
    suivre_les_changements,
)
from app.comptes.acces import droit
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR
from app.forme import Forme
from app.module import Module
from tests.donnees import Adresses, Horloge, en_transaction, executer, jouer
from tests.scene import Scene, connecter

TABLE = "essai_fiches"
LIRE = "fiches.lire"
ADRESSE = "/api/fiches-de-test"
MODELE = "AAAA-0000"


class Fiche(Jetable, Modele):
    """Table d'exemple, créée par « creer_la_table ».

    Attributes:
        numero: Son numéro, que PostgreSQL donne.
        panne: Ce que dit le client du garage.
    """

    __tablename__ = TABLE

    numero: Mapped[str] = mapped_column(server_default=sa.FetchedValue())
    panne: Mapped[str]


class FicheSaisie(Forme):
    """Ce qu'une personne remplit."""

    panne: str


DROITS = (Droit(LIRE, "Voir les fiches", membre=True),)
routeur = APIRouter(prefix=ADRESSE)


@routeur.post("", dependencies=[droit(LIRE)])
async def ajouter(session: SessionDuClient, saisie: FicheSaisie) -> str:
    """Ajoute une fiche, sans penser à son numéro.

    Args:
        session: Session de la base.
        saisie: Ses champs.

    Returns:
        Son numéro.
    """
    ligne = Fiche(panne=saisie.panne)
    session.add(ligne)
    await session.flush()
    return ligne.numero


def creer_sans_numero() -> None:
    """Crée la table des fiches, qui n'ont pas encore de numéro."""
    creer_table_du_client(
        TABLE,
        sa.Column("panne", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    suivre_les_changements(TABLE)
    ajouter_une_corbeille(TABLE)


def ajouter_le_numero(modele: str = MODELE) -> Callable[[], None]:
    """Prépare la migration qui ajoute le numéro.

    Args:
        modele: Forme du numéro.

    Returns:
        Ce que la migration fait.
    """

    def faire() -> None:
        """Ajoute la colonne, et numérote ce qui existe."""
        op.add_column(TABLE, sa.Column("numero", sa.Text))
        numeroter(TABLE, "numero", modele)

    return faire


def retirer_le_numero() -> None:
    """Défait « ajouter_le_numero »."""
    ne_plus_numeroter(TABLE, "numero")
    op.drop_column(TABLE, "numero")


def dater_les_fiches() -> None:
    """Date les fiches de l'heure du test.

    PostgreSQL les date de la vraie, et la migration en tire l'année de leur numéro : sans ce geste,
    le résultat changerait avec l'année où le test tourne.
    """
    op.get_bind().execute(
        sa.text(f"update {TABLE} set ajoute_le = :heure"),  # noqa: S608
        {"heure": horloge.maintenant()},
    )


def oublier_les_modules() -> None:
    """Retire la suite de chaque module du projet : les compteurs ne partent qu'après elles."""
    suites = sa.text(
        "select format('drop trigger %I on %s', tgname, tgrelid::regclass) from pg_trigger"
        " where tgfoid = 'public.kora_numeroter'::regproc"
    )
    for retrait in op.get_bind().scalars(suites).all():
        op.execute(retrait)


def migrer(adresses: Adresses, *gestes: Callable[[], None]) -> None:
    """Joue une migration comme « app/migrations/env.py » : elle voit tous les clients.

    Args:
        adresses: Adresses de la base.
        *gestes: Ce que la migration fait.
    """

    def liberer() -> None:
        """Dispense le propriétaire de la séparation des clients."""
        for table in (TABLE, COMPTEURS):
            op.execute(f"alter table if exists {table} no force row level security")
        op.execute(f"select set_config('{MIGRATION}', 'oui', true)")

    def refermer() -> None:
        """La lui impose de nouveau."""
        for table in (TABLE, COMPTEURS):
            op.execute(f"alter table if exists {table} force row level security")

    jouer(adresses, liberer, *gestes, refermer)


@pytest.fixture
def garage(scene: Scene, horloge: Horloge) -> Scene:
    """Donne une application dont les fiches ont un numéro, le 12 mars 2026.

    Args:
        scene: L'application.
        horloge: L'heure du test.

    Returns:
        L'application.
    """
    horloge.heure = datetime(2026, 3, 12, 9, tzinfo=UTC)
    migrer(scene.adresses, creer_sans_numero, ajouter_le_numero())
    return scene


@pytest.fixture
def awa(garage: Scene) -> Iterator[TestClient]:
    """Connecte Awa, qui tient l'accueil du garage.

    Args:
        garage: L'application.

    Yields:
        Son navigateur.
    """
    garage.inscrire("awa@exemple.ci", role=ADMINISTRATEUR)
    modules = (Module("Fiches", DROITS, routeur),)
    with garage.ouvrir(modules=modules, developpement=True) as visite:
        connecter(visite, "awa@exemple.ci")
        yield visite


def poser(scene: Scene, combien: int = 1, client: UUID | None = None) -> list[str]:
    """Ajoute des fiches, d'un coup.

    Args:
        scene: L'application.
        combien: Combien.
        client: Chez qui. Chez « acme » si rien n'est dit.

    Returns:
        Leurs numéros.
    """

    async def faire(base: Base) -> list[str]:
        """Les ajoute.

        Args:
            base: La base.

        Returns:
            Leurs numéros.
        """
        async with base.session(client or scene.acme) as session:
            lignes = [Fiche(panne="Freins") for _ in range(combien)]
            for ligne in lignes:
                session.add(ligne)
                await session.flush()
            return [ligne.numero for ligne in lignes]

    return scene.faire(faire)


def test_les_numeros_se_suivent(garage: Scene) -> None:
    """Dans une transaction, puis dans la suivante."""
    assert poser(garage, 3) == ["2026-0001", "2026-0002", "2026-0003"]
    assert poser(garage) == ["2026-0004"]


def test_beaucoup_de_fiches_d_un_coup(garage: Scene) -> None:
    """Un import les envoie ensemble : chacune a le sien, et aucun ne manque."""

    async def faire(base: Base) -> list[str]:
        """Les ajoute en un seul ordre.

        Args:
            base: La base.

        Returns:
            Leurs numéros, dans l'ordre de l'ajout.
        """
        async with base.session(garage.acme) as session:
            lignes = [Fiche(panne="Freins") for _ in range(1200)]
            session.add_all(lignes)
            await session.flush()
            return [ligne.numero for ligne in lignes]

    assert garage.faire(faire) == [f"2026-{rang:04}" for rang in range(1, 1201)]


def test_huit_personnes_en_meme_temps(awa: TestClient) -> None:
    """Jamais deux fois le même numéro, et pas de trou."""
    with ThreadPoolExecutor(8) as fils:
        envois = [fils.submit(awa.post, ADRESSE, json={"panne": "Freins"}) for _ in range(24)]
        reponses = [envoi.result() for envoi in envois]
    assert {reponse.status_code for reponse in reponses} == {200}
    numeros = sorted(reponse.json() for reponse in reponses)
    assert numeros == [f"2026-{rang:04}" for rang in range(1, 25)]


def test_chaque_client_a_sa_suite(garage: Scene) -> None:
    """Le garage voisin commence aussi à 1."""
    poser(garage, 2)
    assert poser(garage, client=garage.globex) == ["2026-0001"]
    assert poser(garage) == ["2026-0003"]


def test_un_ajout_refuse_ne_consomme_rien(garage: Scene) -> None:
    """Le numéro part avec la transaction qui échoue."""

    async def echouer(base: Base) -> None:
        """Ajoute une fiche, puis renonce.

        Args:
            base: La base.
        """
        async with base.session(garage.acme) as session:
            session.add(Fiche(panne="Freins"))
            await session.flush()
            await session.rollback()

    garage.faire(echouer)
    assert poser(garage) == ["2026-0001"]


def test_la_suite_recommence_chaque_annee(
    garage: Scene, horloge: Horloge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """À minuit là où l'application sert, et non à Londres."""
    monkeypatch.setattr("app.horloge._lieu", ZoneInfo("Africa/Nairobi"))
    poser(garage, 2)
    horloge.heure = datetime(2026, 12, 31, 20, 59, tzinfo=UTC)
    assert poser(garage) == ["2026-0003"]
    horloge.heure = datetime(2026, 12, 31, 21, 1, tzinfo=UTC)
    assert poser(garage, 2) == ["2027-0001", "2027-0002"]


def test_sans_annee_la_suite_ne_recommence_jamais(scene: Scene, horloge: Horloge) -> None:
    """Un dossier de patient garde le même compteur toute la vie de la clinique."""
    horloge.heure = datetime(2026, 3, 12, 9, tzinfo=UTC)
    migrer(scene.adresses, creer_sans_numero, ajouter_le_numero("DOS-000"))
    assert poser(scene) == ["DOS-001"]
    horloge.heure = datetime(2027, 3, 12, 9, tzinfo=UTC)
    assert poser(scene) == ["DOS-002"]


def test_apres_le_dernier_un_chiffre_de_plus(garage: Scene) -> None:
    """9999 est suivi de 10000 : rien ne s'arrête."""
    poser(garage)
    executer(
        garage.adresses,
        f"select set_config('kora.tenant', '{garage.acme}', true)",
        f"update {COMPTEURS} set dernier = 9998",  # noqa: S608
    )
    assert poser(garage, 2) == ["2026-9999", "2026-10000"]


def test_un_numero_supprime_ne_sert_plus(garage: Scene) -> None:
    """Même le dernier. La fiche remise retrouve le sien."""

    async def supprimer_puis_remettre(base: Base) -> tuple[str, str]:
        """Supprime une fiche, en ajoute une autre, et remet la première.

        Args:
            base: La base.

        Returns:
            Le numéro de la nouvelle, puis celui de la fiche remise.
        """
        async with base.session(garage.acme) as session:
            premiere = Fiche(panne="Freins")
            session.add(premiere)
            await session.flush()
            assert await corbeille.jeter(session, Fiche, premiere.id, premiere.version)
            autre = Fiche(panne="Vidange")
            session.add(autre)
            await session.flush()
            remise = await corbeille.remettre(session, Fiche, premiere.id)
            assert remise
            return autre.numero, remise.numero

    assert garage.faire(supprimer_puis_remettre) == ("2026-0002", "2026-0001")


def test_personne_n_ecrit_un_numero(garage: Scene) -> None:
    """Ni à l'ajout, ni plus tard : la base garde le sien."""

    async def forcer(base: Base) -> list[str]:
        """Écrit un numéro de deux façons, et se dit une migration.

        Args:
            base: La base.

        Returns:
            Le numéro après l'ajout, puis après le changement.
        """
        async with base.session(garage.acme) as session:
            await session.execute(sa.text(f"select set_config('{MIGRATION}', 'oui', true)"))
            ligne = Fiche(panne="Freins", numero="2026-9999")
            session.add(ligne)
            await session.flush()
            lus = [await session.scalar(sa.select(Fiche.__table__.c.numero))]
            await session.execute(sa.update(Fiche).values(numero="2026-8888"))
            lus.append(await session.scalar(sa.select(Fiche.__table__.c.numero)))
            return [str(lu) for lu in lus]

    assert garage.faire(forcer) == ["2026-0001", "2026-0001"]


def test_un_module_qui_existe_recoit_ses_numeros(scene: Scene, horloge: Horloge) -> None:
    """Du plus ancien au plus récent, par année et par client, corbeille comprise."""
    horloge.heure = datetime(2027, 3, 12, 9, tzinfo=UTC)
    jours = [date(2026, 5, 2), date(2025, 7, 1), date(2026, 5, 1), None]
    fiche = (
        "insert into {} (tenant_id, id, panne, ajoute_le, supprime_le)"
        " values ('{}', '{}', '{}', {}, {})"
    )

    def inserer() -> None:
        """Ajoute les fiches d'avant, dans le désordre."""
        for client in (scene.acme, scene.globex):
            for rang, jour in enumerate(jours):
                ajoute = f"'{jour} 08:00+00'" if jour else "null"
                supprime = "now()" if rang == 2 else "null"
                op.execute(fiche.format(TABLE, client, uuid7(), rang, ajoute, supprime))

    migrer(scene.adresses, creer_sans_numero)
    migrer(scene.adresses, inserer)
    migrer(scene.adresses, ajouter_le_numero())
    lire = sa.text(f"select panne, numero from {TABLE} where tenant_id = :client order by panne")  # noqa: S608

    def relire(client: UUID) -> list[str]:
        """Lit les numéros d'un client.

        Args:
            client: Le client.

        Returns:
            Ses numéros, dans l'ordre de « jours ».
        """

        def faire(connexion: sa.Connection) -> list[str]:
            """Lit, corbeille ouverte.

            Args:
                connexion: Connexion du compte propriétaire.

            Returns:
                Les numéros.
            """
            for reglage, valeur in (("kora.tenant", str(client)), ("kora.corbeille", "ouverte")):
                connexion.execute(
                    sa.text("select set_config(:r, :v, true)"), {"r": reglage, "v": valeur}
                )
            return [ligne.numero for ligne in connexion.execute(lire, {"client": client})]

        return en_transaction(scene.adresses, faire)

    attendus = ["2026-0002", "2025-0001", "2026-0001", "2027-0001"]
    assert relire(scene.acme) == attendus
    assert relire(scene.globex) == attendus
    # La suite reprend après eux, et non à 1.
    assert poser(scene) == ["2027-0002"]
    horloge.heure = datetime(2026, 12, 1, 9, tzinfo=UTC)
    assert poser(scene) == ["2026-0003"]


def test_les_compteurs_et_un_numero_arrivent_ensemble(scene: Scene, horloge: Horloge) -> None:
    """Un projet mis à jour, puis complété avant d'être relancé : tout passe d'un seul coup."""
    horloge.heure = datetime(2026, 3, 12, 9, tzinfo=UTC)
    fiche = f"insert into {TABLE} (tenant_id, id, panne) values ('{scene.acme}', '{uuid7()}', 'x')"  # noqa: S608
    migrer(scene.adresses, oublier_les_modules, retirer_les_compteurs, creer_sans_numero)
    migrer(scene.adresses, lambda: op.execute(fiche))
    migrer(scene.adresses, creer_les_compteurs, ajouter_le_numero())
    assert poser(scene) == ["2026-0002"]


def test_la_migration_se_defait_et_se_refait(garage: Scene) -> None:
    """Rien ne reste de la suite, et les fiches retrouvent les mêmes numéros."""
    poser(garage, 2)
    migrer(garage.adresses, retirer_le_numero, dater_les_fiches)
    migrer(garage.adresses, ajouter_le_numero())
    assert poser(garage) == ["2026-0003"]


def test_une_colonne_renommee_garde_sa_suite(garage: Scene) -> None:
    """Sinon, la première fiche d'après reprendrait 2026-0001, et serait refusée."""
    poser(garage, 2)
    migrer(garage.adresses, lambda: renommer_une_colonne(TABLE, "numero", "reference"))
    migrer(garage.adresses, lambda: renommer_une_colonne(TABLE, "reference", "numero"))
    assert poser(garage) == ["2026-0003"]


def test_une_autre_forme_continue_la_suite(garage: Scene) -> None:
    """Les numéros déjà donnés restent : ils sont sur des papiers."""
    poser(garage, 2)
    migrer(garage.adresses, lambda: changer_le_modele(TABLE, "numero", "F-AAAA-000"))
    assert poser(garage) == ["F-2026-003"]
    migrer(garage.adresses, lambda: changer_le_modele(TABLE, "numero", MODELE))
    assert poser(garage) == ["2026-0004"]
    # Sans année, c'est une autre suite.
    migrer(garage.adresses, lambda: changer_le_modele(TABLE, "numero", "F-000"))
    assert poser(garage) == ["F-001"]


def test_une_migration_remet_un_numero_tel_quel(garage: Scene) -> None:
    """La remise d'un client et la reprise d'un ancien logiciel écrivent des numéros connus."""
    ligne = "insert into {} (tenant_id, id, panne, numero) values ('{}', '{}', 'Freins', {})"
    annees: list[str] = []
    lire_l_annee = sa.text("select to_char(now() at time zone 'UTC', 'FMYYYY')")
    migrer(
        garage.adresses,
        # Lue dans la même transaction : la nuit du 31 décembre, une seconde suffit à en changer.
        lambda: annees.append(op.get_bind().execute(lire_l_annee).scalar_one()),
        lambda: op.execute(ligne.format(TABLE, garage.acme, uuid7(), "'G-7'")),
        lambda: op.execute(ligne.format(TABLE, garage.acme, uuid7(), "null")),
    )
    lu = en_transaction(
        garage.adresses,
        lambda c: [
            c.execute(sa.text(f"select set_config('kora.tenant', '{garage.acme}', true)")),
            *c.scalars(sa.text(f"select numero from {TABLE} order by numero")),  # noqa: S608
        ][1:],
    )
    # Le jour n'est pas réglé dans une migration : c'est celui de la base.
    assert lu == [f"{annees[0]}-0001", "G-7"]


def ecrire(scene: Scene, *numeros: str) -> Callable[[], None]:
    """Prépare la migration qui reprend les fiches d'un ancien logiciel.

    Args:
        scene: L'application.
        *numeros: Le numéro de chaque fiche.

    Returns:
        Ce que la migration fait.
    """
    ligne = "insert into {} (tenant_id, id, panne, numero) values ('{}', '{}', 'Freins', '{}')"

    def faire() -> None:
        """Les ajoute."""
        for numero in numeros:
            op.execute(ligne.format(TABLE, scene.acme, uuid7(), numero))

    return faire


def test_une_colonne_deja_remplie_garde_ses_numeros(scene: Scene, horloge: Horloge) -> None:
    """Un garage tapait ses numéros à la main : Kora continue après le dernier."""
    horloge.heure = datetime(2026, 3, 12, 9, tzinfo=UTC)
    sans_numero = (
        f"insert into {TABLE} (tenant_id, id, panne) values ('{scene.acme}', '{uuid7()}', 'x')"  # noqa: S608
    )
    migrer(
        scene.adresses,
        creer_sans_numero,
        lambda: op.add_column(TABLE, sa.Column("numero", sa.Text)),
    )
    migrer(
        scene.adresses,
        ecrire(scene, "2026-0002", "2026-0041", "2025-0300", "G-7", "2026-7"),
        lambda: op.execute(sans_numero),
    )
    migrer(scene.adresses, lambda: numeroter(TABLE, "numero", MODELE))
    # 0042 est à la fiche qui n'en avait pas : elle n'a pas de date d'ajout, donc celle du jour.
    assert poser(scene) == ["2026-0043"]
    horloge.heure = datetime(2025, 12, 1, 9, tzinfo=UTC)
    assert poser(scene) == ["2025-0301"]


def test_des_numeros_repris_font_avancer_la_suite(garage: Scene) -> None:
    """Sans cela, chaque ajout redonnerait un numéro pris, et serait refusé pour toujours."""
    poser(garage)
    migrer(
        garage.adresses,
        ecrire(garage, "2026-0002", "2026-0120", "2024-0007"),
        lambda: avancer_la_suite(TABLE, "numero", MODELE),
    )
    assert poser(garage) == ["2026-0121"]
    # Elle n'avance que si c'est utile, et ne recule jamais.
    migrer(garage.adresses, lambda: avancer_la_suite(TABLE, "numero", MODELE))
    assert poser(garage) == ["2026-0122"]


@pytest.mark.parametrize(
    ("modele", "numero", "suivant"),
    [
        ("F-0000", "F-0041", "F-0042"),
        ("0000/AAAA", "0041/2026", "0042/2026"),
        ("AAAA.000", "2026.1041", "2026.1042"),
        ("Dossier n 00 #", "Dossier n 41 #", "Dossier n 42 #"),
    ],
)
def test_chaque_forme_se_relit(
    scene: Scene, horloge: Horloge, modele: str, numero: str, suivant: str
) -> None:
    horloge.heure = datetime(2026, 3, 12, 9, tzinfo=UTC)
    migrer(scene.adresses, creer_sans_numero, ajouter_le_numero(modele))
    migrer(
        scene.adresses,
        ecrire(scene, numero),
        lambda: avancer_la_suite(TABLE, "numero", modele),
    )
    assert poser(scene) == [suivant]


def test_un_ajout_qui_attend_son_numero_le_dit(
    garage: Scene, awa: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un gros import garde la suite jusqu'au bout : Awa apprend pourquoi elle attend."""
    monkeypatch.setattr("app.base.connexion.ATTENTE_ELEMENT", 1)

    async def importer(base: Base) -> int:
        """Ajoute une fiche sans finir, pendant qu'Awa en ajoute une.

        Args:
            base: La base.

        Returns:
            Le code de la réponse qu'elle reçoit.
        """
        async with base.session(garage.acme) as session:
            session.add(Fiche(panne="Freins"))
            await session.flush()
            reponse = await asyncio.to_thread(awa.post, ADRESSE, json={"panne": "Pneu"})
            assert "un gros fichier Excel" in reponse.json()["detail"]
            return reponse.status_code

    assert garage.faire(importer) == 503


def test_le_fuseau_a_un_nom() -> None:
    """PostgreSQL reçoit ce nom, et connaît les mêmes."""
    assert horloge.lieu() == "Africa/Abidjan"
