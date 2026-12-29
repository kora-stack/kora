"""Phrases que les scénarios de tous les modules peuvent employer.

Un scénario est écrit en français dans un fichier « scenarios.feature ». Ici, chaque phrase
commune est reliée à ce qu'elle fait dans l'application. Celles qui parlent d'un module,
comme « Koffi ajoute une facture », sont à côté de ses scénarios.

Example:
    Un scénario qui n'emploie que ces phrases et celles du module « Factures »::

        Scénario: Un lecteur n'ajoute rien
          Étant donné que Koffi est lecteur
          Quand Koffi ajoute une facture
          Alors la demande est refusée, faute de droit
"""

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pytest_bdd import given, parsers, then
from pytest_bdd.gherkin_parser import Child, Scenario, get_gherkin_document
from pytest_bdd.parser import Feature, Step

from app.droits.modeles import ADMINISTRATEUR, LECTEUR, MEMBRE
from app.erreurs import DEJA_PRIS, MODIFIE, VERROU
from app.modules.registre import MODULES
from tests.fichiers import envoyer
from tests.scene import Scene, connecter

QUI = r"(?P<nom>[\w-]+)"
"""Nom d'une personne, dans une phrase."""

UN_CHAMP = r"«\s([^«»]+)\s» vaut «([^«»]*)»"
DONT = rf"(?P<choix> dont {UN_CHAMP}(?:(?:,| et) {UN_CHAMP})*)?"
"""Fin de phrase facultative, qui choisit la valeur d'un ou plusieurs champs, comme
« dont « Numéro » vaut « F-1 » et « Montant » vaut « 12,50 » ». « » laisse le champ vide."""

ROLES = {
    "administrateur": ADMINISTRATEUR,
    "administratrice": ADMINISTRATEUR,
    "membre": MEMBRE,
    "lecteur": LECTEUR,
    "lectrice": LECTEUR,
}
"""Rôle de chaque mot."""

REFUS = {
    "faute de droit": (403, "kora:droit-necessaire"),
    "car la fiche n'existe pas": (404, None),
    "car la fiche a changé entre-temps": (409, MODIFIE),
    # Elle attend une validation, ou l'a reçue.
    "car la fiche ne change plus": (409, VERROU),
    # Un champ unique ne reçoit jamais deux fois la même valeur.
    "car cette valeur est déjà prise": (409, DEJA_PRIS),
}
"""Réponse attendue pour chaque raison : son numéro, et son type s'il en a un."""


class Histoire:
    """Ce qui s'est passé depuis le début du scénario.

    Attributes:
        vues: Ce que chaque personne a sous les yeux depuis qu'elle a consulté la fiche.
        ajouts: Nombre de fiches ajoutées, pour que la suivante soit différente.
    """

    vues: dict[str, dict[str, Any]]
    ajouts: int

    def __init__(self, scene: Scene, portes: ExitStack) -> None:
        """Commence l'histoire, sans personne.

        Args:
            scene: L'application, avec ses deux clients.
            portes: Ferme à la fin les navigateurs ouverts.
        """
        self.vues = {}
        self.ajouts = 0
        self._scene = scene
        self._portes = portes
        self._visites: dict[str, TestClient] = {}
        self._ailleurs: dict[str, bool] = {}
        self._coulisses: dict[bool, TestClient] = {}
        self._fiche: dict[str, Any] | None = None
        self._reponse: Response | None = None

    def arriver(self, nom: str, role: str, *, ailleurs: bool = False) -> None:
        """Inscrit une personne et la connecte, dans son propre navigateur.

        Args:
            nom: Son nom dans le scénario.
            role: Son rôle, l'un des mots de ROLES.
            ailleurs: Vrai si elle travaille chez l'autre client.
        """
        email = f"personne-{len(self._visites) + 1}@exemple.ci"
        self._visites[nom] = self._ouvrir(email, choisir(role, ROLES), nom, ailleurs)
        self._ailleurs[nom] = ailleurs

    def _ouvrir(self, email: str, role: str, nom: str, ailleurs: bool) -> TestClient:
        """Inscrit un compte et le connecte.

        Args:
            email: Son adresse.
            role: Son rôle dans le code.
            nom: Son nom.
            ailleurs: Vrai pour l'autre client.

        Returns:
            Son navigateur.
        """
        client = self._scene.globex if ailleurs else None
        self._scene.inscrire(email, role=role, nom=nom, client=client)
        # En développement, la double authentification n'est pas exigée.
        visite = self._portes.enter_context(
            self._scene.ouvrir(
                "globex" if ailleurs else "acme", modules=MODULES, developpement=True
            )
        )
        assert connecter(visite, email).status_code == 200
        return visite

    def coulisses(self, nom: str) -> TestClient:
        """Donne de quoi préparer ce que l'histoire ne raconte pas, comme le client d'une facture.

        Args:
            nom: Nom d'une personne du scénario : la préparation se fait dans son entreprise.

        Returns:
            Le navigateur d'un administrateur dont aucune phrase ne parle.
        """
        self.navigateur(nom)
        ailleurs = self._ailleurs[nom]
        if ailleurs not in self._coulisses:
            self._coulisses[ailleurs] = self._ouvrir(
                "coulisses@exemple.ci", ADMINISTRATEUR, "Coulisses", ailleurs
            )
        return self._coulisses[ailleurs]

    def navigateur(self, nom: str) -> TestClient:
        """Donne le navigateur d'une personne.

        Args:
            nom: Son nom dans le scénario.

        Returns:
            Son navigateur, où elle est connectée.
        """
        return choisir(nom, self._visites, conseil=f"Écrivez d'abord « {nom} est membre ».")

    @property
    def reponse(self) -> Response:
        """La dernière réponse de l'application.

        Returns:
            Celle que la dernière action a reçue.
        """
        if self._reponse is None:
            pytest.fail("Personne n'a encore rien demandé dans ce scénario.", pytrace=False)
        return self._reponse

    @reponse.setter
    def reponse(self, recue: Response) -> None:
        """Retient la réponse dont la suite du scénario parle.

        Args:
            recue: La réponse.
        """
        self._reponse = recue

    @property
    def fiche(self) -> dict[str, Any]:
        """La fiche dont parle le scénario, telle que l'application l'a rendue.

        Returns:
            La dernière ajoutée ou modifiée.
        """
        if self._fiche is None:
            pytest.fail("Le scénario parle d'une fiche que personne n'a ajoutée.", pytrace=False)
        return self._fiche

    @fiche.setter
    def fiche(self, rendue: dict[str, Any]) -> None:
        """Retient la fiche dont la suite du scénario parle.

        Args:
            rendue: La fiche, telle que l'application la rend.
        """
        self._fiche = rendue

    def ajouter(self, nom: str, rendue: dict[str, Any]) -> None:
        """Retient une fiche neuve : la suite du scénario parle d'elle.

        Args:
            nom: Nom de qui l'a ajoutée. Cette personne l'a sous les yeux.
            rendue: La fiche, telle que l'application la rend.
        """
        self.fiche = rendue
        self.ajouts += 1
        # Ce que les autres avaient sous les yeux était la fiche d'avant.
        self.vues = {nom: rendue}

    def demander(self, nom: str, adresse: str) -> Any:  # noqa: ANN401
        """Lit une adresse avec le navigateur d'une personne, pour contrôler un résultat.

        Args:
            nom: Son nom dans le scénario.
            adresse: Ce qu'elle regarde.

        Returns:
            Ce que l'application rend. Un refus fait échouer le test.
        """
        recue = self.navigateur(nom).get(adresse)
        if not recue.is_success:
            pytest.fail(f"{nom} ne peut pas le voir : demande {decrire(recue)}", pytrace=False)
        return recue.json()

    def version(self, nom: str) -> dict[str, int]:
        """Donne la version qu'une personne a sous les yeux.

        Args:
            nom: Son nom dans le scénario.

        Returns:
            Celle qu'elle a consultée, ou la dernière si elle n'a rien consulté.
        """
        return {"version": self.vues.get(nom, self.fiche)["version"]}


def choisir[T](mot: str, connus: Mapping[str, T], *, conseil: str = "") -> T:
    """Cherche ce que désigne un mot du scénario.

    Args:
        mot: Le mot écrit.
        connus: Ce que chaque mot connu désigne.
        conseil: Que faire si le mot est inconnu.

    Returns:
        Ce qu'il désigne. Un mot inconnu fait échouer le test, avec la liste des bons.
    """
    if mot not in connus:
        liste = ", ".join(f"« {connu} »" for connu in connus) or "aucun"
        pytest.fail(
            f"« {mot} » est inconnu ici. Connus : {liste}. {conseil}".strip(), pytrace=False
        )
    return connus[mot]


JOUR_ET_HEURE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}"
"""Une date avec son heure, telle que l'API la reçoit."""


def lire(
    texte: str, exemple: object, noms: Mapping[str, str] | None = None, unite: str = ""
) -> object:
    """Lit une valeur écrite comme à l'écran, et la rend comme la page l'envoie.

    Args:
        texte: La valeur du scénario, comme « 1 250,50 », « 31/01/2026 », « 14 h 30 » ou
            « oui ».
        exemple: Une bonne valeur du même champ, qui dit son genre.
        noms: Pour un choix, ou plusieurs à cocher, le code de chaque valeur, par son nom à
            l'écran.
        unite: Pour un nombre, l'unité que la page montre à côté. Le scénario peut l'écrire ou non :
            « 12,5 kg » et « 12,5 » se lisent pareil.

    Returns:
        La valeur à envoyer. Un champ laissé vide vaut None. Ce qui ne se lit pas part tel
        quel : un scénario peut vouloir montrer que l'application le refuse.
    """
    if texte == "":
        return None
    if noms is not None:
        return plusieurs_codes(texte, noms) if isinstance(exemple, list) else noms.get(texte, texte)
    if unite:
        texte = texte.removesuffix(unite).rstrip()
    if isinstance(exemple, bool):
        return {"oui": True, "non": False}.get(texte, texte)
    # L'écran sépare les milliers par une espace.
    nombre = re.sub(r"\s", "", texte)
    if isinstance(exemple, int):
        return int(nombre) if re.fullmatch(r"-?[0-9]+", nombre) else texte
    if modele := re.fullmatch(r"[0-9]+\.([0-9]{1,6})", str(exemple)):
        decimales = len(modele[1])
        lu = re.fullmatch(rf"(-?[0-9]+)(?:[.,]([0-9]{{1,{decimales}}}))?", nombre)
        # L'écran montre « 12 » ce que l'API rend « 12.00 ».
        return texte if lu is None else f"{lu[1]}.{(lu[2] or '').ljust(decimales, '0')}"
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(exemple)):
        try:
            return datetime.strptime(texte, "%d/%m/%Y").date().isoformat()  # noqa: DTZ007
        except ValueError:
            return texte
    if re.fullmatch(JOUR_ET_HEURE, str(exemple)):
        jour, _, heure = re.sub(r"\s+(à\s+)?", " ", texte, count=1).partition(" ")
        ecrit = f"{lire(jour, '2026-01-31')}T{lire(heure, '08:00')}"
        return ecrit if re.fullmatch(JOUR_ET_HEURE, ecrit) else texte
    if re.fullmatch(r"[0-9]{2}:[0-9]{2}", str(exemple)):
        heure = re.fullmatch(r"([01]?[0-9]|2[0-3])(?::([0-5][0-9])|h([0-5][0-9])?)", nombre)
        return texte if heure is None else f"{heure[1]:0>2}:{heure[2] or heure[3] or '00'}"
    return texte


def plusieurs_codes(texte: str, noms: Mapping[str, str]) -> list[str]:
    """Lit plusieurs choix cochés, écrits comme à l'écran.

    Args:
        texte: Leurs noms, séparés par des virgules, comme « Lait, Arachide ».
        noms: Le code de chaque choix, par son nom.

    Returns:
        Leurs codes. Un nom inconnu part tel quel : un scénario peut vouloir montrer un refus.
    """
    return [noms.get(nom.strip(), nom.strip()) for nom in texte.split(",")]


def remplir(
    choix: str | None,
    champs: Mapping[str, str],
    exemple: Mapping[str, object],
    valeurs_des_choix: Mapping[str, Mapping[str, str]] | None = None,
    unites: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Traduit la fin de phrase DONT.

    Args:
        choix: La fin de phrase, ou None si la phrase ne choisit aucun champ.
        champs: Nom dans le code de chaque champ, par son nom à l'écran.
        exemple: Une saisie acceptée.
        valeurs_des_choix: Pour chaque champ qui est un choix, le code de ses valeurs, par leur
            nom à l'écran.
        unites: Pour chaque nombre qui en a une, son unité.

    Returns:
        Les champs à changer dans la saisie.
    """
    valeurs: dict[str, object] = {}
    for libelle, valeur in re.findall(UN_CHAMP, choix or ""):
        champ = choisir(libelle, champs)
        noms = (valeurs_des_choix or {}).get(champ)
        valeurs[champ] = lire(valeur.strip(), exemple[champ], noms, (unites or {}).get(champ, ""))
    return valeurs


def designer(
    champs: dict[str, object],
    liens: Mapping[str, Callable[[TestClient, str], str]],
    coulisses: TestClient,
) -> dict[str, object]:
    """Remplace le nom de chaque élément désigné par son identifiant.

    Une phrase dit « dont « Client » vaut « Kouassi » ». Ce client est ajouté s'il manque.

    Args:
        champs: Ce que « remplir » a lu.
        liens: Pour chaque champ qui est un lien, « designer » de la fabrique de l'autre module.
        coulisses: Le navigateur de « Histoire.coulisses ».

    Returns:
        Les champs, prêts à être envoyés.
    """
    return {
        champ: liens[champ](coulisses, str(valeur)) if champ in liens and valeur else valeur
        for champ, valeur in champs.items()
    }


def joindre(
    champs: dict[str, object], fichiers: Mapping[str, str], visite: TestClient
) -> dict[str, object]:
    """Envoie chaque fichier nommé, et le remplace par son identifiant.

    Une phrase dit « dont « Scan » vaut « page 1.pdf, page 2.pdf » ». Le contenu est inventé, du
    genre que dit l'extension.

    Args:
        champs: Ce que « remplir » a lu.
        fichiers: Pour chaque champ qui en reçoit, où ils s'envoient : « FICHIERS » de la fabrique.
        visite: Le navigateur de la personne.

    Returns:
        Les champs, prêts à être envoyés. Un champ sans fichier vaut une liste vide.
    """
    return {
        champ: [
            envoyer(visite, fichiers[champ], nom.strip())["id"]
            for nom in str(valeur or "").split(",")
            if nom.strip()
        ]
        if champ in fichiers
        else valeur
        for champ, valeur in champs.items()
    }


def relire(fichier_de_test: str) -> None:
    """Refuse les scénarios qui passeraient sans rien vérifier.

    pytest-bdd ne garde que le dernier de deux scénarios de même titre, et prend pour un
    commentaire une phrase qui commence par une minuscule. À appeler avant « scenarios ».

    Args:
        fichier_de_test: « __file__ » du test. Tous les fichiers « .feature » de son dossier
            sont relus. Un défaut arrête le test, avec le fichier et la ligne.
    """
    for fichier in sorted(Path(fichier_de_test).parent.rglob("*.feature")):
        titres: set[str] = set()
        for scenario in _scenarios(get_gherkin_document(str(fichier)).feature.children):
            place = f"{fichier.name}, ligne {scenario.location.line}"
            titre = f"le scénario « {scenario.name} »"
            if scenario.name in titres:
                pytest.fail(f"{place} : {titre} existe déjà. Changez son titre.", pytrace=False)
            titres.add(scenario.name)
            if scenario.description.strip():
                pytest.fail(
                    f"{place} : {titre} commence par une ligne qui n'est pas une phrase. "
                    "Écrivez « Étant donné », « Quand » ou « Alors », avec une majuscule.",
                    pytrace=False,
                )
            if not scenario.steps:
                pytest.fail(f"{place} : {titre} n'a aucune phrase.", pytrace=False)


def _scenarios(enfants: Iterable[Child]) -> Iterator[Scenario]:
    """Parcourt les scénarios d'un fichier, y compris ceux rangés sous une « Règle ».

    Args:
        enfants: Ce que contient le fichier, ou une règle.

    Yields:
        Chaque scénario.
    """
    for enfant in enfants:
        if enfant.scenario is not None:
            yield enfant.scenario
        if enfant.rule is not None:
            yield from _scenarios(enfant.rule.children)


def pytest_bdd_step_error(request: pytest.FixtureRequest, feature: Feature, step: Step) -> None:
    """Dit quelle phrase d'un scénario n'est pas tenue. pytest l'appelle à chaque échec.

    Args:
        request: Le test en cours.
        feature: Le fichier de scénarios.
        step: La phrase.
    """
    request.node.add_report_section("call", "phrase en échec", situer(feature, step))


def pytest_bdd_step_func_lookup_error(feature: Feature, step: Step) -> None:
    """Explique une phrase que rien ne relie à l'application. pytest l'appelle alors.

    Args:
        feature: Le fichier de scénarios.
        step: La phrase.
    """
    pytest.fail(
        f"Phrase inconnue, {situer(feature, step)}. Corrigez-la, ou reliez-la à l'application "
        "dans test_scenarios.py, à côté du scénario. Une phrase connue ne vaut parfois "
        "qu'après « Étant donné », « Quand » ou « Alors ».",
        pytrace=False,
    )


def situer(scenarios: Feature, phrase: Step) -> str:
    """Cite une phrase, avec sa place.

    Args:
        scenarios: Son fichier.
        phrase: La phrase.

    Returns:
        Par exemple « scenarios.feature, ligne 12 : « Quand Koffi ajoute une facture » ».
    """
    debut = phrase.keyword.capitalize()
    # « Étant donné qu'Awa » : rien entre l'apostrophe et le nom.
    lien = "" if debut.endswith("'") else " "
    fichier = Path(scenarios.filename).name
    return f"{fichier}, ligne {phrase.line_number} : « {debut}{lien}{phrase.name} »"


def decrire(reponse: Response) -> str:
    """Dit ce que l'application a répondu, pour une personne.

    Args:
        reponse: La réponse.

    Returns:
        Par exemple « refusée (403) : Il vous manque le droit… ».
    """
    if reponse.is_success:
        return f"acceptée ({reponse.status_code})"
    return f"refusée ({reponse.status_code}) : {reponse.text}"


@pytest.fixture
def histoire(scene: Scene) -> Iterator[Histoire]:
    """Commence l'histoire d'un scénario, sur une base neuve.

    Args:
        scene: L'application, avec ses deux clients.

    Yields:
        L'histoire. Les navigateurs ouverts sont fermés à la fin.
    """
    with ExitStack() as portes:
        yield Histoire(scene, portes)


@given(parsers.re(QUI + r" est (?P<role>\w+)(?P<ailleurs> chez un autre client)?"))
def arrive(histoire: Histoire, nom: str, role: str, ailleurs: str | None) -> None:
    """« Koffi est membre », « Fatou est administratrice chez un autre client ».

    Args:
        histoire: L'histoire en cours.
        nom: Nom de la personne.
        role: Son rôle.
        ailleurs: Fin de la phrase, si elle travaille chez l'autre client.
    """
    histoire.arriver(nom, role, ailleurs=ailleurs is not None)


@then(parsers.re(r"la fiche a été (?P<geste>ajoutée|modifiée) par " + QUI))
def faite_par(histoire: Histoire, geste: str, nom: str) -> None:
    """« la fiche a été modifiée par Koffi ».

    Args:
        histoire: L'histoire en cours.
        geste: « ajoutée » ou « modifiée ».
        nom: Nom de la personne.
    """
    auteur = histoire.fiche["suivi"][{"ajoutée": "ajoute_par", "modifiée": "modifie_par"}[geste]]
    assert auteur == nom, f"la fiche a été {geste} par {auteur}, au lieu de {nom}"


@then("la demande est acceptée")
def acceptee(histoire: Histoire) -> None:
    """« la demande est acceptée ».

    Args:
        histoire: L'histoire en cours.
    """
    assert histoire.reponse.is_success, f"attendu : acceptée ; reçu : {decrire(histoire.reponse)}"


@then(parsers.re(r"la demande est refusée, (?P<raison>.+)"))
def refusee(histoire: Histoire, raison: str) -> None:
    """« la demande est refusée, faute de droit ».

    Args:
        histoire: L'histoire en cours.
        raison: L'une de celles de REFUS.
    """
    statut, genre = choisir(raison, REFUS)
    recue = f"attendu : refusée, {raison} ; reçu : {decrire(histoire.reponse)}"
    assert histoire.reponse.status_code == statut, recue
    if genre is not None:
        assert histoire.reponse.json()["type"] == genre, recue
