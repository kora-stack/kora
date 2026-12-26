"""Ce que chaque page demande à l'API, lu dans le code du front (outils/pages.py)."""

from pathlib import Path
from textwrap import indent
from time import monotonic

import pytest

from outils.pages import Appel, lire_les_pages


def ecrire(src: Path, fichiers: dict[str, str]) -> None:
    """Écrit un petit front.

    Args:
        src: Dossier « src » du front.
        fichiers: Contenu de chaque fichier, par son chemin dans « src ».
    """
    for nom, contenu in fichiers.items():
        chemin = src / nom
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8")


def appels(src: Path, corps: str) -> list[tuple[str | None, str, bool]]:
    """Donne les appels d'une page d'une seule fonction.

    Args:
        src: Dossier « src » du front.
        corps: Corps de la fonction.

    Returns:
        Pour chaque appel : méthode, adresse, et s'il est calculé en partie.
    """
    corps = indent(corps, "  ")
    ecrire(src, {"app/page.tsx": f"export default function Page() {{\n{corps}\n}}\n"})
    [page] = lire_les_pages(src)
    return [(appel.methode, appel.adresse, appel.calculee) for appel in page.appels]


@pytest.mark.parametrize(
    ("corps", "attendu"),
    [
        ('lire<Page<A>>("/api/a");', [("GET", "/api/a", False)]),
        ("lire(`/api/a/${element.id}`);", [("GET", "/api/a/{}", False)]),
        ("lire(`/api/a${demande && `?${demande}`}`);", [("GET", "/api/a", False)]),
        ("lire(`/api/a?${x.toString()}`, signal);", [("GET", "/api/a", False)]),
        ('envoyer<A>("POST", "/api/a", { b });', [("POST", "/api/a", False)]),
        (
            'envoyer(\n  "DELETE",\n  `/api/a/${id}?version=1`,\n);',
            [("DELETE", "/api/a/{}", False)],
        ),
        ("return <Liste adresse='/api/a' />;", [("GET", "/api/a", False)]),
        ('return <Liste adresse={"/api/a"} />;', [("GET", "/api/a", False)]),
        (
            'return <Corbeille<A>\n  nommer={(a) => a.nom}\n  api="/api/a" />;',
            [("GET", "/api/a/corbeille", False), ("POST", "/api/a/corbeille/{}", False)],
        ),
        (
            'useModification<A>({\n  adresse: "/api/a",\n});',
            [("GET", "/api/a/{}", False), ("PUT", "/api/a/{}", False)],
        ),
        ('fetch("/api/a");', [("GET", "/api/a", False)]),
        ('fetch("/api/a", { method: "PATCH" });', [("PATCH", "/api/a", False)]),
        ('fetch("/api/a", { headers: { a: "{" }, method: "POST" });', [("POST", "/api/a", False)]),
        ('fetch("/api/a", { headers: { method: "x" } });', [("GET", "/api/a", False)]),
        # La méthode est ailleurs : la carte ne la devine pas.
        ('fetch("/api/a", options);', [(None, "/api/a", False)]),
        ('fetch("/api/a", { ...options });', [(None, "/api/a", False)]),
        ('fetch("/api/a", { method });', [(None, "/api/a", False)]),
        ('return <Envoi adresse="/api/a" />;', [(None, "/api/a", False)]),
        ("return <Liste<A> vide={(a) => a.b} adresse='/api/a' />;", [("GET", "/api/a", False)]),
        # Un outil que la lecture ne connaît pas : l'adresse se voit, pas la méthode.
        ('monOutil("/api/a");', [(None, "/api/a", False)]),
        ("envoyer(methode, `/api/a`);", [(None, "/api/a", False)]),
        # Une adresse gardée dans une constante, au plus près de son emploi.
        ('const a = "/api/a";\nenvoyer("PUT", a);', [("PUT", "/api/a", False)]),
        (
            'const a = "/api/a";\nlire(a);\nif (b) {\n  const a = "/api/b";\n  lire(a);\n}',
            [("GET", "/api/a", False), ("GET", "/api/b", False)],
        ),
        ("const a = `/api/a/${id}`;\nlire(`${a}/membres`);", [("GET", "/api/a/{}/membres", False)]),
        # Une suite inconnue : la carte ne dira pas que la route manque.
        ('const a = "/api/a";\nenvoyer("PUT", a + suite);', [("PUT", "/api/a", True)]),
        ("lire(`/api/a/${id}` + suite);", [("GET", "/api/a/{}", True)]),
        ('const a = "/api/a/" + id;\nenvoyer("DELETE", a);', [("DELETE", "/api/a", True)]),
        # Après le « ? », la suite ne change plus la route.
        ('lire("/api/a?page=" + n);', [("GET", "/api/a", False)]),
        # Collée à un mot, une partie variable peut finir l'adresse, ou commencer la question.
        ("lire(`/api/a/export-${annee}`);", [("GET", "/api/a/export-{}", False)]),
        ("lire(`/api/a/${nom}.pdf`);", [("GET", "/api/a/{}.pdf", False)]),
        ("lire(`/api/v${n}/a`);", [("GET", "/api/v{}/a", False)]),
        # Une constante ne vaut que dans son bloc, et une autre du même nom la cache.
        (
            'if (b) {\n  const a = "/api/b";\n  lire(a);\n}\nenvoyer("POST", a);',
            [("GET", "/api/b", False)],
        ),
        (
            'const a = "/api/a";\nlire(a);\nif (b) {\n  const a = f();\n  lire(a);\n}',
            [("GET", "/api/a", False)],
        ),
        ('const a = "/api/a";\nlire(b ? a : c);', [(None, "/api/a", False)]),
        ('const base = "/api";\nlire(`${base}/a`);', [("GET", "/api/a", False)]),
        # Ni un commentaire ni un autre texte ne comptent.
        ('// lire("/api/a");\n/* lire("/api/b") */ lire("https://x.ci//api/c");', []),
        ("const a = 1;\nlire(`${base}/a`);", []),
        # Une apostrophe dans le texte d'une page n'ouvre pas une chaîne.
        ("return <p>l'API n'a rien {lire(\"/api/a\")}</p>;", [("GET", "/api/a", False)]),
    ],
)
def test_chaque_facon_d_appeler_se_lit(
    tmp_path: Path, corps: str, attendu: list[tuple[str | None, str, bool]]
) -> None:
    assert appels(tmp_path, corps) == attendu


def test_une_page_n_a_que_ce_qu_elle_emploie(tmp_path: Path) -> None:
    # Le même fichier donne la liste et la corbeille : celle-ci ne crée pas de facture.
    ecrire(
        tmp_path,
        {
            "app/factures/page.tsx": (
                'import { type Rien, Tout as Vue } from "@/modules/factures/liste";\n'
                "export default function Page() {\n  return <Vue />;\n}\n"
            ),
            "app/factures/corbeille/page.tsx": (
                'import { Vide } from "@/modules/factures/liste";\n'
                "export default function Page() {\n  return <Vide />;\n}\n"
            ),
            "modules/factures/liste.tsx": (
                'import { Fenetre } from "./formulaire";\n\n'
                "export function Tout() {\n  aide();\n  return <Fenetre />;\n}\n\n"
                'const aide = () => lire("/api/factures");\n\n'
                'export function Vide() {\n  return <Corbeille api="/api/factures" />;\n}\n'
            ),
            "modules/factures/formulaire.tsx": (
                'export const Fenetre = () => envoyer("POST", "/api/factures", {});\n'
            ),
        },
    )
    liste, corbeille = lire_les_pages(tmp_path)
    assert (liste.adresse, corbeille.adresse) == ("/factures/", "/factures/corbeille/")
    assert liste.modules == corbeille.modules == ["factures"]
    assert liste.appels == [
        Appel("GET", "/api/factures", "modules/factures/liste.tsx", 8),
        Appel("POST", "/api/factures", "modules/factures/formulaire.tsx", 1),
    ]
    assert [appel.methode for appel in corbeille.appels] == ["GET", "POST"]
    assert {appel.adresse for appel in corbeille.appels} == {
        "/api/factures/corbeille",
        "/api/factures/corbeille/{}",
    }


def test_les_detours_se_suivent(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/(compte)/page.tsx": (
                'import Vue from "../../vues";\nimport { Un } from "@/vues";\n'
                'import * as aides from "@/lib/aides";\nimport type { X } from "@/lib/types";\n'
                "export default function Page() {\n"
                "  aides.a();\n  X;\n  return <><Vue /><Un /></>;\n}\n"
            ),
            "app/layout.tsx": 'export default function Cadre() {\n  lire("/api/cadre");\n}\n',
            "vues/index.ts": (
                'export { Vue as default } from "./vue";\nexport * from "./un";\n'
                'export { Autre } from "./autre";\n'
            ),
            "vues/vue.tsx": 'function Vue() {\n  lire("/api/vue");\n}\n\nexport { Vue };\n',
            "vues/un.tsx": 'export const Un = () => lire("/api/un");\n',
            "vues/autre.tsx": 'export const Autre = () => lire("/api/autre");\n',
            "lib/aides.ts": 'export const a = () => lire("/api/aide");\n',
            "lib/types.ts": 'export const X = () => lire("/api/type");\n',
        },
    )
    [page] = lire_les_pages(tmp_path)
    assert page.adresse == "/"
    assert sorted(appel.adresse for appel in page.appels) == [
        "/api/aide",
        "/api/cadre",
        "/api/un",
        "/api/vue",
    ]


def test_une_adresse_gardee_dans_un_autre_fichier_se_lit(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/page.tsx": (
                'import { FACTURES as A } from "./adresses.ts";\n'
                'import * as toutes from "./adresses";\n'
                "export default function Page() {\n"
                '  lire(A);\n  envoyer("POST", A);\n  lire(`${A}/${id}`);\n'
                '  envoyer("PUT", toutes.CLIENTS);\n}\n'
            ),
            "app/adresses.ts": 'export * from "@/lib/base";\nexport { FACTURES } from "@/lib/f";\n',
            "lib/base.ts": (
                'export const BASE = "/api";\nexport const CLIENTS = `${BASE}/clients`;\n'
            ),
            "lib/f.ts": (
                'import { BASE } from "./base";\nexport const FACTURES = `${BASE}/factures`;\n'
            ),
        },
    )
    [page] = lire_les_pages(tmp_path)
    assert [(appel.methode, appel.adresse) for appel in page.appels] == [
        ("PUT", "/api/clients"),
        ("GET", "/api/factures"),
        ("POST", "/api/factures"),
        ("GET", "/api/factures/{}"),
    ]


def test_un_groupe_de_fonctions_ne_montre_que_celle_employee(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/page.tsx": (
                'import * as a from "@/lib/a";\nimport { b, useC } from "@/lib/groupes";\n'
                'const D = dynamic(() => import("@/lib/d").then((m) => m.D));\n'
                "export default function Page() {\n"
                "  a.lister();\n  b.lister();\n  useC();\n  return <D />;\n}\n"
            ),
            "lib/a.ts": (
                'export const lister = () => lire("/api/a");\n'
                'export const vider = () => envoyer("DELETE", "/api/a");\n'
            ),
            "lib/b.ts": (
                'export const lister = () => lire("/api/b");\n'
                'export const vider = () => envoyer("DELETE", "/api/b");\n'
            ),
            "lib/d.tsx": (
                'export const D = () => lire("/api/d");\nexport const E = () => lire("/api/e");\n'
            ),
            "lib/groupes.ts": (
                'export * as b from "./b";\nexport const { lire: useC, autre = 1 } = f("/api/c");\n'
            ),
        },
    )
    [page] = lire_les_pages(tmp_path)
    assert [(appel.methode, appel.adresse) for appel in page.appels] == [
        ("GET", "/api/a"),
        ("GET", "/api/b"),
        (None, "/api/c"),
        ("GET", "/api/d"),
    ]


def test_un_fichier_au_codage_inattendu_se_lit(tmp_path: Path) -> None:
    ecrire(tmp_path, {"app/page.tsx": "", "a.tsx": ""})
    # Le Bloc-notes met une marque au début, un vieil éditeur n'écrit pas en UTF-8.
    (tmp_path / "app/page.tsx").write_text(
        'import { A } from "@/a";\nexport default () => <A />;\n', encoding="utf-8-sig"
    )
    (tmp_path / "a.tsx").write_text(
        'const titre = "Été";\nexport const A = () => lire("/api/a");\n', encoding="cp1252"
    )
    [page] = lire_les_pages(tmp_path)
    assert [appel.adresse for appel in page.appels] == ["/api/a"]


def test_un_long_commentaire_ne_ralentit_pas(tmp_path: Path) -> None:
    note = f"/** {'mot ' * 50_000}*/"
    ecrire(
        tmp_path,
        {"app/page.tsx": f"export interface A {{\n{note}\n  a: string\n}}\n" * 5},
    )
    debut = monotonic()
    lire_les_pages(tmp_path)
    assert monotonic() - debut < 5


def test_le_module_d_une_page_est_celui_qu_elle_montre(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            # Le cadre de toutes les pages emploie un autre module, et la liste un troisième.
            "app/layout.tsx": (
                'import { Alerte } from "@/modules/stocks/alerte";\n'
                "export default () => <Alerte />;\n"
            ),
            "app/a/page.tsx": (
                'import { Vue } from "@/modules/factures/liste";\nexport default () => <Vue />;\n'
            ),
            "app/b/page.tsx": 'import { Vue } from "@/vue";\nexport default () => <Vue />;\n',
            "app/c/page.tsx": "export default () => <p />;\n",
            "vue.tsx": 'export { Vue } from "@/modules/clients/carte";\n',
            "modules/factures/liste.tsx": (
                'import { Vue as Carte } from "@/modules/clients/carte";\n'
                "export const Vue = () => <Carte />;\n"
            ),
            "modules/clients/carte.tsx": "export const Vue = () => <p />;\n",
            "modules/stocks/alerte.tsx": 'export const Alerte = () => lire("/api/stocks");\n',
        },
    )
    assert [page.modules for page in lire_les_pages(tmp_path)] == [["factures"], ["clients"], []]


def test_deux_fichiers_qui_s_appellent_ne_bouclent_pas(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/page.tsx": 'import { A } from "@/a";\nexport default () => <A />;\n',
            "a.tsx": 'import { B } from "@/b";\nexport const A = () => <B />;\n',
            "b.tsx": 'import { A } from "@/a";\nexport const B = () => [<A />, lire("/api/b")];\n',
        },
    )
    [page] = lire_les_pages(tmp_path)
    assert [appel.adresse for appel in page.appels] == ["/api/b"]


@pytest.mark.parametrize(
    ("reserve", "droit"),
    [
        ('<Reserve droit="roles.gerer">', "roles.gerer"),
        ("<Reserve droit={'roles.gerer'}>", "roles.gerer"),
        ("<Reserve droit={MENU.droit}>", "factures.lire"),
        ("<Reserve droit={STATS.droit}>", "factures.stats"),
        ("<Reserve droit={VOIR}>", "factures.voir"),
        ("<Reserve droit={ICI}>", "ici.lire"),
        # Le droit ne se lit pas : ce n'est pas pareil que de ne pas en demander.
        ("<Reserve droit={autre}>", None),
        ("<Partie />", None),
        ("<p>", ""),
    ],
)
def test_le_droit_d_une_page_se_lit(tmp_path: Path, reserve: str, droit: str | None) -> None:
    ecrire(
        tmp_path,
        {
            "app/page.tsx": (
                'import { MENU, STATS, VOIR } from "@/modules/factures/menu";\n'
                'import { Partie } from "@/partie";\nconst ICI = "ici.lire";\n'
                f"export default function Page() {{\n  return {reserve};\n}}\n"
            ),
            "partie.tsx": 'export const Partie = () => <Reserve droit="partie.lire" />;\n',
            "modules/factures/menu.ts": (
                'export const MENU = {\n  droit: "factures.lire",\n};\n'
                'export const STATS: Entree = { droit: "factures.stats" };\n'
                'export const VOIR = "factures.voir";\n'
            ),
        },
    )
    assert lire_les_pages(tmp_path)[0].droit == droit


def test_un_cadre_peut_reserver_ses_pages(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/layout.tsx": 'export default () => <Reserve droit="tout.lire" />;\n',
            "app/a/template.tsx": 'export default () => <Reserve droit="a.lire" />;\n',
            "app/a/page.tsx": "export default () => <p />;\n",
            "app/a/b/page.tsx": 'export default () => <Reserve droit="b.lire" />;\n',
        },
    )
    assert [page.droit for page in lire_les_pages(tmp_path)] == ["a.lire", "b.lire"]


def test_ce_que_toute_page_demande_ne_se_repete_pas(tmp_path: Path) -> None:
    ecrire(
        tmp_path,
        {
            "app/page.tsx": (
                'import { Connecte } from "@/components/connecte";\n'
                "export default () => <Connecte />;\n"
            ),
            "components/connecte.tsx": 'export const Connecte = () => lire("/api/session");\n',
        },
    )
    assert lire_les_pages(tmp_path)[0].appels == []


def test_sans_front_il_n_y_a_pas_de_page(tmp_path: Path) -> None:
    assert lire_les_pages(tmp_path / "absent") == []
