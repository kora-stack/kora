"""L'application installable dans un vrai navigateur : coupure, stockage vide, menus du téléphone.

« kora test --navigateur » les lance.
"""

import asyncio
import io
import json
from collections.abc import Callable
from threading import Event
from typing import Any, cast

import pytest
from PIL import Image
from playwright.sync_api import Locator, expect
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.comptes import connexion
from app.droits.modeles import ADMINISTRATEUR, MEMBRE
from app.installable import routes, veilleur
from app.installable.choix import Choix
from tests import navigateur
from tests.navigateur import Ecran

GARDE = """async () => ({
    caches: await caches.keys(),
    bases: (await indexedDB.databases()).map(({ name }) => name),
    local: Object.keys(localStorage),
})"""
"""Ce que le navigateur garde pour l'application, même fermée."""

VEILLEURS = """async (voulu) => {
    let nombre;
    for (let essai = 0; essai < 100 && nombre !== voulu; essai += 1) {
        if (essai) await new Promise((rendre) => setTimeout(rendre, 100));
        const poses = await navigator.serviceWorker.getRegistrations();
        nombre = poses.filter(
            ({ active }) => active?.scriptURL.endsWith("/api/installable/veilleur.js")).length;
    }
    return nombre;
}"""
"""Compte les programmes de Kora dans le navigateur, et attend dix secondes le nombre voulu."""


@pytest.fixture(autouse=True)
def installable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allume la fonction : le projet l'a peut-être éteinte.

    Args:
        monkeypatch: Remet ensuite le réglage du projet.
    """
    regler(monkeypatch, Choix(installable=True, menus=()))


def regler(monkeypatch: pytest.MonkeyPatch, choix: Choix) -> None:
    """Change les réglages du développeur, comme une nouvelle version de l'application.

    Args:
        monkeypatch: Remet les précédents après le test.
        choix: Les réglages.
    """
    monkeypatch.setattr(connexion, "CHOIX", choix)
    monkeypatch.setattr(routes, "CHOIX", choix)


@pytest.fixture
def rendus(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Note chaque programme que le serveur rend au navigateur.

    Args:
        monkeypatch: Remet ensuite la vraie fonction.

    Returns:
        « veilleur » ou « retrait », dans l'ordre des demandes.
    """
    faits: list[str] = []
    ordinaire = veilleur.programme

    def programme(*, installable: bool) -> str:
        """Note le programme, puis le donne.

        Args:
            installable: Faux si la fonction est éteinte.

        Returns:
            Le vrai programme.
        """
        faits.append("veilleur" if installable else "retrait")
        return ordinaire(installable=installable)

    monkeypatch.setattr(veilleur, "programme", programme)
    return faits


# Sans « ready », qui ne répond jamais une fois le veilleur parti. Il peut aussi partir pendant la
# demande, qui est alors refusée : le contrôle qui suit dit s'il est vraiment parti.
RELIRE = """async () => {
    const poses = await navigator.serviceWorker.getRegistrations();
    await Promise.all(poses.map((pose) => pose.update().catch(() => null)));
    return poses.length;
}"""


def relire(ecran: Ecran, rendus: list[str]) -> None:
    """Fait relire son programme au navigateur, jusqu'à ce que le serveur ait rendu « retrait ».

    Une demande se joint à celle qui dure déjà : elle peut donc recevoir le programme d'avant. Rien
    n'est redemandé ensuite : un retrait lu, mais qui resterait bloqué, doit se voir. S'il n'y a
    plus de veilleur, elle rend la main tout de suite.

    Args:
        ecran: Le navigateur.
        rendus: Ce que le serveur a rendu.
    """
    for _ in range(20):
        if "retrait" in rendus or ecran.page.evaluate(RELIRE) == 0:
            return
        ecran.page.wait_for_timeout(500)


def test_une_coupure_se_dit_puis_la_page_revient_seule(ecran: Ecran) -> None:
    ecran.entrer(MEMBRE)
    ecran.suivre("parcours-1")
    ecran.attendre("Mon compte")
    with ecran.sans_connexion():
        ecran.recharger()
        ecran.attendre("Pas de connexion")
        ecran.attendre("Ce que vous avez enregistré est en sécurité sur le serveur.")
        ecran.ne_plus_voir("parcours-1")
        ecran.passer_au_telephone()
        ecran.cliquer("Réessayer")
        ecran.attendre("Pas de connexion")
    # Personne ne touche à rien : la même page revient.
    ecran.attendre("Mon compte")
    assert ecran.page.url.endswith("/compte/")


def test_un_fichier_demande_pendant_la_coupure_arrive_une_fois(
    ecran: Ecran, monkeypatch: pytest.MonkeyPatch
) -> None:
    ecran.entrer(MEMBRE)
    ecran.attendre("Se déconnecter")
    demandes: list[str] = []
    ordinaire = routes.IconeDuClient.__call__

    async def donner(
        pages: routes.IconeDuClient, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Donne un devis joint, que le navigateur range dans les téléchargements.

        Playwright n'intercepte pas les demandes du veilleur : c'est le serveur qui répond.

        Args:
            pages: Les pages de l'application, qui répondent au reste.
            scope: Description de la demande.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.
        """
        if scope["path"] != "/devis-joint":
            await ordinaire(pages, scope, receive, send)
            return
        demandes.append(scope["path"])
        devis = Response(
            b"devis",
            media_type="application/octet-stream",
            headers={"content-disposition": "attachment; filename=devis.docx"},
        )
        await devis(scope, receive, send)

    monkeypatch.setattr(routes.IconeDuClient, "__call__", donner)
    with ecran.sans_connexion():
        ecran.page.goto("/devis-joint")
        ecran.attendre("Pas de connexion")
    ecran.attendre("La connexion est revenue")
    # Deux tours de l'attente de cette page.
    ecran.page.wait_for_timeout(11_000)
    assert len(demandes) == 1
    ecran.attendre("vous pouvez fermer cette page")


def test_rien_n_est_garde_sur_l_appareil(ecran: Ecran) -> None:
    # Avant d'entrer : le projet garde peut-être lui-même un réglage, comme un thème sombre.
    ecran.page.goto("/connexion/")
    ecran.attendre("Mot de passe")
    avant = ecran.page.evaluate(GARDE)
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Utilisateurs")
    ecran.attendre("parcours-1@exemple.ci")
    with ecran.sans_connexion():
        ecran.recharger()
        ecran.attendre("Pas de connexion")
        # Même demandée à la main, une réponse déjà reçue ne revient pas.
        assert ecran.page.evaluate("fetch('/api/utilisateurs').then(() => 1, () => 0)") == 0
    ecran.attendre("parcours-1@exemple.ci")
    assert ecran.page.evaluate(GARDE) == avant
    assert ecran.page.evaluate(VEILLEURS, 1) == 1


@pytest.mark.parametrize("par_la_page", [True, False])
def test_eteinte_elle_ne_laisse_rien(
    ecran: Ecran, rendus: list[str], monkeypatch: pytest.MonkeyPatch, *, par_la_page: bool
) -> None:
    ecran.entrer(MEMBRE)
    ecran.attendre("Se déconnecter")
    assert ecran.page.evaluate(VEILLEURS, 1) == 1

    regler(monkeypatch, Choix(installable=False, menus=()))
    if par_la_page:
        ecran.recharger()
        ecran.attendre("Se déconnecter")
    else:
        # Le navigateur relit le programme de lui-même, sans que la personne se connecte.
        relire(ecran, rendus)
    assert ecran.page.evaluate(VEILLEURS, 0) == 0, f"le serveur a rendu : {rendus}"
    assert ecran.page.evaluate(GARDE)["caches"] == []


@pytest.mark.parametrize("par_la_page", [True, False])
def test_eteinte_pendant_une_lecture_elle_part_quand_meme(
    ecran: Ecran, rendus: list[str], monkeypatch: pytest.MonkeyPatch, *, par_la_page: bool
) -> None:
    ecran.entrer(MEMBRE)
    ecran.attendre("Se déconnecter")
    assert ecran.page.evaluate(VEILLEURS, 1) == 1
    partie, eteinte = Event(), Event()

    class Lente(Response):
        """Le programme d'avant, que le serveur finit d'envoyer après le changement."""

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            """Envoie la réponse, une fois la fonction éteinte.

            Args:
                scope: Description de la demande.
                receive: Fonction qui lit la suite de la demande.
                send: Fonction qui envoie la réponse.
            """
            partie.set()
            await asyncio.to_thread(eteinte.wait, 10)
            await super().__call__(scope, receive, send)

    # Les accolades : ces deux demandes partent, et le test n'attend pas leur réponse.
    demander = "navigator.serviceWorker.ready.then((pose) => { pose.update() })"
    with monkeypatch.context() as change:
        change.setattr(routes, "Response", Lente)
        ecran.page.evaluate(demander)
        assert partie.wait(10)
    regler(monkeypatch, Choix(installable=False, menus=()))
    # Le navigateur la joint à la première : elle reçoit, elle aussi, le programme d'avant.
    ecran.page.evaluate(demander)
    eteinte.set()
    if par_la_page:
        # C'est ce qui protège la personne : la page suivante retire le veilleur.
        ecran.recharger()
        ecran.attendre("Se déconnecter")
    else:
        relire(ecran, rendus)
    assert ecran.page.evaluate(VEILLEURS, 0) == 0, f"le serveur a rendu : {rendus}"


def test_le_navigateur_accepte_de_l_installer(ecran: Ecran) -> None:
    ecran.entrer(MEMBRE)
    ecran.attendre("Se déconnecter")
    outil: Any = ecran.page.context.new_cdp_session(ecran.page)
    lu = outil.send("Page.getAppManifest")
    assert lu["errors"] == []
    assert lu["url"].endswith("/api/installable/manifeste")
    # Contrôlé ici, car le Chromium de Playwright ne dit jamais ce qui manque ; Google Chrome, si.
    manifeste = json.loads(lu["data"])
    assert manifeste["name"]
    assert manifeste["short_name"]
    assert (manifeste["display"], manifeste["start_url"]) == ("standalone", "/")
    assert {"192x192", "512x512"} <= {icone["sizes"] for icone in manifeste["icons"]}
    manques = outil.send("Page.getInstallabilityErrors")["installabilityErrors"]
    # Ces deux-là viennent du test, et non de l'application : sa fenêtre est privée, et Google
    # Chrome ne tient pas pour sûre une adresse dont le certificat a été fait pour l'essai.
    assert {manque["errorId"] for manque in manques} <= {"in-incognito", "not-from-secure-origin"}


def test_les_menus_du_telephone_marchent_au_clavier(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.attendre("Se déconnecter")
    ecran.passer_au_telephone()
    menu = ecran.page.get_by_role("navigation", name="Pages")
    plus = menu.get_by_role("button")
    plus.focus()
    ecran.page.keyboard.press("Enter")
    fenetre = ecran.page.get_by_role("dialog", name="Autres pages")
    fenetre.wait_for()
    ecran.page.keyboard.press("Escape")
    fenetre.wait_for(state="detached")
    assert plus.evaluate("(bouton) => bouton === document.activeElement")

    # Quatre pages au plus, assez grandes pour le pouce, et la dernière ligne n'est pas cachée.
    assert menu.get_by_role("link").count() <= 4
    boite = plus.bounding_box()
    assert boite is not None
    assert boite["height"] >= 44
    ecran.suivre("Journal")
    ecran.attendre("Connexion")
    bas = ecran.page.evaluate("parseFloat(getComputedStyle(document.body).paddingBottom)")
    assert bas >= boite["height"]


RENOMMER = """(lien, nom) => {
    document.createTreeWalker(lien, NodeFilter.SHOW_TEXT).nextNode().data = nom;
}"""
"""Donne un autre nom à une page du menu : ce parcours ne connaît pas celles du projet."""

LONG = "Réservations de la salle des fêtes"
"""Un nom de page trop long pour une ligne du menu."""

AGRANDIR = """(menu) => {
    for (const lien of menu.children)
        lien.style.fontSize = `${2 * parseFloat(getComputedStyle(lien).fontSize)}px`;
}"""
"""Double la taille du texte seul, comme le réglage d'un téléphone pour qui voit mal."""


@pytest.mark.parametrize("agrandi", [False, True])
def test_un_nom_tres_long_tient_en_deux_lignes(ecran: Ecran, *, agrandi: bool) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.attendre("Se déconnecter")
    ecran.passer_au_telephone()
    # Le menu d'un ordinateur s'appelle aussi « Pages », et reste un instant : le nom donné
    # partirait avec lui.
    menu = ecran.page.locator("[data-menu-du-bas]")
    lien = menu.get_by_role("link").first
    lien.evaluate(RENOMMER, LONG)
    if agrandi:
        menu.evaluate(AGRANDIR)

    texte = lien.locator("span").first
    expect(texte).to_have_text(LONG)
    ligne = texte.evaluate("(texte) => parseFloat(getComputedStyle(texte).lineHeight)")
    boite, barre = texte.bounding_box(), menu.bounding_box()
    assert boite is not None
    assert barre is not None
    assert boite["height"] <= 2 * ligne + 1
    # La page laisse cette place sous elle : rien ne finit derrière la barre.
    bas = ecran.page.evaluate("parseFloat(getComputedStyle(document.body).paddingBottom)")
    assert barre["height"] <= bas
    # Coupé à l'écran seulement : un lecteur d'écran dit le nom entier.
    expect(lien).to_have_accessible_name(LONG)


def test_une_saisie_en_cours_survit_a_la_coupure(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Rôles")
    ecran.cliquer("Créer un rôle")
    ecran.remplir({"Nom du rôle": "Caisse (essai)"})
    saisie = ecran.page.get_by_label("Nom du rôle", exact=True)
    with ecran.sans_connexion():
        ecran.cliquer("Enregistrer")
        ecran.attendre("Le serveur ne répond pas.")
        # Plus long que l'attente de la page « Pas de connexion » : rien ne prend la place du
        # formulaire tant que la personne ne change pas de page.
        ecran.page.wait_for_timeout(6_000)
        assert saisie.input_value() == "Caisse (essai)"
    ecran.page.wait_for_timeout(1_000)
    assert saisie.input_value() == "Caisse (essai)"
    ecran.cliquer("Enregistrer")
    ecran.attendre("Rôle créé.")
    ecran.attendre("Caisse (essai)")


def test_l_administrateur_met_son_icone(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Application")
    ecran.attendre("L'icône fournie avec l'application.")
    ecran.passer_au_telephone()
    montree = ecran.page.locator("main img")
    ancienne = montree.get_attribute("src") or ""

    champ = ecran.page.locator("input[type=file]")
    champ.set_input_files({"name": "logo.svg", "mimeType": "image/svg+xml", "buffer": b"<svg/>"})
    ecran.attendre("Un SVG n'est pas accepté.")
    vert = io.BytesIO()
    Image.new("RGB", (600, 600), (11, 110, 79)).save(vert, "PNG")
    champ.set_input_files({"name": "logo.png", "mimeType": "image/png", "buffer": vert.getvalue()})
    ecran.attendre("L'icône est changée.")
    ecran.attendre("Votre icône, mise")
    # L'image neuve est à l'écran, et l'erreur d'avant n'y est plus.
    expect(montree).not_to_have_attribute("src", ancienne)
    expect(montree).to_have_js_property("naturalWidth", 512)
    ecran.ne_plus_voir("Un SVG n'est pas accepté.")

    ecran.cliquer("Revenir à celle de l'application")
    ecran.cliquer("Revenir")
    ecran.attendre("L'icône de l'application est revenue.")
    # Le bouton qui avait ouvert la fenêtre est parti : le clavier reprend à la phrase.
    expect(ecran.page.get_by_text("L'icône de l'application est revenue.")).to_be_focused()


def test_un_lien_arrive_pendant_que_plus_s_ouvre(ecran: Ecran) -> None:
    ecran.entrer(ADMINISTRATEUR)
    ecran.passer_au_telephone()
    ecran.attendre("Se déconnecter")
    # Comme une liste qui finit de se charger derrière la fenêtre « Plus ».
    ecran.page.evaluate(
        """() => new MutationObserver((_, guetteur) => {
            if (!document.querySelector("dialog")) return;
            guetteur.disconnect();
            const lien = document.createElement("a");
            Object.assign(lien, { href: "/compte/", textContent: "Lien tardif" });
            document.querySelector("main").append(lien);
        }).observe(document.body, { childList: true, subtree: true })"""
    )
    ecran.suivre("Lien tardif")
    ecran.attendre("Mon compte")
    assert ecran.page.url.endswith("/compte/")


PAGE_SUIVANTE = """(corps) => {
    document.querySelector("dialog").remove();
    document.querySelector("main").innerHTML = corps;
    document.querySelector("main dialog")?.showModal();
}"""
"""Fait arriver une autre page, qui emporte la fenêtre « Plus »."""


@pytest.fixture
def arrivee(ecran: Ecran, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Fait arriver la page suivante au pire moment : « Plus » vient de s'ouvrir.

    C'est ce qui arrive sur une machine lente, quand un lien vient d'être suivi. Ici, la page
    n'attend pas la chance pour arriver.

    Args:
        ecran: L'écran. Il est mis sur un téléphone.
        monkeypatch: Remet l'écran ensuite.

    Returns:
        De quoi donner le corps de cette page.
    """
    ecran.entrer(ADMINISTRATEUR)
    ecran.passer_au_telephone()
    ecran.attendre("Se déconnecter")
    regarder = cast("Callable[[Ecran, Locator], bool]", vars(Ecran)["_parait"])
    fenetre = ecran.page.get_by_role("dialog", name="Autres pages")

    def preparer(corps: str) -> None:
        """Retient la page à faire arriver.

        Args:
            corps: Son HTML.
        """

        def regarder_puis_arriver(cible: Locator) -> bool:
            """Regarde, puis change de page si « Plus » est ouvert.

            Args:
                cible: Ce qui est attendu.

            Returns:
                Vrai si c'était à l'écran.
            """
            vu = regarder(ecran, cible)
            if fenetre.count():
                ecran.page.evaluate(PAGE_SUIVANTE, corps)
            return vu

        monkeypatch.setattr(ecran, "_parait", regarder_puis_arriver)

    return preparer


def test_le_lien_se_cherche_encore_sur_la_page_suivante(
    ecran: Ecran, arrivee: Callable[[str], None]
) -> None:
    arrivee('<a href="/compte/">Lien de la suite</a>')
    ecran.suivre("Lien de la suite")
    ecran.attendre("Mon compte")


def test_un_lien_absent_de_la_page_suivante_est_dit(
    ecran: Ecran, arrivee: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    arrivee('<a href="/compte/">Autre lien</a>')
    monkeypatch.setattr(navigateur, "ATTENTE", 500)
    with pytest.raises(AssertionError, match=r"« Lien de la suite » : aucun lien .*« Autre lien »"):
        ecran.suivre("Lien de la suite")


def test_rien_d_autre_ne_se_ferme_sur_la_page_suivante(
    ecran: Ecran, arrivee: Callable[[str], None]
) -> None:
    arrivee(
        """<dialog aria-label="Nouvelle note"><label>Texte <input value="à finir"></label>
        <form method="dialog"><button>Fermer</button></form>
        <a href="#suite">Lien de la suite</a></dialog>"""
    )
    ecran.suivre("Lien de la suite")
    fenetre = ecran.page.get_by_role("dialog", name="Nouvelle note")
    expect(fenetre).to_be_visible()
    expect(fenetre.get_by_label("Texte")).to_have_value("à finir")


def test_un_lien_suivi_attend_sa_page(ecran: Ecran) -> None:
    # Comme une machine lente : React attend avant chaque morceau de son travail.
    ecran.page.add_init_script("window.setImmediate = (faire) => setTimeout(faire, 100);")
    ecran.entrer(ADMINISTRATEUR)
    ecran.suivre("Journal")
    assert ecran.page.url.endswith("/journal/")
