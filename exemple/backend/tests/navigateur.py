"""Un vrai navigateur devant la vraie application, pour les parcours.

« kora test --navigateur » les lance : les pages compilées, servies en HTTPS par l'application
entière, sur une base créée pour l'occasion. Un test qui demande « ecran » est un parcours ;
« kora test » seul le laisse de côté. Un scénario dont une phrase demande « ecran » le dit par
« @navigateur », au-dessus de son titre.

Example:
    Un parcours, dans tests/modules/factures/test_parcours.py::

        def test_une_facture_s_ajoute(ecran: Ecran) -> None:
            ecran.entrer()
            ecran.suivre("Factures")
            ecran.cliquer("Ajouter une facture")
            ecran.remplir({"Numéro": "F-1", "Montant": "12,50"})
            ecran.cliquer("Enregistrer")
            ecran.attendre("C'est enregistré.")
"""

import re
import shutil
import socket
import threading
import time
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from playwright.sync_api import (
    ConsoleMessage,
    Locator,
    Page,
    Response,
    expect,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from pyotp.totp import TOTP
from starlette.types import ASGIApp

from app.droits.modeles import ADMINISTRATEUR
from app.modules.registre import MODULES
from app.principal import creer
from app.reglages import RACINE
from outils.navigateur import NavigateurAbsentError, ouvrir
from tests.donnees import creer_role
from tests.fichiers import corps_du_fichier
from tests.scene import MOT_DE_PASSE, Scene, connecter

PAGES = RACINE / "frontend" / "out"
"""Pages compilées, que « kora test --navigateur » refait avant les parcours."""

ARRET = 5
"""Secondes laissées aux demandes en cours quand le serveur s'arrête."""

CAPTURES = RACINE / "backend" / "captures"
"""Reçoit l'image de l'écran au moment d'un échec. git ignore ce dossier."""

ATTENTE = 10_000
"""Temps laissé à la page pour montrer ce qui est attendu, en millisecondes."""

TELEPHONE = 360
"""Largeur d'un petit téléphone, en points."""

PRET = """(attente) => Promise.race([
    navigator.serviceWorker.ready.then(() => true),
    new Promise((rendre) => setTimeout(rendre, attente, false)),
])"""
"""Attend que le navigateur ait de quoi montrer « Pas de connexion ». « wait_for_function », de
Playwright, exécuterait un texte à chaque essai, ce que les pages refusent."""

CHANGE_DE_PAGE = """(lien) => lien.origin === location.origin
    && !lien.target && !lien.hasAttribute("download") && !lien.pathname.startsWith("/api/")
    && lien.pathname + lien.search !== location.pathname + location.search"""
"""Dit si un lien ouvre une autre page de l'application : un fichier à télécharger n'en est pas."""

type Genre = Literal["button", "link"]
"""Ce sur quoi une personne clique."""


class Ecran:
    """Ce qu'une personne a sous les yeux, et ce qu'elle y fait.

    Chaque geste attend que la page soit prête, et dit en français ce qui manque.

    Attributes:
        page: La page de Playwright, pour un geste qui n'est pas ici.
    """

    page: Page

    def __init__(self, page: Page, scene: Scene) -> None:
        """Prépare l'écran.

        Args:
            page: Une page vide du navigateur.
            scene: L'application, avec ses deux clients.
        """
        self.page = page
        self._scene = scene
        self._personnes = 0
        self._coulisses = 0
        self._telephone = False

    def entrer(self, role: str | None = None) -> None:
        """Inscrit une personne chez « acme », et la connecte par la page de connexion.

        Appelée une seconde fois, elle remplace la personne par une autre.

        Args:
            role: Son rôle, comme LECTEUR (app/droits/modeles.py). Sans rien, elle a tous les
                droits de tous les modules. Si le rôle exige la double authentification, elle
                active d'abord son téléphone.
        """
        __tracebackhide__ = True
        self._personnes += 1
        # Une personne de plus dans le même parcours : celle d'avant est déconnectée. Sa page est
        # quittée d'abord : sans session, elle partirait d'elle-même en pleine connexion.
        self.page.goto("about:blank")
        self.page.context.clear_cookies()
        email = f"parcours-{self._personnes}@exemple.ci"
        self._scene.inscrire(email, role=role or self._role_entier())
        self.page.goto("/connexion/")
        self.remplir({"Adresse e-mail": email, "Mot de passe": MOT_DE_PASSE})
        self.cliquer("Se connecter")
        self.attendre("Se déconnecter")
        # La page y mène d'elle-même qui n'a pas encore la double authentification exigée.
        if self.page.url.endswith("/compte/"):
            self._activer_le_telephone()

    @contextmanager
    def coulisses(self) -> Generator[TestClient]:
        """Donne de quoi préparer ce que le parcours ne montre pas, comme le client d'une facture.

        Yields:
            Un navigateur simulé chez « acme », où un administrateur est connecté.
        """
        self._coulisses += 1
        email = f"coulisses-{self._coulisses}@exemple.ci"
        self._scene.inscrire(email, role=ADMINISTRATEUR)
        with self._scene.ouvrir(modules=MODULES, developpement=True) as visite:
            connecter(visite, email)
            yield visite

    def _activer_le_telephone(self) -> None:
        """Active la double authentification sur la page du compte, puis revient à l'accueil."""
        __tracebackhide__ = True
        self.cliquer("Activer")
        secret = self.page.get_by_text(re.compile(r"^([A-Z2-7]{4} ?)+$")).inner_text()
        # Le code des trente secondes à venir : l'application l'accepte déjà, et il n'expire
        # pas pendant qu'on le tape.
        code = TOTP("".join(secret.split())).at(datetime.now(UTC) + timedelta(seconds=30))
        self.remplir({"Code du téléphone": code})
        self.cliquer("Activer")
        self.cliquer("J'ai gardé mes codes")
        self.suivre("Retour à l'application")
        # La page du compte montre aussi « Se déconnecter » : c'est l'adresse qui dit l'arrivée.
        self.page.wait_for_url(lambda adresse: not adresse.endswith("/compte/"))
        self.attendre("Se déconnecter")

    def _role_entier(self) -> str:
        """Crée un rôle qui a tous les droits de tous les modules.

        Returns:
            Son identifiant.
        """
        droits = [droit.nom for module in MODULES for droit in module.droits]
        nom = f"Parcours {self._personnes}"
        return self._scene.faire(lambda base: creer_role(base, self._scene.acme, nom, *droits))

    def suivre(self, nom: str) -> None:
        """Clique sur un lien, et attend la page où il mène.

        Sur un téléphone, celui d'une page rangée sous « Plus » est cherché là.

        Args:
            nom: Son texte, en entier.
        """
        __tracebackhide__ = True
        if self._telephone:
            self._ouvrir_plus(nom)
        lien = self._trouver("link", nom)
        depart = self.page.url
        change = lien.evaluate(CHANGE_DE_PAGE)
        lien.click()
        if change:
            self._arriver(depart)

    def _arriver(self, depart: str) -> None:
        """Attend d'avoir quitté une page : le geste suivant viserait encore l'ancienne.

        Args:
            depart: Son adresse.
        """
        # La page d'un projet peut retenir la personne, pour lui poser une question. Le geste
        # suivant dira alors ce qui est à l'écran.
        with suppress(PlaywrightTimeoutError):
            self.page.wait_for_url(
                lambda adresse: adresse != depart, wait_until="commit", timeout=ATTENTE
            )

    def _ouvrir_plus(self, nom: str) -> None:
        """Ouvre « Plus », en bas d'un téléphone, si un lien n'est pas déjà à l'écran.

        Args:
            nom: Son texte, en entier.
        """
        lien = self.page.get_by_role("link", name=nom, exact=True)
        plus = self.page.get_by_role("navigation", name="Pages").get_by_role("button")
        if not self._parait(lien.or_(plus).first) or lien.count():
            return
        plus.click()
        fenetre = self.page.get_by_role("dialog", name="Autres pages")
        # Cherché dans la fenêtre seulement : il a pu arriver derrière elle, avec la page.
        dedans = fenetre.get_by_role("link", name=nom, exact=True)
        if self._parait(fenetre) and not dedans.count():
            # Une autre page peut arriver à cet instant et emporter la fenêtre : un clic ordinaire
            # attendrait un bouton disparu, et Échap fermerait autre chose sur la nouvelle page.
            fermer = fenetre.get_by_role("button", name="Fermer")
            fermer.evaluate_all("(boutons) => boutons.forEach((bouton) => bouton.click())")

    def cliquer(self, nom: str) -> None:
        """Clique sur un bouton.

        Args:
            nom: Son texte, en entier. Celui d'un bouton sans texte est ce qu'un lecteur
                d'écran dit, comme « Modifier F-1 ».
        """
        __tracebackhide__ = True
        self._trouver("button", nom).click()

    def _trouver(self, genre: Genre, nom: str) -> Locator:
        """Attend un bouton ou un lien.

        Args:
            genre: L'un ou l'autre.
            nom: Son texte, en entier.

        Returns:
            Le seul de ce nom ou, si une fenêtre est ouverte, celui de la fenêtre.

        Raises:
            AssertionError: Aucun ne porte ce nom, ou plusieurs.
        """
        __tracebackhide__ = True
        cibles = self.page.get_by_role(genre, name=nom, exact=True)
        mot = "bouton" if genre == "button" else "lien"
        if not self._parait(cibles.first):
            autres = self.page.get_by_role(genre).all()
            noms = [f"« {texte} »" for autre in autres if (texte := _nommer(autre))]
            choix = ", ".join(noms) or "aucun"
            raise AssertionError(f"« {nom} » : aucun {mot} de ce nom. À l'écran : {choix}")
        self._tenir()
        if cibles.count() > 1:
            fenetre = self.page.get_by_role("dialog").last
            dedans = fenetre.get_by_role(genre, name=nom, exact=True)
            if dedans.count() != 1:
                raise AssertionError(f"« {nom} » : plusieurs {mot}s portent ce nom")
            return dedans
        return cibles

    def remplir(self, saisie: Mapping[str, str], dans: str = "") -> None:
        """Remplit des champs.

        Args:
            saisie: La valeur de chaque champ, par son nom à l'écran, sans « (facultatif) ».
                Une date s'écrit « 31/01/2026 ». Un nombre se donne avec son unité, comme dans
                la liste : « 12,5 kg » remplit le champ « Poids (kg) », nommé « Poids ».
                Une case à cocher vaut « oui » ou « non ». Une liste vaut le texte du choix, et
                des cases réunies sous un titre, les textes à cocher : « Lait, Arachide ». Un
                lien vaut le nom de l'élément, qui existe déjà. Des fichiers valent leurs
                noms, « page 1.pdf, page 2.pdf » : leur contenu est inventé.
            dans: Titre de la ligne qui les contient, comme « Billet 1 » : chaque ligne d'un
                élément a les mêmes champs. Sans rien, toute la page.

        Raises:
            AssertionError: Aucun champ ne porte ce nom, ou plusieurs.
        """
        __tracebackhide__ = True
        cadre = self.page.get_by_role("group", name=dans, exact=True) if dans else self.page
        for nom, valeur in saisie.items():
            # Une liste ou une fenêtre peut porter le même nom qu'un champ.
            # Une case parmi d'autres aussi : son nom dans la page a un « = », « allergies=autre ».
            champs = cadre.locator('input:not([name*="="]), select, textarea')
            seul, unite = _separer_l_unite(valeur)
            en_unite = champs.and_(self._nomme(f"{nom} ({unite})"))
            champ = champs.and_(self._nomme(nom))
            if unite:
                champ = champ.or_(en_unite)
            # Des cases réunies sous un titre, que le navigateur nomme par ce titre.
            groupe = cadre.get_by_role("group", name=nom, exact=True).or_(
                cadre.get_by_role("group", name=f"{nom} (facultatif)", exact=True)
            )
            if self._parait(champ.or_(groupe).first) and not champ.count():
                _cocher_parmi(groupe.first, valeur)
                continue
            if not champ.count():
                noms = ", ".join(f"« {texte} »" for texte in self._libelles()) or "aucun"
                raise AssertionError(f"« {nom} » : aucun champ de ce nom. À l'écran : {noms}")
            if champ.count() > 1:
                raise AssertionError(f"« {nom} » : plusieurs champs portent ce nom")
            _ecrire(champ, seul if unite and en_unite.count() else valeur)

    def _nomme(self, nom: str) -> Locator:
        """Trouve ce qui porte un nom, même suivi de « (facultatif) ».

        Args:
            nom: Son nom à l'écran.

        Returns:
            Ce qui le porte.
        """
        return self.page.get_by_label(nom, exact=True).or_(
            self.page.get_by_label(f"{nom} (facultatif)", exact=True)
        )

    def _libelles(self) -> list[str]:
        """Donne les noms des champs à l'écran.

        Returns:
            Les noms, dans l'ordre de la page.
        """
        textes = self.page.locator("label:visible").all_inner_texts()
        return [" ".join(texte.split()) for texte in textes]

    def attendre(self, texte: str) -> None:
        """Attend qu'un texte soit à l'écran.

        Args:
            texte: Le texte, ou une partie. Les espaces et les retours à la ligne se valent.

        Raises:
            AssertionError: Il n'y est pas ; le message donne ce qui y est.
        """
        __tracebackhide__ = True
        if not self._parait(self.page.get_by_text(texte).filter(visible=True).first):
            raise AssertionError(f"« {texte} » n'est pas à l'écran. {self._montrer()}")
        self._tenir()

    def ne_plus_voir(self, texte: str) -> None:
        """Attend qu'un texte ne soit plus à l'écran.

        Args:
            texte: Le texte, ou une partie.

        Raises:
            AssertionError: Il y est encore.
        """
        __tracebackhide__ = True
        try:
            expect(self.page.get_by_text(texte).filter(visible=True)).to_have_count(
                0, timeout=ATTENTE
            )
        except AssertionError:
            raise AssertionError(f"« {texte} » est encore à l'écran. {self._montrer()}") from None

    def recharger(self) -> None:
        """Ouvre la page à nouveau : ce qui n'est pas vraiment enregistré disparaît."""
        self.page.reload()

    def lire(self, valeurs: Mapping[str, str]) -> None:
        """Contrôle ce que la liste montre pour un élément.

        Args:
            valeurs: La valeur attendue de chaque champ, par son nom à l'écran. Celui qui nomme
                l'élément n'a pas de nom affiché : contrôlez-le par « attendre ».

        Raises:
            AssertionError: Un champ n'y est pas, ou a une autre valeur.
        """
        __tracebackhide__ = True
        for nom, valeur in valeurs.items():
            titre = self.page.locator("dt").get_by_text(f"{nom} :", exact=True)
            lus = self.page.locator("dl > *").filter(has=titre, visible=True).locator("dd")
            # « 14 h 30 » : les espaces de l'écran sont insécables.
            exact = re.compile(rf"^\s*{r'\s'.join(map(re.escape, valeur.split()))}\s*$")
            if not self._parait(lus.filter(has_text=exact).first):
                vus = ", ".join(f"« {texte} »" for texte in lus.all_inner_texts()) or "rien"
                raise AssertionError(f"« {nom} » : « {valeur} » attendu, la liste montre {vus}")

    def chercher(self, texte: str) -> None:
        """Tape un texte dans la recherche de la liste, à la place du précédent.

        Args:
            texte: Le texte.

        Raises:
            AssertionError: La page n'a pas de recherche.
        """
        __tracebackhide__ = True
        recherche = self.page.get_by_role("searchbox")
        if not self._parait(recherche.first):
            raise AssertionError(f"aucune recherche sur cette page. {self._montrer()}")
        recherche.first.fill(texte)

    def passer_au_telephone(self) -> None:
        """Continue sur un petit téléphone, jusqu'à la fin du parcours.

        La page tient alors dans l'écran, et chaque geste suivant le contrôle de nouveau : un
        bouton caché ou un texte trop large sur un téléphone fait échouer le parcours.
        """
        __tracebackhide__ = True
        self._telephone = True
        self.page.set_viewport_size({"width": TELEPHONE, "height": 740})
        self._tenir()

    @contextmanager
    def sans_connexion(self) -> Generator[None]:
        """Coupe le réseau de l'appareil, le temps d'un bloc « with ».

        Example:
            ::

                with ecran.sans_connexion():
                    ecran.recharger()
                    ecran.attendre("Pas de connexion")
                ecran.attendre("Se déconnecter")

        Yields:
            Rien.

        Raises:
            AssertionError: L'application n'a pas posé cette page : elle est éteinte
                (INSTALLABLE, dans app/projet.py), ou le projet a la sienne.
        """
        # La page se règle après la connexion : sans son veilleur, le navigateur montrerait la
        # sienne.
        if not self.page.evaluate(PRET, ATTENTE):
            raise AssertionError("le navigateur n'a pas reçu la page « Pas de connexion »")
        self.page.context.set_offline(True)
        try:
            yield
        finally:
            self.page.context.set_offline(False)

    def _tenir(self) -> None:
        """Contrôle que rien ne dépasse de la page, si le parcours est sur un téléphone.

        Raises:
            AssertionError: La page est trop large.
        """
        __tracebackhide__ = True
        # Sur un ordinateur, rien n'est demandé : la page est peut-être en train d'en ouvrir une
        # autre.
        if not self._telephone:
            return
        largeur = self.page.evaluate("document.documentElement.scrollWidth")
        if largeur > TELEPHONE:
            depasse = largeur - TELEPHONE
            raise AssertionError(f"sur un téléphone, la page dépasse de {depasse} points de côté")

    def _parait(self, cible: Locator) -> bool:
        """Attend que quelque chose soit visible.

        Args:
            cible: Ce qui est attendu.

        Returns:
            Faux si ATTENTE est passé.
        """
        try:
            expect(cible).to_be_visible(timeout=ATTENTE)
        except AssertionError:
            return False
        return True

    def _montrer(self) -> str:
        """Donne le texte de l'écran, pour expliquer un échec.

        Returns:
            Le texte, coupé s'il est long.
        """
        texte = " ".join(self.page.locator("body").inner_text().split())
        return f"L'écran dit : « {texte[:400]}{'…' if len(texte) > 400 else ''} »"


def _nommer(cible: Locator) -> str:
    """Donne le nom d'un bouton ou d'un lien.

    Args:
        cible: Le bouton ou le lien.

    Returns:
        Le nom, sur une ligne.
    """
    return " ".join((cible.get_attribute("aria-label") or cible.inner_text()).split())


def _ecrire(champ: Locator, valeur: str) -> None:
    """Remplit un champ selon son genre.

    Args:
        champ: Le champ.
        valeur: Sa valeur, écrite comme à l'écran.

    Raises:
        AssertionError: Une case à cocher reçoit autre chose que « oui » ou « non », ou une
            liste, un choix qu'elle ne propose pas.
    """
    __tracebackhide__ = True
    if champ.get_attribute("role") == "combobox":
        _choisir(champ, valeur)
        return
    match champ.evaluate("(champ) => champ.type"):
        case "checkbox":
            if valeur not in ("oui", "non"):
                raise AssertionError(f"« {valeur} » : une case vaut « oui » ou « non »")
            champ.set_checked(valeur == "oui")
        case "file":
            _joindre(champ, [nom.strip() for nom in valeur.split(",")])
        case "select-one":
            proposes = champ.locator("option").all_inner_texts()
            if valeur not in proposes:
                liste = ", ".join(f"« {propose} »" for propose in proposes)
                raise AssertionError(f"« {valeur} » n'est pas dans la liste, qui propose : {liste}")
            champ.select_option(label=valeur)
        case "date":
            # Le navigateur écrit une date comme le pays le veut, et la reçoit en année-mois-jour.
            champ.fill(re.sub(r"^(\d\d)/(\d\d)/(\d{4})$", r"\3-\2-\1", valeur))
        case "time":
            champ.fill(_en_heure(valeur))
        case "datetime-local":
            jour, _, heure = valeur.partition(" à ")
            champ.fill(
                re.sub(r"^(\d\d)/(\d\d)/(\d{4})$", r"\3-\2-\1", jour) + f"T{_en_heure(heure)}"
            )
        case _:
            champ.fill(valeur)


def _cocher_parmi(groupe: Locator, valeur: str) -> None:
    """Coche des cases réunies sous un titre, et décoche les autres.

    Args:
        groupe: Les cases.
        valeur: Les textes à cocher, séparés par des virgules. Vide : aucune.

    Raises:
        AssertionError: Un texte n'est celui d'aucune case.
    """
    __tracebackhide__ = True
    voulus = [texte.strip() for texte in valeur.split(",") if texte.strip()]
    cases = groupe.get_by_role("checkbox")
    textes = [" ".join(t.split()) for t in groupe.locator("label").all_inner_texts()]
    for voulu in voulus:
        if voulu not in textes:
            liste = ", ".join(f"« {texte} »" for texte in textes)
            raise AssertionError(f"« {voulu} » n'est pas à cocher. Les cases sont : {liste}")
    for rang, texte in enumerate(textes):
        cases.nth(rang).set_checked(texte in voulus)


def _separer_l_unite(valeur: str) -> tuple[str, str]:
    """Sépare un nombre de ce qui le suit.

    Args:
        valeur: Ce qui est écrit, comme « 12,5 kg ».

    Returns:
        Le nombre et son unité. La même valeur et un texte vide si ce n'est pas un nombre suivi
        d'une unité.
    """
    lu = re.fullmatch(r"(-?\d[\d\s]*(?:,\d+)?)\s([^\d\s].*)", valeur)
    return (lu[1], lu[2]) if lu else (valeur, "")


def _en_heure(ecrite: str) -> str:
    """Change une heure de l'écran en celle que reçoit le navigateur.

    Args:
        ecrite: L'heure, comme « 8 h 05 ».

    Returns:
        La même, comme « 08:05 ».
    """
    return re.sub(r"^(\d{1,2})\s*h\s*(\d\d)$", lambda lu: f"{lu[1]:0>2}:{lu[2]}", ecrite)


def _joindre(champ: Locator, noms: Sequence[str]) -> None:
    """Choisit des fichiers inventés, et attend qu'ils soient arrivés.

    Args:
        champ: Le champ.
        noms: Leurs noms. L'extension choisit le contenu.

    Raises:
        AssertionError: Un fichier n'est pas arrivé. La page dit pourquoi à côté de son nom.
    """
    __tracebackhide__ = True
    # La page demande d'abord à l'API ce que le champ accepte.
    expect(champ).to_have_attribute("aria-disabled", "false", timeout=ATTENTE)
    corps = [(nom, corps_du_fichier(nom)) for nom in noms]
    champ.set_input_files(
        [
            {"name": nom, "mimeType": envoi["headers"]["Content-Type"], "buffer": envoi["content"]}
            for nom, envoi in corps
        ]
    )
    # Deux champs peuvent recevoir le même nom : l'annonce attendue est celle de ce champ.
    cadre = champ.locator("xpath=ancestor::div[.//*[@role='status']][1]")
    dernier = cadre.get_by_text(f"« {noms[-1]} » est envoyé.", exact=True)
    try:
        expect(dernier).to_be_visible(timeout=ATTENTE)
    except AssertionError:
        vus = cadre.get_by_role("listitem").all_inner_texts()
        liste = " ; ".join(" ".join(vu.split()) for vu in vus) or "rien"
        raise AssertionError(f"« {noms[-1]} » n'est pas arrivé. La page montre : {liste}") from None


def _choisir(champ: Locator, nom: str) -> None:
    """Choisit un élément d'un autre module, comme une personne : quelques lettres, puis un clic.

    Args:
        champ: Le champ.
        nom: Nom de l'élément. Vide : le champ est vidé.

    Raises:
        AssertionError: Rien de ce nom n'est proposé.
    """
    __tracebackhide__ = True
    champ.fill(nom)
    if not nom:
        return
    # Les listes de choix du formulaire ont aussi des options.
    proposes = champ.page.get_by_role("listbox", name="Propositions").get_by_role("option")
    propose = proposes.and_(champ.page.get_by_role("option", name=nom, exact=True)).first
    try:
        expect(propose).to_be_visible(timeout=ATTENTE)
    except AssertionError:
        noms = proposes.all_inner_texts()
        liste = ", ".join(f"« {autre} »" for autre in noms) or "rien"
        raise AssertionError(f"« {nom} » n'est pas proposé. La page propose : {liste}") from None
    propose.click()


@pytest.fixture
def ecran(scene: Scene, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Ecran]:
    """Ouvre un vrai navigateur chez « acme », devant l'application et tous ses modules.

    Une erreur de la page, ou une panne du serveur, fait échouer le parcours, même si tout le
    reste est juste.

    Args:
        scene: L'application, avec ses deux clients.
        tmp_path: Reçoit le certificat du serveur, et les fichiers envoyés.
        request: Le test, dont le résultat décide de garder une image.

    Yields:
        L'écran, sur une page vide.
    """
    if not request.config.getoption("--navigateur"):
        pytest.fail(
            "C'est un parcours : écrivez « @navigateur » au-dessus du scénario, ou"
            " « @pytest.mark.navigateur » au-dessus du test, puis « kora test --navigateur ».",
            pytrace=False,
        )
    if not (PAGES / "index.html").is_file():
        pytest.fail(
            "Les pages ne sont pas compilées : lancez « kora test --navigateur ».", pytrace=False
        )
    # Comme l'application livrée, elle a un dossier pour les fichiers reçus.
    donnees = tmp_path / "donnees"
    donnees.mkdir()
    application = creer(replace(scene.reglages, front=PAGES, donnees=donnees))
    defauts: list[str] = []
    try:
        with (
            _servir(application, tmp_path) as port,
            sync_playwright() as playwright,
            ouvrir(playwright) as (_, navigateur),
        ):
            # Un contexte, et non « new_page » : un parcours peut ainsi ouvrir un second onglet.
            contexte = navigateur.new_context(
                base_url=f"https://acme.exemple.ci:{port}",
                locale="fr-FR",
                timezone_id="UTC",
                # Le certificat ne sert qu'à ce test : personne ne le connaît.
                ignore_https_errors=True,
            )
            page = contexte.new_page()
            page.set_default_timeout(ATTENTE)
            _surveiller(page, defauts)
            yield Ecran(page, scene)
            if request.node.stash.get(ECHEC, False):
                CAPTURES.mkdir(exist_ok=True)
                page.screenshot(path=_image(request.node), full_page=True)
    except NavigateurAbsentError as erreur:
        pytest.fail(f"{erreur} ; lancez « kora test --navigateur ».", pytrace=False)
    if defauts:
        pytest.fail("La page a rencontré des erreurs : " + " ; ".join(defauts), pytrace=False)


def _surveiller(page: Page, defauts: list[str]) -> None:
    """Retient les erreurs de la page et les pannes du serveur.

    Args:
        page: La page.
        defauts: Reçoit une phrase par erreur.
    """

    def ecouter(ligne: ConsoleMessage) -> None:
        """Lit la console du navigateur.

        Args:
            ligne: Une ligne de la console.
        """
        # Le navigateur y écrit aussi chaque refus voulu de l'API.
        if ligne.type == "error" and not ligne.text.startswith("Failed to load resource"):
            defauts.append(ligne.text)

    def lire(reponse: Response) -> None:
        """Lit une réponse du serveur.

        Args:
            reponse: La réponse.
        """
        # La page « Pas de connexion » vient du navigateur, et non du serveur.
        if reponse.status >= 500 and reponse.status_text != "Pas de connexion":
            defauts.append(f"{reponse.request.method} {reponse.url} répond {reponse.status}")

    page.on("pageerror", lambda erreur: defauts.append(erreur.message))
    page.on("console", ecouter)
    page.on("response", lire)


@contextmanager
def _servir(application: ASGIApp, dossier: Path) -> Generator[int]:
    """Sert l'application en HTTPS, sur un port libre de ce poste.

    En HTTPS comme chez un client : le cookie de session ne part pas autrement.

    Args:
        application: L'application.
        dossier: Reçoit le certificat.

    Yields:
        Le port.
    """
    certificat = _certifier(dossier)
    serveur = uvicorn.Server(
        uvicorn.Config(
            application,
            ssl_certfile=certificat,
            server_header=False,
            log_config=None,
            # Sous Windows, la boucle ordinaire oublie parfois de fermer une connexion TLS que le
            # navigateur a coupée en partant : l'arrêt l'attendrait sans fin.
            loop="asyncio:SelectorEventLoop",
            timeout_graceful_shutdown=ARRET,
        )
    )
    with socket.create_server(("127.0.0.1", 0)) as ecoute:
        fil = threading.Thread(target=serveur.run, args=([ecoute],), daemon=True)
        fil.start()
        try:
            while not serveur.started:
                assert fil.is_alive(), "l'application ne démarre pas"
                time.sleep(0.02)
            yield ecoute.getsockname()[1]
        finally:
            serveur.should_exit = True
            fil.join(3 * ARRET)
            assert not fil.is_alive(), "l'application ne s'arrête pas"


def _certifier(dossier: Path) -> Path:
    """Crée un certificat valable une heure.

    Args:
        dossier: Le dossier qui le reçoit.

    Returns:
        Le fichier, avec le certificat et sa clé.
    """
    cle = ec.generate_private_key(ec.SECP256R1())
    nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "exemple.ci")])
    debut = datetime.now(UTC)
    certificat = (
        x509.CertificateBuilder()
        .subject_name(nom)
        .issuer_name(nom)
        .public_key(cle.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(debut - timedelta(minutes=5))
        .not_valid_after(debut + timedelta(hours=1))
        .sign(cle, hashes.SHA256())
    )
    fichier = dossier / "certificat.pem"
    fichier.write_bytes(
        certificat.public_bytes(serialization.Encoding.PEM)
        + cle.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return fichier


ECHEC = pytest.StashKey[bool]()
"""Dit si le test a échoué, pour la fin de « ecran »."""


def _image(test: pytest.Item) -> Path:
    """Donne le fichier qui reçoit l'image de l'écran d'un parcours.

    Args:
        test: Le parcours. Son module compte dans le nom : deux modules peuvent avoir un
            parcours de même nom.

    Returns:
        Le chemin du fichier.
    """
    nom = re.sub(r"\W+", "-", test.nodeid.removeprefix("tests/").replace(".py", ""))
    return CAPTURES / f"{nom.strip('-')}.png"


def _est_un_parcours(test: pytest.Item) -> bool:
    """Dit si un test se sert du navigateur.

    Args:
        test: Le test.

    Returns:
        Vrai s'il demande « ecran », ou s'il porte la marque « navigateur ».
    """
    demandes = getattr(test, "fixturenames", ())
    return "ecran" in demandes or test.get_closest_marker("navigateur") is not None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Retient qu'un parcours a échoué, et dit où est l'image de l'écran.

    Args:
        item: Le test.

    Yields:
        Rien ; pytest fait son compte rendu pendant ce temps.

    Returns:
        Le compte rendu, complété.
    """
    rendu = yield
    if rendu.when == "call" and rendu.failed and _est_un_parcours(item):
        item.stash[ECHEC] = True
        rendu.sections.append(("Image de l'écran", str(_image(item))))
    return rendu


def pytest_addoption(parser: pytest.Parser) -> None:
    """Ajoute l'option qui lance les parcours.

    Args:
        parser: Les options de pytest.
    """
    parser.addoption(
        "--navigateur", action="store_true", help="Lance les parcours dans un vrai navigateur."
    )


def pytest_configure(config: pytest.Config) -> None:
    """Déclare la marque des parcours.

    Args:
        config: Ce qui a été demandé à pytest.
    """
    config.addinivalue_line("markers", "navigateur: parcours dans un vrai navigateur")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Sépare les parcours des autres tests : une seule des deux sortes est lancée.

    Args:
        config: Ce qui a été demandé à pytest.
        items: Les tests trouvés. Ceux de l'autre sorte en sont retirés.

    Raises:
        UsageError: Il ne reste rien : la personne a choisi des tests de l'autre sorte.
    """
    voulus = config.getoption("--navigateur")
    retires = [test for test in items if _est_un_parcours(test) != voulus]
    if not retires:
        return
    if len(retires) == len(items):
        raise pytest.UsageError(
            "aucun parcours parmi ces tests : lancez-les sans « --navigateur »."
            if voulus
            else "ce sont des parcours : ajoutez « --navigateur » après « kora test »."
        )
    config.hook.pytest_deselected(items=retires)
    items[:] = [test for test in items if test not in retires]
    if voulus:
        # Les images du passage d'avant montreraient des défauts déjà corrigés.
        shutil.rmtree(CAPTURES, ignore_errors=True)
