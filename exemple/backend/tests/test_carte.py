"""Ce que « kora carte » lit du projet (outils/carte.py).

Les essais se font sur une copie de l'application, avec quatre petits modules à la place des siens.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.reglages import RACINE
from tests.donnees import Adresses, executer

MODULE = """
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter
from sqlalchemy.orm import Mapped, mapped_column

from app.base.evenements import Annonces, Geste
from app.base.modeles import DuClient, Modele
from app.comptes.acces import connecte, droit, publique
from app.droits.catalogue import Droit
from app.module import Module
"""

PAGE = "export default function Page() {\n}\n"

FICHIERS = {
    "backend/app/modules/registre.py": """
from app.module import Module
from app.modules.clients import MODULE as clients
from app.modules.factures import MODULE as factures
from app.modules.stocks import MODULE as stocks
from app.modules.zones import MODULE as zones

MODULES: tuple[Module, ...] = (clients, factures, stocks, zones)
""",
    "backend/app/base/fabrique.py": """
from fastapi import APIRouter

from app.comptes.acces import connecte

def compter(routeur: APIRouter) -> None:
    @routeur.get("/nombre", dependencies=[connecte()])
    async def nombre() -> None: ...
""",
    "backend/app/base/raccourci.py": """
from app.modules.clients import public
""",
    "backend/app/modules/zones/__init__.py": f"""{MODULE}
import functools

from app.base.fabrique import compter
from app.modules.clients import public

class Export:
    async def __call__(self) -> None: ...

class LigneZone(DuClient, Modele):
    __tablename__ = "essai_zones"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    ville: Mapped[UUID] = mapped_column(sa.ForeignKey("villes.id"))
    genre: Mapped[str] = mapped_column(sa.Enum("a", "b"))

LIGNES = sa.Table("essai_zones_lignes", Modele.metadata, sa.Column("id", sa.Uuid))

async def suivre(genre: str, session: object, evenement: object) -> None: ...

async def une(genre: str = "") -> None: ...

routeur = APIRouter(prefix="/api/zones")
compter(routeur)
routeur.add_api_route("/export", Export(), dependencies=[connecte()])
routeur.add_api_route("/une", functools.partial(une, "a"), dependencies=[connecte()])

@routeur.get("/", dependencies=[connecte()])
@routeur.get("/annee-{{annee}}", dependencies=[connecte()])
@routeur.get("/fichiers/{{chemin:path}}", dependencies=[connecte()])
@routeur.get("/{{id}}/recu.{{forme}}", dependencies=[connecte()])
@routeur.get("/{{id}}", dependencies=[connecte()])
@routeur.websocket("/en/direct", dependencies=[connecte()])
async def lire() -> None: ...

MODULE = Module("Clients", (), routeur, (
    public.ANNONCES.abonner(functools.partial(suivre, "a"), Geste.SUPPRIME),
))
""",
    # Un brouillon que rien n'importe, et un fichier enregistré par le Bloc-notes.
    "backend/app/modules/zones/brouillon.py": "def (\n",
    "backend/app/modules/zones/bloc_notes.py": "\ufefffrom app.modules import factures\n",
    "contrats/zones.yaml": """
components:
  schemas:
    Zone:
      properties:
        ville: {type: string, x-lien: /api/stocks}
""",
    "backend/app/modules/clients/__init__.py": f"""{MODULE}
from app.modules.clients.annonces import ANNONCES

class LigneClient(DuClient, Modele):
    __tablename__ = "essai_clients"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    nom: Mapped[str]
    plafond: Mapped[int | None]

routeur = APIRouter(prefix="/api/clients")

@routeur.get("", dependencies=[droit("clients.lire")])
async def lister() -> None: ...

@routeur.put("/{{id}}", dependencies=[droit("clients.modifier", preuve=True)])
async def modifier(id: UUID) -> None: ...

MODULE = Module("Nos clients", (
    Droit("clients.lire", "Voir les clients", lecture=True, membre=True, portee=True),
    Droit("clients.modifier", "Modifier un client"),
    Droit("clients.plafond", "Voir le plafond", champ="essai_clients.plafond"),
), routeur)
""",
    "backend/app/modules/clients/annonces.py": """
from typing import Any

from app.base.evenements import Annonces

ANNONCES = Annonces[Any]("Un ancien titre")
""",
    "backend/app/modules/clients/public.py": """
from app.modules.clients.annonces import ANNONCES
""",
    "backend/app/modules/factures/__init__.py": f"""{MODULE}
from app.modules.clients import public

class LigneFacture(DuClient, Modele):
    __tablename__ = "essai_factures"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    client: Mapped[UUID]
    montant: Mapped[str] = mapped_column(sa.Numeric(14, 2))

async def suivre(session: object, evenement: object) -> None: ...

routeur = APIRouter(prefix="/api/factures")

@routeur.get("/{{id}}", dependencies=[connecte()])
async def lire(id: UUID) -> None: ...

@routeur.get("/publiques", dependencies=[publique()])
async def publiques() -> None: ...

MODULE = Module("Factures", (), routeur, (public.ANNONCES.abonner(suivre, Geste.SUPPRIME),))
""",
    "backend/app/modules/stocks/__init__.py": f"""{MODULE}
import app.modules.factures

print("un mot du développeur")

class LigneStock(DuClient, Modele):
    __tablename__ = "essai_stocks"
    id: Mapped[UUID] = mapped_column(primary_key=True)

class LigneDepot(DuClient, Modele):
    __tablename__ = "essai_depots"
    id: Mapped[UUID] = mapped_column(primary_key=True)

routeur = APIRouter(prefix="/api/stocks")

@routeur.get("", dependencies=[connecte()])
async def lister() -> None: ...

MODULE = Module("Stocks", (), routeur)
""",
    "backend/app/modules/stocks/calcul.py": """
from ..clients import public
from app.modules import clients
""",
    "contrats/factures.yaml": """
components:
  schemas:
    FactureSaisie:
      properties:
        client: {type: string, x-lien: /api/clients}
        ailleurs: {type: string, x-lien: /api/clients}
""",
    "kora-socle.json": json.dumps(
        {
            "version": 1,
            "fichiers": {"frontend/src/app/equipes/page.tsx": "a1"},
            "partages": {
                "frontend/src/app/roles/page.tsx": hashlib.sha256(PAGE.encode()).hexdigest(),
                "frontend/src/app/page.tsx": "a1",
            },
        }
    ),
    "frontend/src/app/page.tsx": PAGE,
    "frontend/src/app/equipes/page.tsx": PAGE,
    # Les fins de ligne de Windows n'en font pas une autre page.
    "frontend/src/app/roles/page.tsx": PAGE.replace("\n", "\r\n"),
    "frontend/src/app/zones/page.tsx": """
export default function Page() {
  lire("/api/zones/");
  lire("/api/zones");
  lire(`/api/zones/annee-${annee}`);
  lire(`/api/zones/${id}/recu.${forme}`);
  lire(`/api/zones/fichiers/2026/${nom}`);
  lire(`/api/zones/nombre${suite}`);
  envoyer("PUT", `/api/zones/en/dir${suite}`);
  lire(`/api/zones/rien/recu${suite}`);
  new WebSocket("/api/zones/en/direct");
  lire(`/api/zones/${id}${suite}`);
  lire(`/api/zones/rien/du/tout/${suite}`);
}
""",
    "frontend/src/app/tableau/page.tsx": "export default function Page() {}",
    "frontend/src/app/factures/page.tsx": """
import { Liste } from "@/modules/factures/liste";
export default function Page() {
  return <Reserve droit="clients.lire"><Liste /></Reserve>;
}
""",
    "frontend/src/modules/factures/liste.tsx": """
export function Liste() {
  lire(`/api/factures/${id}`);
  lire("/api/factures/publiques");
  lire("/api/clients");
  envoyer("DELETE", `/api/factures/${id}`);
  envoyer(methode, "/api/clients");
  envoyer("PUT", "/api/clients" + suite);
  lire(`/api/${module}`);
}
""",
}
"""Le projet d'essai. « Stocks » entre dans deux modules sans passer par leur public.py."""


@pytest.fixture(scope="module")
def projet(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copie l'application, avec les modules d'essai.

    Args:
        tmp_path_factory: Donne un dossier temporaire.

    Returns:
        Le dossier du projet.
    """
    projet = tmp_path_factory.mktemp("projet")
    oublier = shutil.ignore_patterns("__pycache__", "modules")
    shutil.copytree(RACINE / "backend" / "app", projet / "backend" / "app", ignore=oublier)
    shutil.copytree(RACINE / "backend" / "outils", projet / "backend" / "outils", ignore=oublier)
    for nom, contenu in FICHIERS.items():
        fichier = projet / nom
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(contenu.lstrip(), encoding="utf-8", newline="")
    (projet / "backend" / "app" / "modules" / "__init__.py").touch()
    return projet


def lancer(projet: Path, base: str = "") -> subprocess.CompletedProcess[str]:
    """Lance l'outil dans un projet.

    Args:
        projet: Le dossier du projet.
        base: Adresse de sa base, ou rien si elle est arrêtée.

    Returns:
        Ce que l'outil a écrit, et son code de sortie.
    """
    environnement = {nom: v for nom, v in os.environ.items() if not nom.startswith("KORA_")}
    return subprocess.run(
        [sys.executable, "-m", "outils.carte"],
        cwd=projet / "backend",
        env=environnement | {"PYTHONUTF8": "1", "KORA_BASE": base},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


@pytest.fixture(scope="module")
def carte(projet: Path) -> dict[str, Any]:
    """Lit la carte du projet d'essai, sans sa base.

    Args:
        projet: Son dossier.

    Returns:
        La carte.
    """
    fini = lancer(projet)
    assert fini.returncode == 0, fini.stderr
    # Ce que le code du projet écrit en se chargeant ne se mêle pas à la réponse.
    assert "un mot du développeur" in fini.stderr
    return json.loads(fini.stdout)


def ligne(fichier: str, texte: str) -> int:
    """Donne la ligne d'un fichier d'essai qui contient un texte.

    Args:
        fichier: Son nom dans FICHIERS.
        texte: Le texte.

    Returns:
        Le numéro de la première ligne.
    """
    lignes = FICHIERS[fichier].lstrip().splitlines()
    return next(i for i, contenu in enumerate(lignes, 1) if texte in contenu)


def test_un_module_dit_ce_qu_il_demande_et_ce_qu_il_ecoute(carte: dict[str, Any]) -> None:
    kora, clients, factures, stocks, zones = carte["modules"]
    assert [m["identifiant"] for m in carte["modules"]] == [
        *("", "clients", "factures", "stocks", "zones")
    ]
    assert (kora["titre"], kora["demande_a"]) == ("Kora", [])
    assert (clients["titre"], clients["demande_a"], clients["ecoute"]) == ("Nos clients", [], [])
    assert clients["dossier"] == "backend/app/modules/clients"
    assert factures["demande_a"] == ["clients"]
    # Le module écouté se reconnaît à ses annonces, pas à leur titre, qui a pu changer.
    fichier = "backend/app/modules/factures/__init__.py"
    assert factures["ecoute"] == [
        {
            "module": "clients",
            "gestes": ["supprimé"],
            "fonction": "suivre",
            "fichier": fichier,
            "ligne": ligne(fichier, "def suivre"),
        }
    ]
    assert stocks["demande_a"] == ["clients"]
    # Dit aussi dans l'autre sens : qui lit un seul module sait qui il touche en le changeant.
    assert clients["demande_par"] == ["factures", "stocks", "zones"]
    assert (clients["ecoute_par"], factures["ecoute_par"]) == (["factures", "zones"], [])
    # Une fonction à qui il manque un argument garde son nom et sa place.
    [ecoute] = zones["ecoute"]
    assert (ecoute["fonction"], ecoute["ligne"]) == (
        "suivre",
        ligne("backend/app/modules/zones/__init__.py", "def suivre"),
    )


def test_un_import_interdit_se_voit(carte: dict[str, Any]) -> None:
    dossier = "backend/app/modules/stocks"
    assert carte["modules"][3]["interdits"] == [
        {
            "module": "factures",
            "importe": "app.modules.factures",
            "fichier": f"{dossier}/__init__.py",
            "ligne": ligne(f"{dossier}/__init__.py", "import app.modules.factures"),
        },
        {
            "module": "clients",
            "importe": "app.modules.clients",
            "fichier": f"{dossier}/calcul.py",
            "ligne": 2,
        },
    ]
    assert carte["modules"][2]["interdits"] == []
    # Hors des modules, même la porte d'un module est interdite.
    [raccourci] = carte["modules"][0]["interdits"]
    assert raccourci["fichier"] == "backend/app/base/raccourci.py"
    # Un fichier qui commence par la marque du Bloc-notes se lit comme les autres.
    [note] = carte["modules"][4]["interdits"]
    assert note["fichier"] == "backend/app/modules/zones/bloc_notes.py"


def test_un_droit_dit_quels_roles_l_ont(carte: dict[str, Any]) -> None:
    lire, modifier, plafond = carte["modules"][1]["droits"]
    assert lire == {
        "nom": "clients.lire",
        "phrase": "Voir les clients",
        "roles": ["administrateur", "membre", "lecteur"],
        "sensible": False,
        "portee": True,
        "champ": "",
    }
    assert modifier["roles"] == ["administrateur"]
    assert plafond["champ"] == "essai_clients.plafond"
    assert [role["nom"] for role in carte["roles"]] == ["Administrateur", "Membre", "Lecteur"]
    assert "comptes.gerer" in {droit["nom"] for droit in carte["modules"][0]["droits"]}


def test_une_route_dit_qui_peut_s_en_servir(carte: dict[str, Any]) -> None:
    routes = {f"{r['methode']} {r['adresse']}": r for r in carte["routes"]}
    fichier = "backend/app/modules/clients/__init__.py"
    assert routes["PUT /api/clients/{id}"] == {
        "methode": "PUT",
        "adresse": "/api/clients/{id}",
        "module": "clients",
        "acces": "droit",
        "droit": "clients.modifier",
        "preuve": True,
        "fichier": fichier,
        "ligne": ligne(fichier, "@routeur.put"),
    }
    assert routes["GET /api/factures/{id}"]["acces"] == "connecte"
    assert routes["GET /api/factures/publiques"]["acces"] == "publique"
    assert routes["GET /api/etat"]["module"] == ""


def test_une_route_faite_ailleurs_reste_a_son_module(carte: dict[str, Any]) -> None:
    routes = {r["adresse"]: r for r in carte["routes"] if r["adresse"].startswith("/api/zones")}
    assert {r["module"] for r in routes.values()} == {"zones"}
    assert routes["/api/zones/nombre"]["fichier"] == "backend/app/base/fabrique.py"
    fichier = "backend/app/modules/zones/__init__.py"
    assert routes["/api/zones/export"]["ligne"] == ligne(fichier, "class Export")
    assert routes["/api/zones/une"]["ligne"] == ligne(fichier, "def une")


def test_une_table_mal_decrite_n_arrete_rien(carte: dict[str, Any]) -> None:
    tables = {table["nom"]: table for table in carte["tables"]}
    zones = tables["essai_zones"]
    champs = {champ["nom"]: champ["type"] for champ in zones["champs"]}
    assert (champs["ville"], champs["genre"]) == ("type inconnu", "type inconnu")
    # Le contrat désigne un module à deux tables : la carte ne choisit pas à sa place.
    assert zones["liens"] == [{"champ": "ville", "table": "villes"}]
    # Sans classe, rien ne dit de quel module est une table.
    assert (tables["essai_zones_lignes"]["module"], tables["essai_zones_lignes"]["fichier"]) == (
        None,
        "",
    )


def test_une_table_dit_ses_champs_et_ses_liens(carte: dict[str, Any]) -> None:
    tables = {table["nom"]: table for table in carte["tables"]}
    assert tables["essai_clients"]["module"] == "clients"
    champs = {champ["nom"]: champ for champ in tables["essai_clients"]["champs"]}
    assert champs["nom"] == {"nom": "nom", "type": "varchar", "facultatif": False, "droit": ""}
    assert (champs["plafond"]["facultatif"], champs["plafond"]["droit"]) == (
        True,
        "clients.plafond",
    )
    # Le contrat nomme aussi un champ que la table n'a pas : aucun trait ne part de rien.
    assert tables["essai_factures"]["liens"] == [{"champ": "client", "table": "essai_clients"}]
    assert tables["essai_factures"]["separation"] == "inconnue"
    assert {"champ": "compte_id", "table": "comptes"} in tables["sessions"]["liens"]
    assert tables["comptes"]["module"] == ""
    assert carte["base_lue"] is False


def test_une_page_qui_appelle_une_route_absente_se_voit(carte: dict[str, Any]) -> None:
    page = next(p for p in carte["pages"] if p["adresse"] == "/factures/")
    assert (page["adresse"], page["module"]) == ("/factures/", "factures")
    assert (page["fichier"], page["droit"]) == (
        "frontend/src/app/factures/page.tsx",
        "clients.lire",
    )
    vus = {(a["methode"], a["adresse"]): (a["etat"], a["routes"]) for a in page["appels"]}
    assert vus == {
        ("GET", "/api/factures/{}"): ("trouvee", ["GET /api/factures/{id}"]),
        # L'adresse exacte l'emporte sur celle qui accepte tout.
        ("GET", "/api/factures/publiques"): ("trouvee", ["GET /api/factures/publiques"]),
        ("GET", "/api/clients"): ("trouvee", ["GET /api/clients"]),
        ("DELETE", "/api/factures/{}"): ("absente", []),
        (None, "/api/clients"): ("trouvee", ["GET /api/clients"]),
        # Le code finit ces deux adresses lui-même : la carte ne peut pas juger.
        ("PUT", "/api/clients"): ("inconnue", []),
        ("GET", "/api/{}"): ("inconnue", []),
    }


def test_une_adresse_se_compare_comme_l_api_la_lit(carte: dict[str, Any]) -> None:
    page = next(p for p in carte["pages"] if p["adresse"] == "/zones/")
    assert {a["adresse"]: (a["etat"], *a["routes"]) for a in page["appels"]} == {
        "/api/zones": ("trouvee", "GET /api/zones/"),
        "/api/zones/annee-{}": (
            "trouvee",
            "GET /api/zones/{id}",
            "GET /api/zones/annee-{annee}",
        ),
        "/api/zones/{}/recu.{}": ("trouvee", "GET /api/zones/{id}/recu.{forme}"),
        "/api/zones/fichiers/2026/{}": ("trouvee", "GET /api/zones/fichiers/{chemin:path}"),
        # Collée au mot, la suite est d'ordinaire la question…
        "/api/zones/nombre": ("trouvee", "GET /api/zones/nombre"),
        # … ou la fin d'un mot, que la carte ne connaît pas.
        "/api/zones/rien/recu{}": ("inconnue",),
        "/api/zones/en/dir{}": ("absente",),
        "/api/zones/{}": ("trouvee", "GET /api/zones/{id}"),
        "/api/zones/en/direct": ("trouvee", "WS /api/zones/en/direct"),
        "/api/zones/rien/du/tout/{}": ("absente",),
    }


def test_une_page_est_a_un_module_a_kora_ou_au_projet(carte: dict[str, Any]) -> None:
    assert {page["adresse"]: page["module"] for page in carte["pages"]} == {
        # L'équipe a réécrit l'accueil : il n'est plus à Kora.
        "/": None,
        "/equipes/": "",
        "/factures/": "factures",
        "/roles/": "",
        "/tableau/": None,
        "/zones/": None,
    }


def test_la_base_dit_quelles_tables_separent_les_clients(
    projet: Path, base_a_jour: Adresses
) -> None:
    executer(
        base_a_jour,
        "create table essai_factures (id uuid, client uuid)",
        "create table essai_oubliee (id uuid unique)",
        "alter table essai_factures add foreign key (id) references essai_oubliee (id)",
        'create table "Essai Majuscule" (id uuid references essai_oubliee (id))',
    )
    carte = json.loads(lancer(projet, base_a_jour.application).stdout)
    assert carte["base_lue"] is True
    tables = {table["nom"]: table for table in carte["tables"]}
    assert (tables["comptes"]["separation"], tables["comptes"]["defaut"]) == ("oui", "")
    assert tables["essai_clients"]["separation"] == "absente"
    assert tables["essai_factures"]["separation"] == "non"
    assert "tenant_id" in tables["essai_factures"]["defaut"]
    # Créée à la main, elle n'est décrite nulle part dans le code : elle se montre quand même.
    assert (tables["essai_oubliee"]["module"], tables["essai_oubliee"]["fichier"]) == (None, "")
    assert {"champ": "id", "table": "essai_oubliee"} in tables["essai_factures"]["liens"]
    assert tables["Essai Majuscule"]["liens"] == [{"champ": "id", "table": "essai_oubliee"}]


def test_une_base_qui_ne_repond_pas_n_arrete_rien(projet: Path) -> None:
    fini = lancer(projet, "postgresql://personne:rien@127.0.0.1:1/vide")
    assert fini.returncode == 0, fini.stderr
    assert json.loads(fini.stdout)["base_lue"] is False


def test_une_faute_dans_le_code_s_explique(projet: Path) -> None:
    fichier = projet / "backend" / "app" / "modules" / "stocks" / "__init__.py"
    avant = fichier.read_text("utf-8")
    try:
        fichier.write_text(f"{avant}\nabsent()\n", encoding="utf-8")
        fini = lancer(projet)
    finally:
        fichier.write_text(avant, encoding="utf-8")
    assert (fini.returncode, fini.stdout) == (1, "")
    assert "✗ La carte ne se fait pas : l'application ne se charge pas" in fini.stderr
    assert "backend/app/modules/stocks/__init__.py" in fini.stderr
    assert "Traceback" not in fini.stderr


def test_ce_projet_a_sa_carte() -> None:
    fini = lancer(RACINE)
    assert fini.returncode == 0, fini.stderr
    carte = json.loads(fini.stdout)
    assert not [m["identifiant"] for m in carte["modules"] if m["interdits"]]
    appels = [appel for page in carte["pages"] for appel in page["appels"]]
    absentes = [appel for appel in appels if appel["etat"] == "absente"]
    assert absentes == [], "une page appelle une route que l'API n'a pas"
