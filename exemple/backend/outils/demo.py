"""Données de démonstration : « python -m outils.demo ».

python -m outils.demo remplir [--nombre 40] [--module factures]   ajoute des éléments inventés
python -m outils.demo effacer                                      retire ceux-là, et rien d'autre

« kora demo » lance cet outil sur la base de « kora dev », dont KORA_BASE donne l'adresse. Il n'est
pas dans l'application livrée. La réponse est en JSON : voir « Rempli » et « Efface ».

Chaque élément passe par l'API du module, au nom d'un administrateur : une valeur que la page
refuserait est refusée ici aussi. Les identifiants ajoutés sont gardés dans .kora/demo.json.

« kora » garde l'entrée de cet outil ouverte, et la ferme pour l'arrêter : l'élément en cours finit
d'être ajouté et noté. Coupé net, l'outil le laisserait dans la base sans le savoir.
"""

import argparse
import contextlib
import json
import logging
import os
import secrets
import sys
import threading
from collections.abc import Callable, Collection, Coroutine, Generator, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy.exc import DBAPIError, IntegrityError

from app import horloge
from app.base.connexion import Base
from app.base.corbeille import ouvrir_la_corbeille
from app.base.portees import sans_limite
from app.base.verrous import refus_du_verrou
from app.comptes import sessions
from app.comptes.acces import nom_du_cookie
from app.comptes.jetons import empreinte
from app.comptes.modeles import Compte, RoleDuCompte, SessionOuverte
from app.comptes.sessions import Visiteur
from app.diagnostic import expliquer
from app.droits.modeles import ADMINISTRATEUR
from app.principal import creer_api
from app.reglages import RACINE, Reglages
from outils.exemples import Champ, Tirage

NOMBRE = 40
"""Éléments ajoutés à chaque module, sans précision : une page de liste presque pleine."""

ESSAIS = 4
"""Combien de saisies différentes sont proposées pour un élément, avant de passer au suivant."""

ABANDON = 10
"""Combien d'éléments refusés de suite font croire que le module refusera tout."""

A_CHOISIR = "personnes-a-choisir"
"""Adresse, après « /api/ », des personnes de l'application."""

ENTREE = "KORA_DEMO_ENTREE"
"""Variable que pose « kora » quand il tient l'entrée de cet outil. Lancé à la main, il l'ignore."""


class DemandeRefuseeError(Exception):
    """La commande ne peut pas faire ce travail. Le message dit pourquoi, et quoi faire."""


@dataclass(frozen=True)
class ModuleAExemples:
    """Un module que cet outil sait remplir, d'après son module.json.

    Attributes:
        identifiant: Son nom dans l'adresse de l'API, comme « bons-de-commande ».
        titre: Son nom à l'écran.
        element: Nom d'un élément, comme « un bon de commande ».
        champs: Ses champs. Ses lignes, comme les billets d'une réservation, en sont un aussi.
    """

    identifiant: str
    titre: str
    element: str
    champs: tuple[Champ, ...]

    @property
    def cibles(self) -> set[str]:
        """Identifiants des modules que désignent ses champs, et ceux de ses lignes."""
        return {c.cible for champ in self.champs for c in (champ, *champ.champs) if c.cible}

    @property
    def table(self) -> str:
        """Nom de sa table et de son dossier."""
        return self.identifiant.replace("-", "_")


@dataclass
class Rempli:
    """Ce que « remplir » a fait d'un module.

    Attributes:
        module: Son nom à l'écran.
        ajoutes: Combien d'éléments ont été ajoutés.
        presents: Combien d'exemples y étaient déjà.
        raison: Pourquoi il en manque. Vide si tout est là.
    """

    module: str
    ajoutes: int = 0
    presents: int = 0
    raison: str = ""


@dataclass
class Efface:
    """Ce que « effacer » a fait d'un module.

    Attributes:
        module: Son nom à l'écran.
        retires: Combien d'exemples ont été retirés, corbeille comprise.
        gardes: Combien restent, parce qu'un autre élément les désigne.
        tenus: Combien restent, parce qu'ils sont envoyés pour validation, ou validés.
        raison: Pourquoi rien n'a pu être fait. Vide sinon.
    """

    module: str
    retires: int = 0
    gardes: int = 0
    tenus: int = 0
    raison: str = ""


@dataclass
class Carnet:
    """Ce que cet outil a ajouté, pour pouvoir le retirer.

    Les identifiants sont rangés par client, qui n'est pas le même d'une base à l'autre : passer de
    Docker à PostgreSQL installé ne mélange rien.

    Attributes:
        fichier: Où il est gardé.
        client: Client des exemples.
    """

    fichier: Path
    client: UUID
    _tout: dict[str, dict[str, list[str]]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Lit le fichier. Absent, le carnet est vide.

        Raises:
            DemandeRefuseeError: Il ne se lit pas.
        """
        self._tout = {}
        with contextlib.suppress(FileNotFoundError):
            try:
                lu = json.loads(self.fichier.read_text("utf-8"))
                self._tout = {
                    client: {nom: [str(UUID(id)) for id in ids] for nom, ids in modules.items()}
                    for client, modules in lu.items()
                }
            except (ValueError, AttributeError, TypeError) as erreur:
                raise DemandeRefuseeError(
                    f"{self.fichier}, qui dit quels éléments sont des exemples, ne se lit plus. "
                    "Remettez-le comme avant ; ou effacez-le, et retirez vous-même les exemples "
                    "déjà ajoutés."
                ) from erreur

    def lire(self, module: str) -> list[str]:
        """Donne les éléments ajoutés à un module.

        Args:
            module: Son identifiant.

        Returns:
            Leurs identifiants, du premier au dernier.
        """
        return list(self._tout.get(str(self.client), {}).get(module, ()))

    def modules(self) -> list[str]:
        """Donne les modules où des éléments ont été ajoutés.

        Returns:
            Leurs identifiants.
        """
        return list(self._tout.get(str(self.client), {}))

    def ecrire(self, module: str, elements: Iterable[str]) -> None:
        """Remplace ce qui est noté pour un module, et enregistre le carnet.

        Args:
            module: Son identifiant.
            elements: Identifiants de ses éléments. Aucun : le module est oublié.
        """
        du_client = self._tout.setdefault(str(self.client), {})
        du_client[module] = list(elements)
        if not du_client[module]:
            del du_client[module]
        self.fichier.parent.mkdir(exist_ok=True)
        # Écrit à côté, puis mis à sa place : une coupure ne laisse pas la moitié d'un carnet.
        brouillon = self.fichier.with_suffix(".tmp")
        brouillon.write_text(json.dumps(self._tout, indent=1), "utf-8")
        brouillon.replace(self.fichier)


@dataclass(frozen=True)
class Visite:
    """L'application, ouverte par un administrateur le temps de la commande.

    Attributes:
        api: L'API, avec tous ses modules.
        navigateur: De quoi lui envoyer des demandes, au nom de cet administrateur.
        client: Le client par défaut, celui que « kora dev » montre.
        carnet: Ce qui a été ajouté chez lui.
        arret: Posé quand la commande doit s'arrêter après l'élément en cours.
    """

    api: FastAPI
    navigateur: TestClient
    client: UUID
    carnet: Carnet
    arret: threading.Event

    def faire[T](self, travail: Callable[[Base], Coroutine[Any, Any, T]]) -> T:
        """Fait un travail dans la base, avec le compte de l'application.

        Args:
            travail: Fonction asynchrone qui reçoit la base.

        Returns:
            Ce que le travail rend.
        """
        return _faire(self.navigateur, self.api, travail)


def _faire[T](
    navigateur: TestClient, api: FastAPI, travail: Callable[[Base], Coroutine[Any, Any, T]]
) -> T:
    """Fait un travail là où tourne l'application : ses connexions ne servent pas ailleurs.

    Args:
        navigateur: Navigateur ouvert sur l'API.
        api: L'API.
        travail: Fonction asynchrone qui reçoit la base.

    Returns:
        Ce que le travail rend.

    Raises:
        RuntimeError: Le navigateur n'est pas ouvert.
    """
    if navigateur.portal is None:
        raise RuntimeError("le navigateur n'est pas ouvert")
    return navigateur.portal.call(travail, cast("Base", api.state.base))


@contextlib.contextmanager
def visiter(adresse: str, racine: Path, arret: threading.Event) -> Generator[Visite]:
    """Ouvre l'application en administrateur, et referme sa session ensuite.

    Args:
        adresse: Adresse de la base, avec le compte de l'application.
        racine: Dossier du projet.
        arret: Posé pour arrêter la commande après l'élément en cours.

    Yields:
        L'application ouverte.

    Raises:
        DemandeRefuseeError: Cette base n'est pas prête, ou personne ne s'y est encore connecté.
    """
    reglages = Reglages(
        hote="127.0.0.1",
        port=1,
        # Il ne protège rien : cette application n'écoute sur aucun port.
        secret=secrets.token_urlsafe(48),
        developpement=True,
        base=adresse,
    )
    api = creer_api(reglages)
    with TestClient(api, base_url="http://127.0.0.1", raise_server_exceptions=False) as navigateur:

        async def entrer(base: Base) -> tuple[UUID, str]:
            """Ouvre une session au nom du premier administrateur.

            Args:
                base: La base.

            Returns:
                Le client, et le jeton de la session.

            Raises:
                DemandeRefuseeError: La base n'est pas prête, ou n'a pas encore d'administrateur.
            """
            if not base.prete:
                raise DemandeRefuseeError(
                    f"La base du projet ne peut pas servir : {base.raison}. "
                    "Relancez « kora dev » : il crée les tables qui manquent, comme celle "
                    "d'un nouveau module."
                )
            client = await base.trouver_client(reglages.client_par_defaut)
            if client is None:
                raise DemandeRefuseeError(
                    f"La base n'a pas de client « {reglages.client_par_defaut} »."
                )
            async with base.session(client) as session:
                administrateur = await session.scalar(
                    sa.select(Compte)
                    .where(
                        Compte.actif,
                        Compte.mot_de_passe.is_not(None),
                        Compte.id.in_(
                            sa.select(RoleDuCompte.compte_id).where(
                                RoleDuCompte.role == ADMINISTRATEUR
                            )
                        ),
                    )
                    .order_by(Compte.id)
                    .limit(1)
                )
                if administrateur is None:
                    raise DemandeRefuseeError(
                        "Personne ne s'est encore connecté. Lancez « kora dev », ouvrez le lien "
                        "du premier compte, puis relancez cette commande."
                    )
                visiteur = Visiteur("127.0.0.1", "kora demo")
                return client, await sessions.ouvrir(
                    session, administrateur, visiteur, complete=True
                )

        client, jeton = _faire(navigateur, api, entrer)

        async def sortir(base: Base) -> None:
            """Ferme la session : la page « Mon compte » ne la montre pas ensuite.

            Args:
                base: La base.
            """
            async with base.session(client) as session:
                await session.execute(
                    sa.delete(SessionOuverte).where(SessionOuverte.jeton == empreinte(jeton))
                )

        try:
            navigateur.cookies.set(nom_du_cookie(reglages), jeton)
            carnet = Carnet(racine / ".kora" / "demo.json", client)
            yield Visite(api, navigateur, client, carnet, arret)
        finally:
            _faire(navigateur, api, sortir)


def lire_les_modules(racine: Path) -> tuple[list[ModuleAExemples], list[str]]:
    """Lit la description des modules du projet.

    Args:
        racine: Dossier du projet.

    Returns:
        Les modules, chacun après ceux que ses liens désignent. Puis les dossiers de ceux qui n'ont
        pas de module.json, que cet outil ne sait pas remplir.

    Raises:
        DemandeRefuseeError: Un module.json ne se lit pas, ou les liens tournent en rond.
    """
    lus: dict[str, ModuleAExemples] = {}
    sans_description: list[str] = []
    for paquet in sorted((racine / "backend" / "app" / "modules").glob("*/__init__.py")):
        fiche = paquet.with_name("module.json")
        if not fiche.exists():
            sans_description.append(paquet.parent.name)
            continue
        try:
            module = _lire_la_fiche(json.loads(fiche.read_text("utf-8")))
        except (ValueError, KeyError, TypeError, AttributeError) as erreur:
            raise DemandeRefuseeError(
                f"{fiche.relative_to(racine)} ne se lit pas ({type(erreur).__name__} : {erreur}). "
                "Remettez-le comme « kora module add » l'a écrit."
            ) from erreur
        lus[module.identifiant] = module
    ordre = TopologicalSorter(
        {nom: sorted(module.cibles & lus.keys() - {nom}) for nom, module in lus.items()}
    )
    try:
        return [lus[nom] for nom in ordre.static_order()], sans_description
    except CycleError as erreur:
        tour = " → ".join(erreur.args[1])
        raise DemandeRefuseeError(
            f"Les liens de ces modules tournent en rond : {tour}. Aucun ne peut être rempli le "
            "premier."
        ) from erreur


def _lire_la_fiche(dit: dict[str, Any]) -> ModuleAExemples:
    """Lit ce que dit un module.json.

    Args:
        dit: Son contenu.

    Returns:
        Le module.
    """
    return ModuleAExemples(
        dit["identifiant"],
        dit["titre"],
        dit["element"],
        (
            *_lire_les_champs(
                dit["champs"], {periode.get("fin", "") for periode in dit.get("periodes", ())}
            ),
            *(
                Champ(
                    lignes["identifiant"].replace("-", "_"),
                    lignes["titre"],
                    "lignes",
                    element=lignes["element"],
                    champs=_lire_les_champs(lignes["champs"]),
                    une_fois=lignes.get("une_fois", ""),
                )
                for lignes in dit.get("lignes", ())
            ),
        ),
    )


def _lire_les_champs(
    dits: Sequence[dict[str, Any]], finissent: Collection[str] = ()
) -> tuple[Champ, ...]:
    """Lit les champs d'un module, ou ceux de ses lignes.

    Args:
        dits: Ce que module.json dit de chacun.
        finissent: Noms de ceux qui finissent une période.

    Returns:
        Les champs, sans les codes des choix.
    """
    return tuple(
        Champ(
            champ["nom"],
            champ["libelle"],
            champ["type"],
            facultatif=champ.get("facultatif", False),
            cible=A_CHOISIR
            if champ["type"] == "personne"
            else champ.get("precision", "")
            if champ["type"] == "lien"
            else "",
            unite=champ.get("unite", ""),
            unique=champ.get("unique", False),
            minimum=champ.get("min", ""),
            maximum=champ.get("max", ""),
            pays=champ.get("pays"),
            forme=champ.get("forme", ""),
            suivie=champ.get("apres", "") or champ.get("a_partir_de", ""),
            meme_jour="a_partir_de" in champ,
            finit=champ["nom"] in finissent,
        )
        for champ in dits
    )


def remplir(visite: Visite, modules: Sequence[ModuleAExemples], nombre: int) -> list[Rempli]:
    """Complète les exemples de chaque module.

    Args:
        visite: L'application ouverte.
        modules: Les modules, chacun après ceux qu'il désigne.
        nombre: Combien d'exemples chacun doit avoir.

    Returns:
        Ce qui a été fait de chaque module, dans le même ordre. Un arrêt laisse de côté les
        suivants.
    """
    faits: list[Rempli] = []
    for module in modules:
        if visite.arret.is_set():
            break
        fait = Rempli(module.titre)
        try:
            _remplir_un_module(visite, module, nombre, fait)
        # Un module changé à la main n'arrête pas les autres.
        except Exception as erreur:
            fait.raison = _dire_la_faute(erreur)
        faits.append(fait)
    return faits


def _dire_la_faute(erreur: Exception) -> str:
    """Explique une erreur imprévue dans un module.

    Args:
        erreur: L'erreur.

    Returns:
        Son genre et son message, sur une ligne.
    """
    faute = " ".join(f"{type(erreur).__name__} : {erreur}".split())[:300]
    return (
        "Son code et son module.json ne disent pas la même chose, ou sa table n'est pas celle "
        f"qu'a créée « kora module add » ({faute})."
    )


def _remplir_un_module(visite: Visite, module: ModuleAExemples, nombre: int, fait: Rempli) -> None:
    """Complète les exemples d'un module.

    Args:
        visite: L'application ouverte.
        module: Le module.
        nombre: Combien d'exemples il doit avoir.
        fait: Reçoit ce qui a été fait, au fur et à mesure.
    """
    elements = _encore_la(visite, module)
    fait.presents = len(elements)
    if len(elements) >= nombre:
        return
    champs = _avec_leurs_codes(visite.api, module)
    liens = {cible: _a_designer(visite, cible) for cible in module.cibles}
    # Un salarié et son responsable : un exemple n'en désigne qu'un autre, ajouté avant lui.
    voisins = liens.get(module.identifiant, [])
    voisins[:] = [id for id in voisins if id in elements]
    for champ in champs:
        if champ.cible and not champ.facultatif and not liens[champ.cible]:
            fait.raison = (
                f"« {champ.libelle} » n'a rien à désigner : remplissez d'abord « {champ.cible} »."
            )
            return
    aujourd_hui = horloge.maintenant().date()
    tirage = Tirage(module.identifiant, module.element, aujourd_hui, nombre, len(elements))
    refuses = 0
    # Les exemples déjà là ont pris les premiers numéros.
    for rang in range(len(elements) + 1, nombre + 1):
        if visite.arret.is_set() or refuses == ABANDON:
            break
        for essai in range(ESSAIS):
            saisie = tirage.element_numero(rang, champs, liens, essai)
            reponse = visite.navigateur.post(f"/api/{module.identifiant}", json=saisie)
            if reponse.is_success:
                elements.append(reponse.json()["id"])
                voisins.append(elements[-1])
                # Noté tout de suite : arrêtée en chemin, la commande sait encore tout retirer.
                visite.carnet.ecrire(module.identifiant, elements)
                fait.ajoutes += 1
                refuses = 0
                break
            fait.raison = _dire_le_refus(reponse, champs)
        else:
            refuses += 1
    if len(elements) == nombre:
        fait.raison = ""


def _avec_leurs_codes(api: FastAPI, module: ModuleAExemples) -> list[Champ]:
    """Lit dans l'API les valeurs que chaque choix admet.

    Args:
        api: L'API.
        module: Le module.

    Returns:
        Les champs du module. Ses choix, et ceux de ses lignes, ont leurs codes.
    """
    decrite = api.openapi()

    def deplier(schema: Mapping[str, Any]) -> Mapping[str, Any]:
        """Suit un renvoi, et laisse de côté « ou null ».

        Args:
            schema: Description d'une valeur.

        Returns:
            Celle qui dit les codes.
        """
        for possible in schema.get("anyOf", ()):
            if possible.get("type") != "null":
                return deplier(possible)
        if renvoi := schema.get("$ref"):
            return deplier(decrite["components"]["schemas"][renvoi.rpartition("/")[2]])
        return schema

    def lire_les_codes(schema: Mapping[str, Any]) -> Sequence[str]:
        """Lit les valeurs d'un choix, ou de plusieurs à cocher.

        Args:
            schema: Description du champ.

        Returns:
            Les codes, dans l'ordre du contrat.
        """
        seul = deplier(schema)
        # Une liste de choix décrit chacun d'eux dans « items ».
        return deplier(seul.get("items", seul)).get("enum", ())

    corps = decrite["paths"][f"/api/{module.identifiant}"]["post"]["requestBody"]["content"]

    def completer(champs: Sequence[Champ], schema: Mapping[str, Any]) -> list[Champ]:
        """Donne leurs codes à des champs.

        Args:
            champs: Les champs.
            schema: Description de la saisie qui les contient.

        Returns:
            Les champs, dans le même ordre.
        """
        proprietes = deplier(schema).get("properties", {})
        return [
            replace(champ, codes=tuple(lire_les_codes(proprietes[champ.nom])))
            if champ.type in {"choix", "choix-multiple"}
            else replace(champ, champs=completer(champ.champs, proprietes[champ.nom]["items"]))
            if champ.type == "lignes"
            else champ
            for champ in champs
        ]

    return completer(module.champs, corps["application/json"]["schema"])


def _a_designer(visite: Visite, cible: str) -> list[str]:
    """Choisit ce que les liens vers un module peuvent désigner.

    Args:
        visite: L'application ouverte.
        cible: Identifiant de ce module.

    Returns:
        Les exemples qui y sont, sinon ses derniers éléments. Un exemple ajouté à côté de vraies
        saisies ne s'y accroche donc pas sans raison.
    """
    reponse = visite.navigateur.get(f"/api/{cible}", params={"nombre": 100})
    if not reponse.is_success:
        return []
    visibles = [element["id"] for element in reponse.json()["elements"]]
    exemples = set(visite.carnet.lire(cible))
    return [id for id in visibles if id in exemples] or visibles


def _dire_le_refus(reponse: Response, champs: Sequence[Champ]) -> str:
    """Écrit pourquoi le module a refusé un exemple.

    Args:
        reponse: Sa réponse.
        champs: Ses champs.

    Returns:
        La raison, avec le nom du champ à l'écran s'il est connu.
    """
    if reponse.is_server_error:
        # Une référence de support n'aide pas ici : « kora dev » montre la ligne en cause.
        return (
            "Son code s'arrête sur une erreur : ajoutez un élément dans la page, et « kora dev » "
            "dira laquelle."
        )
    # Un champ d'une ligne, « billets.0.place », se dit par son propre nom.
    libelles = {c.nom: c.libelle for champ in champs for c in (*champ.champs, champ)}
    try:
        probleme = reponse.json()
        erreurs = [
            f"« {libelles.get(nom := e['champ'].rpartition('.')[2], nom)} » : {e['message']}"
            for e in probleme.get("erreurs") or ()
        ]
        return " ".join(erreurs) or str(probleme["detail"])
    except ValueError, KeyError, TypeError, AttributeError:
        return f"le module a répondu {reponse.status_code}"


def _encore_la(visite: Visite, module: ModuleAExemples) -> list[str]:
    """Cherche lesquels des exemples d'un module sont encore dans la base.

    Args:
        visite: L'application ouverte.
        module: Le module.

    Returns:
        Leurs identifiants. Ceux de la corbeille comptent.
    """
    notes = visite.carnet.lire(module.identifiant)
    if not notes:
        return []
    table = sa.table(module.table, sa.column("id", sa.Uuid))

    async def chercher(base: Base) -> set[str]:
        """Lit la table, sans limite de droits.

        Args:
            base: La base.

        Returns:
            Les identifiants trouvés.
        """
        async with (
            base.session(visite.client) as session,
            sans_limite(session),
            ouvrir_la_corbeille(session),
        ):
            voulus = sa.select(table.c.id).where(table.c.id.in_([UUID(id) for id in notes]))
            return {str(id) for id in await session.scalars(voulus)}

    trouves = visite.faire(chercher)
    return [id for id in notes if id in trouves]


def effacer(visite: Visite, modules: Sequence[ModuleAExemples]) -> list[Efface]:
    """Retire les exemples de la base, même modifiés ou mis à la corbeille.

    Args:
        visite: L'application ouverte.
        modules: Les modules, chacun après ceux qu'il désigne.

    Returns:
        Ce qui a été fait de chaque module qui en avait.
    """
    faits: list[Efface] = []
    # À l'envers : une facture part avant le client qu'elle désigne.
    for module in reversed(modules):
        if visite.arret.is_set():
            break
        try:
            presents = _encore_la(visite, module)
            if presents:
                gardes, tenus = visite.faire(
                    partial(_retirer, visite.client, module.table, presents)
                )
                retires = len(presents) - len(gardes) - len(tenus)
                faits.append(Efface(module.titre, retires, len(gardes), len(tenus)))
                presents = [id for id in presents if id in gardes or id in tenus]
        # Un module changé à la main n'arrête pas les autres.
        except Exception as erreur:
            faits.append(Efface(module.titre, raison=_dire_la_faute(erreur)))
            continue
        if visite.carnet.lire(module.identifiant) != presents:
            visite.carnet.ecrire(module.identifiant, presents)
    return faits


async def _retirer(
    client: UUID, nom: str, elements: Sequence[str], base: Base
) -> tuple[list[str], list[str]]:
    """Efface des lignes, sauf celles qu'une autre désigne ou qu'un circuit de validation tient.

    Args:
        client: Leur client.
        nom: Leur table.
        elements: Leurs identifiants.
        base: La base.

    Returns:
        Les identifiants de celles qu'une autre désigne, puis de celles qu'un circuit tient.

    Raises:
        DBAPIError: La base a refusé pour une autre raison : le module a été changé à la main.
    """
    table = sa.table(nom, sa.column("id", sa.Uuid))
    tenus = list[str]()
    async with (
        base.session(client) as session,
        sans_limite(session),
        ouvrir_la_corbeille(session),
    ):
        # À l'envers : un salarié part avant son responsable, ajouté plus tôt. Une personne a pu
        # changer cet ordre depuis : ce qui reste est donc essayé de nouveau, tant qu'il en part.
        gardes, restants = list(reversed(elements)), -1
        while gardes and len(gardes) != restants:
            essayes, restants, gardes = gardes, len(gardes), list[str]()
            for id in essayes:
                try:
                    async with session.begin_nested():
                        await session.execute(sa.delete(table).where(table.c.id == UUID(id)))
                except DBAPIError as erreur:
                    if refus_du_verrou(erreur) is not None:
                        tenus.append(id)
                    elif isinstance(erreur, IntegrityError):
                        gardes.append(id)
                    else:
                        raise
    return gardes, tenus


def _choisir(modules: Sequence[ModuleAExemples], voulus: Sequence[str]) -> list[ModuleAExemples]:
    """Garde les modules demandés.

    Args:
        modules: Tous les modules.
        voulus: Les identifiants demandés. Aucun : tous les modules.

    Returns:
        Les modules choisis, dans le même ordre.

    Raises:
        DemandeRefuseeError: Le projet n'a pas ce module, ou il n'a pas de module.json.
    """
    connus = [module.identifiant for module in modules]
    for nom in voulus:
        if nom not in connus:
            raise DemandeRefuseeError(
                f"Aucun module « {nom} » à remplir. Ce projet a : {', '.join(connus) or 'aucun'}."
            )
    return [module for module in modules if not voulus or module.identifiant in voulus]


def executer(
    arguments: Sequence[str], adresse: str, racine: Path, arret: threading.Event | None = None
) -> dict[str, object]:
    """Exécute la commande.

    Args:
        arguments: Arguments de la ligne de commande, sans le nom du programme.
        adresse: Adresse de la base, avec le compte de l'application.
        racine: Dossier du projet.
        arret: Posé pour l'arrêter après l'élément en cours. None : rien ne l'arrête.

    Returns:
        « modules », ce qui a été fait de chacun ; « sans_description », les dossiers de ceux que
        cet outil ne sait pas remplir ; « perdus », les modules qui ont des exemples et ne se
        trouvent plus : retirés, renommés, ou sans module.json.

    Raises:
        DemandeRefuseeError: Le travail ne peut pas être fait.
    """
    ordres = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choix = ordres.add_subparsers(dest="ordre", required=True)
    remplissage = choix.add_parser("remplir")
    remplissage.add_argument("--nombre", type=int, default=NOMBRE)
    remplissage.add_argument("--module", action="append", default=[])
    choix.add_parser("effacer")
    demande = ordres.parse_args(arguments)

    modules, sans_description = lire_les_modules(racine)
    choisis = _choisir(modules, demande.module) if demande.ordre == "remplir" else modules
    connus = {module.identifiant for module in modules}
    with visiter(adresse, racine, arret or threading.Event()) as visite:
        faits: Sequence[Rempli | Efface] = (
            remplir(visite, choisis, demande.nombre)
            if demande.ordre == "remplir"
            else effacer(visite, choisis)
        )
        perdus = [nom for nom in visite.carnet.modules() if nom not in connus]
    return {
        "modules": [asdict(fait) for fait in faits],
        "sans_description": sans_description,
        "perdus": perdus,
    }


def _attendre_la_fin(arret: threading.Event) -> None:
    """Attend que « kora » ferme l'entrée de cet outil, ou disparaisse.

    Args:
        arret: À poser alors.
    """
    # Un signal ne passe pas partout : Windows arrête un programme de force.
    # « sys.stdin » garderait un verrou, et Python s'arrêterait mal si l'entrée est encore ouverte.
    while os.read(0, 1024):
        pass
    arret.set()


def principal() -> None:
    """Exécute la commande et écrit sa réponse, en JSON, sur la sortie standard.

    Raises:
        SystemExit: La demande est refusée, ou l'application ne s'ouvre pas. Le message dit quoi
            faire.
    """
    # Ce que l'application note d'ordinaire dans son terminal n'apprend rien ici.
    logging.disable(logging.WARNING)
    arret = threading.Event()
    if os.environ.get(ENTREE):
        threading.Thread(target=_attendre_la_fin, args=(arret,), daemon=True).start()
    try:
        # Le code du projet peut écrire en se chargeant : la réponse, elle, doit rester du JSON.
        with contextlib.redirect_stdout(sys.stderr):
            reponse = executer(sys.argv[1:], os.environ["KORA_BASE"], RACINE, arret)
    except DemandeRefuseeError as refus:
        sys.exit(f"✗ {refus}")
    except Exception as erreur:
        sys.exit("\n  ".join(["✗ Les exemples ne se font pas", *expliquer(erreur, RACINE)]))
    print(json.dumps(reponse, ensure_ascii=False))


if __name__ == "__main__":
    principal()
