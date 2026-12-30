"""Les exemples de « kora demo » (outils/demo.py) : ajoutés par l'API, puis retirés."""

import asyncio
import json
from collections.abc import Callable, Coroutine
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from threading import Event
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic import op
from fastapi import APIRouter
from sqlalchemy.orm import Mapped

from app.base.boucles import interdire_les_boucles
from app.base.client import SessionDuClient
from app.base.connexion import Base
from app.base.corbeille import jeter
from app.base.modeles import Jetable, Modele
from app.base.tables import (
    ajouter_une_corbeille,
    creer_table_du_client,
    relier,
    suivre_les_changements,
)
from app.base.verrous import VERROUILLE
from app.comptes.acces import droit
from app.comptes.modeles import SessionOuverte
from app.droits.catalogue import Droit
from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from app.forme import Forme
from app.module import Module
from app.modules import registre
from app.projet import CLIENT_PAR_DEFAUT
from app.saisie import SaisieRefuseeError
from outils.demo import ESSAIS, Carnet, DemandeRefuseeError, executer, lire_les_modules
from tests.donnees import Adresses, creer_compte, jouer, ouverte
from tests.donnees import executer as executer_sql

CLIENTS, FACTURES, SALARIES = "essai_clients", "essai_factures", "essai_salaries"
REFUSES: set[str] = set()
"""Fins de numéro que le module des factures refuse. « tous » les refuse tous, « faute » s'arrête
sur une faute du code."""

ARTICLES: list[dict[str, Any]] = []
"""Lignes reçues par le module des factures, qui ne les enregistre pas."""


class ClientDEssai(Jetable, Modele):
    """Un client.

    Attributes:
        nom: Son nom.
    """

    __tablename__ = CLIENTS

    nom: Mapped[str]


class FactureDEssai(Jetable, Modele):
    """Une facture.

    Attributes:
        numero: Son numéro.
        client: Le client qu'elle désigne.
        statut: Un des codes de « Statut ».
        montant: Son montant.
    """

    __tablename__ = FACTURES

    numero: Mapped[str]
    client: Mapped[UUID]
    statut: Mapped[str]
    montant: Mapped[Decimal]


class SalarieDEssai(Jetable, Modele):
    """Un salarié, qui en désigne un autre.

    Attributes:
        nom: Son nom.
        responsable: Celui dont il dépend.
    """

    __tablename__ = SALARIES

    nom: Mapped[str]
    responsable: Mapped[UUID | None]


class Statut(StrEnum):
    """Codes admis par le contrat."""

    brouillon = "brouillon"
    reglee = "reglee"


class ClientSaisi(Forme):
    """Un client, à remplir."""

    nom: str


class SalarieSaisi(Forme):
    """Un salarié, à remplir."""

    nom: str
    responsable: UUID | None = None


class ArticleSaisi(Forme):
    """Une ligne d'une facture, à remplir."""

    id: UUID | None
    produit: str
    genre: Statut
    payeur: UUID


class FactureSaisie(Forme):
    """Une facture, à remplir."""

    numero: str
    client: UUID
    statut: Statut
    montant: Decimal
    articles: list[ArticleSaisi]


class Ajoute(Forme):
    """Ce que l'API rend d'un élément."""

    id: UUID


class Liste(Forme):
    """Une page de liste."""

    elements: list[Ajoute]


FICHES: dict[str, Any] = {
    "essai_factures": {
        "titre": "Factures",
        "identifiant": "essai-factures",
        "element": "une facture",
        "champs": [
            {"libelle": "Numéro", "nom": "numero", "type": "texte"},
            {"libelle": "Client", "nom": "client", "type": "lien", "precision": "essai-clients"},
            {
                "libelle": "Statut",
                "nom": "statut",
                "type": "choix",
                "precision": "Brouillon,Réglée",
            },
            {"libelle": "Montant", "nom": "montant", "type": "argent"},
        ],
        "lignes": [
            {
                "titre": "Articles",
                "identifiant": "articles",
                "element": "un article",
                "une_fois": "payeur",
                "champs": [
                    {"libelle": "Produit", "nom": "produit", "type": "texte"},
                    {"libelle": "Genre", "nom": "genre", "type": "choix", "precision": "A,B"},
                    {
                        "libelle": "Payeur",
                        "nom": "payeur",
                        "type": "lien",
                        "precision": "essai-clients",
                    },
                ],
            }
        ],
    },
    "essai_clients": {
        "titre": "Clients",
        "identifiant": "essai-clients",
        "element": "un client",
        "champs": [{"libelle": "Nom", "nom": "nom", "type": "texte"}],
    },
    "fait_main": None,
}

RELIE_A_SOI: dict[str, Any] = {
    "titre": "Salariés",
    "identifiant": "essai-salaries",
    "element": "un salarié",
    "champs": [
        {"libelle": "Nom", "nom": "nom", "type": "texte"},
        {
            "libelle": "Responsable",
            "nom": "responsable",
            "type": "lien",
            "precision": "essai-salaries",
            "facultatif": True,
        },
    ],
}
"""Un module dont chaque élément en désigne un autre du même module."""


def module(
    titre: str, table: type[ClientDEssai | FactureDEssai | SalarieDEssai], saisie: type[Forme]
) -> Module:
    """Fait un module, avec une liste et de quoi ajouter.

    Args:
        titre: Son titre.
        table: Sa table.
        saisie: Ce qu'il demande.

    Returns:
        Le module.
    """
    nom = table.__tablename__.replace("_", "-")
    routeur = APIRouter(prefix=f"/api/{nom}")

    @routeur.get("", dependencies=[droit(f"{nom}.lire")])
    async def lister(session: SessionDuClient, nombre: int) -> Liste:
        """Liste les derniers éléments.

        Args:
            session: Session de la base.
            nombre: Combien en rendre.

        Returns:
            Leurs identifiants.
        """
        lus = await session.scalars(sa.select(table.id).order_by(table.id.desc()).limit(nombre))
        return Liste(elements=[Ajoute(id=lu) for lu in lus])

    async def ajouter(session: SessionDuClient, recue: Forme) -> Ajoute:
        """Ajoute un élément, sauf si le test veut le voir refusé.

        Args:
            session: Session de la base.
            recue: Ses champs.

        Returns:
            Son identifiant.

        Raises:
            SaisieRefuseeError: Son numéro est dans REFUSES, ou deux articles ont le même payeur.
            RuntimeError: REFUSES contient « faute ».
        """
        champs = recue.model_dump()
        articles = champs.pop("articles", ())
        # Comme la vraie API, pour un lien que « une_fois » nomme.
        payeurs = [article["payeur"] for article in articles]
        if len(set(payeurs)) < len(payeurs):
            raise SaisieRefuseeError({"articles": "Déjà choisi plus haut."})
        ARTICLES.extend(articles)
        if "numero" in champs and REFUSES & {"tous", champs["numero"][-3:]}:
            raise SaisieRefuseeError({"montant": "Le montant dépasse le plafond."})
        if "numero" in champs and "faute" in REFUSES:
            raise RuntimeError("une faute dans metier.py")
        ligne = table(**champs)
        session.add(ligne)
        await session.flush()
        return Ajoute(id=ligne.id)

    ajouter.__annotations__["recue"] = saisie
    routeur.add_api_route(
        "", ajouter, methods=["POST"], status_code=201, dependencies=[droit(f"{nom}.lire")]
    )
    return Module(titre, (Droit(f"{nom}.lire", f"Voir {titre}"),), routeur)


def creer_les_tables() -> None:
    """Crée les deux tables, comme les migrations de deux modules."""
    creer_table_du_client(
        CLIENTS,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    creer_table_du_client(
        FACTURES,
        sa.Column("numero", sa.Text, nullable=False),
        sa.Column("client", sa.Uuid, nullable=False),
        sa.Column("statut", sa.Text, nullable=False),
        sa.Column("montant", sa.Numeric(14, 2), nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    relier(FACTURES, "client", CLIENTS)
    for table in (CLIENTS, FACTURES):
        suivre_les_changements(table)
        ajouter_une_corbeille(table)


@pytest.fixture
def projet(base_a_jour: Adresses, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Donne un projet de deux modules, et d'un troisième sans description.

    Args:
        base_a_jour: Sa base.
        tmp_path: Son dossier.
        monkeypatch: Branche les modules.

    Returns:
        Le dossier du projet.
    """
    jouer(base_a_jour, creer_les_tables)
    monkeypatch.setattr(
        registre,
        "MODULES",
        (
            module("Factures", FactureDEssai, FactureSaisie),
            module("Clients", ClientDEssai, ClientSaisi),
        ),
    )
    for nom, fiche in FICHES.items():
        dossier = tmp_path / "backend" / "app" / "modules" / nom
        dossier.mkdir(parents=True)
        (dossier / "__init__.py").touch()
        if fiche:
            (dossier / "module.json").write_text(json.dumps(fiche), "utf-8")
    return tmp_path


async def inscrire(base: Base, role: str = ADMINISTRATEUR) -> UUID:
    """Inscrit Awa chez le client de « kora dev ».

    Args:
        base: La base ouverte.
        role: Son rôle.

    Returns:
        Ce client.
    """
    client = await base.trouver_client(CLIENT_PAR_DEFAUT)
    assert client
    await creer_compte(base, client, "awa@exemple.ci", role=role, mot_de_passe="empreinte")
    return client


async def ajouter(
    base: Base, client: UUID, ligne: ClientDEssai | FactureDEssai | SalarieDEssai
) -> UUID:
    """Ajoute une ligne, comme une vraie saisie.

    Args:
        base: La base ouverte.
        client: Son client.
        ligne: La ligne.

    Returns:
        Son identifiant.
    """
    async with base.session(client) as session:
        session.add(ligne)
        await session.flush()
        return ligne.id


async def lire[Ligne: Modele](base: Base, client: UUID, table: type[Ligne]) -> list[Ligne]:
    """Lit une table.

    Args:
        base: La base ouverte.
        client: Le client.
        table: La table.

    Returns:
        Ses lignes, sans celles de la corbeille.
    """
    async with base.session(client) as session:
        return list(await session.scalars(sa.select(table)))


def dans_la_base[T](adresses: Adresses, travail: Callable[[Base], Coroutine[Any, Any, T]]) -> T:
    """Fait un travail dans la base, avec le compte de l'application.

    La commande, elle, ouvre sa propre boucle : ces essais ne peuvent pas être asynchrones.

    Args:
        adresses: Les adresses de la base.
        travail: Fonction asynchrone qui reçoit la base.

    Returns:
        Ce que le travail rend.
    """

    async def dedans() -> T:
        """Ouvre la base et fait le travail.

        Returns:
            Ce que le travail rend.
        """
        async with ouverte(adresses.application) as base:
            return await travail(base)

    return asyncio.run(dedans())


def demander(projet: Path, adresses: Adresses, *arguments: str) -> list[dict[str, Any]]:
    """Lance la commande.

    Args:
        projet: Dossier du projet.
        adresses: Sa base.
        *arguments: Ses arguments.

    Returns:
        Ce qui a été fait de chaque module.
    """
    reponse = executer(arguments, adresses.application, projet)
    assert reponse["sans_description"] == ["fait_main"]
    modules: Any = reponse["modules"]
    return modules


def fait(module: str, ajoutes: int = 0, presents: int = 0, raison: str = "") -> dict[str, Any]:
    """Écrit ce que « remplir » devrait rendre d'un module.

    Args:
        module: Son titre.
        ajoutes: Combien d'éléments ajoutés.
        presents: Combien y étaient.
        raison: Pourquoi il en manque.

    Returns:
        Ce compte rendu.
    """
    return {"module": module, "ajoutes": ajoutes, "presents": presents, "raison": raison}


def efface(
    module: str, retires: int = 0, gardes: int = 0, raison: str = "", *, tenus: int = 0
) -> dict[str, Any]:
    """Écrit ce que « effacer » devrait rendre d'un module.

    Args:
        module: Son titre.
        retires: Combien d'exemples retirés.
        gardes: Combien d'exemples gardés, parce qu'un autre élément les désigne.
        raison: Pourquoi rien n'a été fait.
        tenus: Combien d'exemples gardés, parce qu'ils sont envoyés ou validés.

    Returns:
        Ce compte rendu.
    """
    return {
        "module": module,
        "retires": retires,
        "gardes": gardes,
        "tenus": tenus,
        "raison": raison,
    }


def test_les_modules_viennent_apres_ceux_qu_ils_designent(projet: Path) -> None:
    modules, sans_description = lire_les_modules(projet)
    assert [module.titre for module in modules] == ["Clients", "Factures"]
    assert sans_description == ["fait_main"]


def test_remplir_puis_effacer(projet: Path, base_a_jour: Adresses) -> None:
    ARTICLES.clear()
    client = dans_la_base(base_a_jour, inscrire)
    a_moi = dans_la_base(base_a_jour, lambda b: ajouter(b, client, ClientDEssai(nom="À moi")))

    assert demander(projet, base_a_jour, "remplir", "--nombre", "5") == [
        fait("Clients", 5),
        fait("Factures", 5),
    ]
    factures = dans_la_base(base_a_jour, lambda b: lire(b, client, FactureDEssai))
    assert {f.numero[-3:] for f in factures} == {"001", "002", "003", "004", "005"}
    assert {f.statut for f in factures} <= set(Statut)
    # Aucune ne s'accroche à un vrai client, et chacune a un auteur.
    assert a_moi not in {f.client for f in factures}
    assert len(ARTICLES) >= 5
    assert {article["payeur"] for article in ARTICLES} <= {
        c.id for c in dans_la_base(base_a_jour, lambda b: lire(b, client, ClientDEssai))
    } - {a_moi}
    assert None not in {f.ajoute_par for f in factures}
    # La session de la commande ne reste pas dans « Mon compte ».
    assert dans_la_base(base_a_jour, lambda b: lire(b, client, SessionOuverte)) == []

    # Une seconde fois, il n'en manque pas.
    assert demander(projet, base_a_jour, "remplir", "--nombre", "5") == [
        fait("Clients", presents=5),
        fait("Factures", presents=5),
    ]
    # Une vraie facture désigne un exemple : il reste, et la commande le dit.
    vraie = FactureDEssai(
        numero="F-VRAIE", client=factures[0].client, statut="reglee", montant=Decimal(1)
    )
    dans_la_base(base_a_jour, lambda b: ajouter(b, client, vraie))
    assert demander(projet, base_a_jour, "effacer") == [
        efface("Factures", 5),
        efface("Clients", 4, 1),
    ]
    restent = dans_la_base(base_a_jour, lambda b: lire(b, client, FactureDEssai))
    assert [f.numero for f in restent] == ["F-VRAIE"]
    clients = {c.id for c in dans_la_base(base_a_jour, lambda b: lire(b, client, ClientDEssai))}
    assert clients == {a_moi, factures[0].client}

    # L'exemple gardé n'empêche pas de remplir à nouveau, ni de tout retirer ensuite.
    assert demander(projet, base_a_jour, "remplir", "--nombre", "3") == [
        fait("Clients", 2, 1),
        fait("Factures", 3),
    ]
    assert demander(projet, base_a_jour, "effacer") == [
        efface("Factures", 3),
        efface("Clients", 2, 1),
    ]


def test_un_exemple_modifie_ou_jete_part_aussi(projet: Path, base_a_jour: Adresses) -> None:
    client = dans_la_base(base_a_jour, inscrire)
    demander(projet, base_a_jour, "remplir", "--nombre", "2", "--module", "essai-clients")

    async def changer(base: Base) -> None:
        """Renomme un exemple, et met l'autre à la corbeille.

        Args:
            base: La base ouverte.
        """
        async with base.session(client) as session:
            un, deux = await session.scalars(sa.select(ClientDEssai))
            un.nom = "Renommé"
            await session.flush()
            await jeter(session, ClientDEssai, deux.id, deux.version)

    dans_la_base(base_a_jour, changer)
    seulement = ("--nombre", "2", "--module", "essai-clients")
    assert demander(projet, base_a_jour, "remplir", *seulement) == [fait("Clients", presents=2)]
    assert demander(projet, base_a_jour, "effacer") == [efface("Clients", 2)]
    assert demander(projet, base_a_jour, "effacer") == []


def creer_la_table_des_salaries() -> None:
    """Crée une table reliée à elle-même, comme la migration de son module."""
    creer_table_du_client(
        SALARIES,
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("responsable", sa.Uuid),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    relier(SALARIES, "responsable", SALARIES)
    suivre_les_changements(SALARIES)
    ajouter_une_corbeille(SALARIES)
    interdire_les_boucles(SALARIES, "responsable")


def test_un_module_relie_a_lui_meme_se_remplit_et_se_vide(
    projet: Path, base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    jouer(base_a_jour, creer_la_table_des_salaries)
    salaries = module("Salariés", SalarieDEssai, SalarieSaisi)
    monkeypatch.setattr(registre, "MODULES", (*registre.MODULES, salaries))
    dossier = projet / "backend" / "app" / "modules" / SALARIES
    dossier.mkdir()
    (dossier / "__init__.py").touch()
    (dossier / "module.json").write_text(json.dumps(RELIE_A_SOI), "utf-8")
    client = dans_la_base(base_a_jour, inscrire)
    a_moi = dans_la_base(base_a_jour, lambda b: ajouter(b, client, SalarieDEssai(nom="À moi")))

    seulement = ("--nombre", "8", "--module", "essai-salaries")
    assert demander(projet, base_a_jour, "remplir", *seulement) == [fait("Salariés", 8)]
    lus = dans_la_base(base_a_jour, lambda b: lire(b, client, SalarieDEssai))
    exemples = {ligne.id for ligne in lus} - {a_moi}
    chefs = {ligne.responsable for ligne in lus} - {None}
    # Des exemples entre eux : aucun ne s'accroche au vrai salarié.
    assert chefs
    assert chefs <= exemples

    async def retourner(base: Base) -> None:
        """Met le premier exemple sous le dernier : l'ordre des ajouts ne suffit plus.

        Args:
            base: La base ouverte.
        """
        async with base.session(client) as session:
            ranges = sa.select(SalarieDEssai).where(SalarieDEssai.id != a_moi)
            premier, *autres = await session.scalars(ranges.order_by(SalarieDEssai.id))
            for ligne in autres:
                ligne.responsable = None
            await session.flush()
            premier.responsable = autres[-1].id

    dans_la_base(base_a_jour, retourner)
    assert demander(projet, base_a_jour, "effacer") == [efface("Salariés", 8)]
    restent = dans_la_base(base_a_jour, lambda b: lire(b, client, SalarieDEssai))
    assert [ligne.nom for ligne in restent] == ["À moi"]


def test_un_exemple_valide_reste(projet: Path, base_a_jour: Adresses) -> None:
    dans_la_base(base_a_jour, inscrire)
    demander(projet, base_a_jour, "remplir", "--nombre", "3")

    def verrouiller() -> None:
        """Tient une facture, comme le fait son circuit de validation une fois validée."""
        op.execute(f"""
            create function tenir() returns trigger language plpgsql as $$ begin
                raise exception 'validée' using errcode = '{VERROUILLE}', detail = 'validee';
            end $$
        """)
        op.execute(f"""
            create trigger tenir before delete on {FACTURES}
            for each row when (old.numero like '%002') execute function tenir()
        """)

    jouer(base_a_jour, verrouiller)
    # Le client qu'elle désigne reste avec elle. Les autres partent.
    assert demander(projet, base_a_jour, "effacer") == [
        efface("Factures", 2, tenus=1),
        efface("Clients", 2, 1),
    ]


def test_un_refus_du_module_est_dit(
    projet: Path, base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    dans_la_base(base_a_jour, inscrire)
    # Les deux premiers numéros sont pris : les exemples en reçoivent d'autres.
    monkeypatch.setitem(globals(), "REFUSES", {"001", "002"})
    assert demander(projet, base_a_jour, "remplir", "--nombre", "3") == [
        fait("Clients", 3),
        fait("Factures", 3),
    ]
    demander(projet, base_a_jour, "effacer")
    monkeypatch.setitem(globals(), "REFUSES", {"tous"})
    assert demander(projet, base_a_jour, "remplir", "--nombre", "3") == [
        fait("Clients", 3),
        fait("Factures", raison="« Montant » : Le montant dépasse le plafond."),
    ]
    monkeypatch.setitem(globals(), "REFUSES", {"faute"})
    clients, factures = demander(projet, base_a_jour, "remplir", "--nombre", "3")
    assert clients == fait("Clients", presents=3)
    assert "s'arrête sur une erreur" in factures["raison"]


def test_un_element_refuse_n_arrete_pas_les_suivants(
    projet: Path, base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    dans_la_base(base_a_jour, inscrire)
    # Le deuxième, sous chacun des numéros qui lui sont proposés.
    monkeypatch.setitem(globals(), "REFUSES", {f"{2 + 12 * essai:03d}" for essai in range(ESSAIS)})
    _, factures = demander(projet, base_a_jour, "remplir", "--nombre", "12")
    assert factures == fait("Factures", 11, raison="« Montant » : Le montant dépasse le plafond.")
    # Relancée une fois la règle changée, la commande complète.
    monkeypatch.setitem(globals(), "REFUSES", set[str]())
    _, factures = demander(projet, base_a_jour, "remplir", "--nombre", "12")
    assert factures == fait("Factures", 1, 11)


def test_arretee_la_commande_a_note_ce_qu_elle_a_ajoute(
    projet: Path, base_a_jour: Adresses, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = dans_la_base(base_a_jour, inscrire)
    arret = Event()
    ecrire = Carnet.ecrire

    def ecrire_puis_arreter(carnet: Carnet, module: str, elements: list[str]) -> None:
        """Note un élément, et demande l'arrêt au troisième.

        Args:
            carnet: Le carnet.
            module: Le module.
            elements: Ses éléments.
        """
        ecrire(carnet, module, elements)
        if len(elements) == 3:
            arret.set()

    monkeypatch.setattr(Carnet, "ecrire", ecrire_puis_arreter)
    rendu = executer(["remplir"], base_a_jour.application, projet, arret)
    assert rendu["modules"] == [fait("Clients", 3)]
    assert len(dans_la_base(base_a_jour, lambda b: lire(b, client, ClientDEssai))) == 3
    assert demander(projet, base_a_jour, "effacer") == [efface("Clients", 3)]
    assert dans_la_base(base_a_jour, lambda b: lire(b, client, ClientDEssai)) == []


def test_un_module_change_a_la_main_n_arrete_pas_les_autres(
    projet: Path, base_a_jour: Adresses
) -> None:
    dans_la_base(base_a_jour, inscrire)
    fiche = projet / "backend" / "app" / "modules" / "essai_clients" / "module.json"
    dit = json.loads(fiche.read_text("utf-8"))
    dit["champs"].append({"libelle": "Canal", "nom": "canal", "type": "choix"})
    fiche.write_text(json.dumps(dit), "utf-8")
    clients, factures = demander(projet, base_a_jour, "remplir", "--nombre", "2")
    assert "KeyError : 'canal'" in clients["raison"]
    assert "remplissez d'abord « essai-clients »" in factures["raison"]


def test_un_module_qui_a_disparu_est_nomme(projet: Path, base_a_jour: Adresses) -> None:
    dans_la_base(base_a_jour, inscrire)
    demander(projet, base_a_jour, "remplir", "--nombre", "2")
    fiche = projet / "backend" / "app" / "modules" / "essai_factures" / "module.json"
    contenu = fiche.read_text("utf-8")
    fiche.unlink()
    rendu = executer(["effacer"], base_a_jour.application, projet)
    assert rendu["perdus"] == ["essai-factures"]
    fiche.write_text(contenu, "utf-8")
    rendu = executer(["effacer"], base_a_jour.application, projet)
    assert rendu["perdus"] == []


@pytest.mark.parametrize("contenu", ["", "[]", '{"un": {"essai-clients": ["pas un identifiant"]}}'])
def test_un_carnet_abime_est_nomme(projet: Path, base_a_jour: Adresses, contenu: str) -> None:
    dans_la_base(base_a_jour, inscrire)
    (projet / ".kora").mkdir()
    (projet / ".kora" / "demo.json").write_text(contenu, "utf-8")
    with pytest.raises(DemandeRefuseeError, match=r"demo\.json"):
        demander(projet, base_a_jour, "effacer")


@pytest.mark.parametrize(
    ("contenu", "attendu"),
    [
        ("{", r"essai_clients.module\.json ne se lit pas"),
        ('{"identifiant": "a"}', "ne se lit pas .KeyError : 'titre'"),
        (
            json.dumps(
                FICHES["essai_factures"]
                | {
                    "identifiant": "essai-clients",
                    "champs": [
                        {
                            "libelle": "Dernière facture",
                            "nom": "a",
                            "type": "lien",
                            "precision": "essai-factures",
                        }
                    ],
                }
            ),
            "tournent en rond : .*essai-clients → essai-factures|essai-factures → essai-clients",
        ),
    ],
)
def test_une_fiche_abimee_est_nommee(projet: Path, contenu: str, attendu: str) -> None:
    fiche = projet / "backend" / "app" / "modules" / "essai_clients" / "module.json"
    fiche.write_text(contenu, "utf-8")
    with pytest.raises(DemandeRefuseeError, match=attendu):
        lire_les_modules(projet)


def test_une_base_en_retard_dit_quoi_faire(projet: Path, base_a_jour: Adresses) -> None:
    dans_la_base(base_a_jour, inscrire)
    executer_sql(base_a_jour, "update kora.alembic_version set version_num = '0001'")
    with pytest.raises(DemandeRefuseeError, match=r"version 0001.*Relancez « kora dev »"):
        demander(projet, base_a_jour, "remplir")


def test_un_lien_sans_rien_a_designer_est_dit(projet: Path, base_a_jour: Adresses) -> None:
    dans_la_base(base_a_jour, inscrire)
    assert demander(projet, base_a_jour, "remplir", "--module", "essai-factures") == [
        fait(
            "Factures",
            raison="« Client » n'a rien à désigner : remplissez d'abord « essai-clients ».",
        )
    ]


def test_il_faut_un_administrateur_et_un_module_connu(projet: Path, base_a_jour: Adresses) -> None:
    dans_la_base(base_a_jour, lambda b: inscrire(b, MEMBRE))
    with pytest.raises(DemandeRefuseeError, match="premier compte"):
        demander(projet, base_a_jour, "remplir")
    with pytest.raises(DemandeRefuseeError, match=r"« essai_clients » .*essai-clients"):
        demander(projet, base_a_jour, "remplir", "--module", "essai_clients")
