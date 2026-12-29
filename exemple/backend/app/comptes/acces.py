"""Accès aux routes : chacune dit qui peut s'en servir.

Une route sans cette précision empêche l'application de démarrer. Un oubli se voit
ainsi tout de suite, et non le jour où quelqu'un trouve la route.

Example:
    Une route pour qui a un droit, une pour toute personne connectée, et une ouverte à
    tous. Le droit se déclare avec « app.droits.catalogue.declarer »::

        @routeur.get("/api/factures", dependencies=[droit("factures.lire")])
        async def lister(session: SessionDuClient) -> list[Facture]: ...


        @routeur.get("/api/mes-factures", dependencies=[connecte()])
        async def lister_les_miennes(session: SessionDuClient, moi: Moi) -> list[Facture]: ...


        @routeur.get("/api/horaires", dependencies=[publique()])
        async def lire_horaires() -> Horaires: ...
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import Depends, FastAPI, Request
from fastapi.routing import RouteContext, iter_route_contexts

from app.base.client import LECTURES, DonneesDuClient
from app.base.connexion import agir_pour
from app.base.portees import dire_les_limites
from app.comptes import sessions
from app.comptes.modeles import Compte, SessionOuverte
from app.droits.catalogue import catalogue_de
from app.droits.politique import CONNECTE, PUBLIQUE, Politique, Politiques, permet_a_tous
from app.erreurs import ProblemeError
from app.forme import Forme, champs_reserves, formes, ouvrir_les_champs
from app.projet import IDENTIFIANT
from app.reglages import RACINE, Reglages
from app.secours.mode import ClientEnSecours, SecoursError

CONNEXION = "kora:connexion-necessaire"
PROTECTION = "kora:protection-necessaire"
PREUVE = "kora:preuve-necessaire"
DROIT = "kora:droit-necessaire"
"""Champ « type » des refus que la page reconnaît (frontend/src/lib/api.ts)."""


class AccesNonDitError(Exception):
    """Une route ne dit pas qui peut s'en servir, ou demande un droit inconnu.

    Le message la nomme et donne la ligne à ajouter ; il peut être montré tel quel.
    """


EN_TETE_SEULE = "x-kora-seule"
"""En-tête d'une demande que la page fait seule, comme toutes les dix minutes. Elle ne prolonge pas
la session : sinon, une page oubliée ouverte la garderait des jours."""


def nom_du_cookie(reglages: Reglages) -> str:
    """Donne le nom du cookie qui porte la session.

    Args:
        reglages: Réglages de l'application.

    Returns:
        Avec un domaine, donc en HTTPS, un nom que le navigateur réserve à ce serveur
        exact (« __Host- »). Sinon, un nom propre au projet : un navigateur mélange les
        cookies de deux applications d'un même serveur, même sur deux ports.
    """
    return "__Host-session" if reglages.domaine else f"session-{IDENTIFIANT}"


async def _lire_la_session(requete: Request, donnees: DonneesDuClient) -> SessionOuverte | None:
    """Retrouve la session du navigateur, complète ou non.

    Args:
        requete: La demande reçue.
        donnees: Base du client de la demande, ou sa copie de secours.

    Returns:
        La session, ou None sans cookie ou si elle est finie.
    """
    reglages = cast("Reglages", requete.app.state.reglages)
    jeton = requete.cookies.get(nom_du_cookie(reglages))
    if not jeton:
        return None
    # Une demande qui change quelque chose vient d'une personne, quoi qu'en dise l'en-tête.
    active = requete.method != "GET" or EN_TETE_SEULE not in requete.headers
    if isinstance(donnees, ClientEnSecours):
        copiee = donnees.session(jeton, active=active)
        copie = donnees.copie
        return copiee and sessions.de_la_copie(copie.client, copie.version, copiee)
    return await sessions.retrouver(donnees, jeton, active=active)


SessionFacultative = Annotated[SessionOuverte | None, Depends(_lire_la_session)]
"""Session du navigateur, même incomplète, ou None. Réservé aux routes de connexion ;
les autres prennent « Moi »."""


async def _moi(ouverte: SessionFacultative, donnees: DonneesDuClient) -> SessionOuverte:
    """Donne à une route la session de la personne connectée.

    La base apprend en même temps pour qui la demande travaille : elle écrit cette personne
    comme auteur de ce qui change.

    Args:
        ouverte: Session du navigateur.
        donnees: Base du client de la demande, ou sa copie de secours.

    Returns:
        La session, avec son compte.

    Raises:
        ProblemeError: Personne n'est connecté : réponse 401.
    """
    if ouverte is None or not ouverte.complete:
        raise ProblemeError(401, "Connectez-vous pour continuer.", genre=CONNEXION)
    if not isinstance(donnees, ClientEnSecours):
        await agir_pour(donnees, ouverte.compte_id)
    return ouverte


Moi = Annotated[SessionOuverte, Depends(_moi)]
"""À mettre dans les arguments d'une route qui a besoin de savoir qui la demande.
« moi.compte » est le compte, « moi.compte.id » son identifiant."""


def _politiques(requete: Request) -> Politiques:
    """Donne à une route les droits de tous les clients.

    Args:
        requete: La demande reçue.

    Returns:
        Les politiques. Une route réservée aux personnes connectées prend plutôt
        « LesDroits ».
    """
    return cast("Politiques", requete.app.state.politiques)


LesPolitiques = Annotated[Politiques, Depends(_politiques)]
"""Pour une route qui sert aussi à des personnes pas encore connectées."""


async def _politique(requete: Request, donnees: DonneesDuClient, moi: Moi) -> Politique:
    """Donne à une route les droits des rôles du client.

    Args:
        requete: La demande reçue.
        donnees: Base du client, ou sa copie de secours.
        moi: Session de la personne, lue avec le numéro des droits en cours.

    Returns:
        Les droits à jour : en retirer un agit dès la demande suivante.
    """
    if isinstance(donnees, ClientEnSecours):
        return donnees.politique
    politiques = cast("Politiques", requete.app.state.politiques)
    return await politiques.du_client(donnees, moi.tenant_id, moi.version_des_droits or 0)


LesDroits = Annotated[Politique, Depends(_politique)]
"""À mettre dans les arguments d'une route qui décide elle-même d'après un droit :
« droits.permet(moi.compte.roles, "factures.annuler") »."""


async def _peut(moi: Moi, droits: LesDroits) -> Callable[[str], bool]:
    """Donne à une route de quoi demander si la personne a un droit.

    Args:
        moi: Session de la personne.
        droits: Droits des rôles du client.

    Returns:
        Une fonction, qui reçoit le nom d'un droit.
    """
    return lambda nom: droits.permet(moi.compte.roles, nom)


Peut = Annotated[Callable[[str], bool], Depends(_peut)]
"""À mettre dans les arguments d'une route dont une partie demande un autre droit que le sien :
« peut("clients.lire") »."""


def double_exigee(droits: Politique, compte: Compte, reglages: Reglages) -> bool:
    """Dit si un compte doit avoir la double authentification.

    Args:
        droits: Droits des rôles du client.
        compte: Le compte.
        reglages: Réglages de l'application.

    Returns:
        Vrai si un de ses rôles donne un droit sensible, sauf sous « kora dev », où elle
        gênerait.
    """
    return droits.sensible(compte.roles) and not reglages.developpement


class Acces:
    """Réponse à « qui peut se servir de cette route ? ».

    FastAPI appelle l'objet avant la route. Voir « publique », « connecte » et « droit »,
    qui les créent. Tous trois demandent un droit à Casbin (app/droits/politique.py).

    Attributes:
        nom: Nom du droit demandé.
    """

    nom: str


@dataclass(frozen=True, slots=True)
class _Publique(Acces):
    """Accès ouvert à tous."""

    nom: str = PUBLIQUE

    async def __call__(self) -> None:
        """Laisse passer.

        Raises:
            ProblemeError: Les règles communes ont été changées : réponse 403.
        """
        if not permet_a_tous(self.nom):
            raise ProblemeError(403, "Cette adresse n'est plus ouverte à tous.", genre=DROIT)


@dataclass(frozen=True, slots=True)
class _Reserve(Acces):
    """Accès réservé aux personnes connectées dont un rôle a un droit.

    Attributes:
        nom: Nom du droit.
        sans_protection: Vrai si la double authentification exigée peut manquer encore.
        preuve: Vrai si le mot de passe, ou une clé d'accès, doit avoir été donné récemment.
        sans_base: Vrai si la route sait écrire pendant une panne de la base.
        ou: Autre droit, qui suffit aussi.
        avec: Autre droit, qu'il faut en plus.
    """

    nom: str
    sans_protection: bool
    preuve: bool
    sans_base: bool = False
    ou: str | None = None
    avec: str | None = None

    async def __call__(
        self, requete: Request, donnees: DonneesDuClient, moi: Moi, droits: LesDroits
    ) -> None:
        """Contrôle la personne.

        Le mot de passe se demande en dernier : qui n'a pas le droit ne le redonne pas
        pour rien.

        Args:
            requete: La demande reçue.
            donnees: Base du client, ou sa copie de secours.
            moi: Sa session.
            droits: Droits des rôles du client.

        Raises:
            ProblemeError: Il lui manque quelque chose : réponse 403, dont « type » dit
                quoi.
            DroitManquantError: Il lui manque le droit : réponse 403 aussi.
            SecoursError: La demande écrit, et la base manque : réponse 503.
        """
        # Avant la route : elle pourrait commencer un travail ailleurs que dans la base.
        if (
            isinstance(donnees, ClientEnSecours)
            and requete.method not in LECTURES
            and not self.sans_base
        ):
            raise SecoursError(ecriture=True)
        reglages = cast("Reglages", requete.app.state.reglages)
        if (
            not self.sans_protection
            and double_exigee(droits, moi.compte, reglages)
            and not moi.compte.double_active
        ):
            raise ProblemeError(
                403, "Activez d'abord la double authentification.", genre=PROTECTION
            )
        if not any(droits.permet(moi.compte.roles, nom) for nom in (self.nom, self.ou) if nom):
            raise DroitManquantError(droits, self.nom)
        if self.avec and not droits.permet(moi.compte.roles, self.avec):
            raise DroitManquantError(droits, self.avec)
        if self.preuve and not sessions.preuve_recente(moi):
            raise ProblemeError(403, "Redonnez votre mot de passe pour continuer.", genre=PREUVE)
        ouvrir_les_champs(droits.droits(moi.compte.roles))
        if not isinstance(donnees, ClientEnSecours):
            # Même vides : sans elles, la base ne montrerait rien (app/base/portees.py).
            await dire_les_limites(donnees, droits.limites(moi.compte.roles))


class DroitManquantError(ProblemeError):
    """Aucun rôle de la personne n'a un droit : réponse 403, qui le nomme."""

    def __init__(self, droits: Politique, nom: str) -> None:
        """Prépare le refus.

        Args:
            droits: Droits du client, qui en connaissent la phrase.
            nom: Nom du droit.
        """
        super().__init__(
            403,
            f"Vos rôles ne donnent pas ce droit : {droits.phrase(nom)} ({nom}).",
            genre=DROIT,
        )


# Rend « Any » comme « Depends » : FastAPI ne donne pas d'autre type.
def publique() -> Any:  # noqa: ANN401
    """Ouvre une route à tous, connectés ou non. À mettre dans « dependencies ».

    Returns:
        La dépendance.
    """
    return Depends(_Publique())


def connecte(
    *, sans_protection: bool = False, preuve: bool = False, sans_base: bool = False
) -> Any:  # noqa: ANN401
    """Réserve une route aux personnes connectées, quels que soient leurs rôles.

    À mettre dans « dependencies ». Convient à ce qui ne concerne que la personne
    elle-même ; pour le reste, préférer « droit ».

    Args:
        sans_protection: Vrai pour une route qui sert à activer la double
            authentification : un administrateur qui ne l'a pas encore y a droit.
        preuve: Vrai pour un geste sensible. Le mot de passe, ou une clé d'accès, est redemandé
            après 15 minutes.
        sans_base: Vrai pour une route qui écrit sans la base, et prend donc
            « DonneesDuClient ». Sans cela, tout ce qui n'est pas une lecture est refusé
            pendant une panne.

    Returns:
        La dépendance.
    """
    return Depends(
        _Reserve(CONNECTE, sans_protection=sans_protection, preuve=preuve, sans_base=sans_base)
    )


def droit(nom: str, *, ou: str | None = None, avec: str | None = None, preuve: bool = False) -> Any:  # noqa: ANN401
    """Réserve une route à qui a un droit. À mettre dans « dependencies ».

    Args:
        nom: Nom d'un droit déclaré avec « app.droits.catalogue.declarer ». Un nom
            inconnu empêche l'application de démarrer.
        ou: Autre droit, qui suffit aussi. Envoyer un fichier sert à ajouter une facture comme à
            la modifier.
        avec: Autre droit, qu'il faut en plus. Ouvrir le contrat signé d'un bail demande de voir les
            baux, et de voir ce champ.
        preuve: Vrai pour un geste sensible, comme pour « connecte ».

    Returns:
        La dépendance.
    """
    return Depends(_Reserve(nom, sans_protection=False, preuve=preuve, ou=ou, avec=avec))


def verifier(api: FastAPI) -> None:
    """Refuse une API qui montrerait à tous une route, ou un champ réservé.

    Args:
        api: API complète.

    Raises:
        AccesNonDitError: Une route n'a aucun accès, en a deux, ou demande un droit
            qu'aucun module ne déclare ; ou un contrat ne cache pas un champ réservé.
    """
    catalogue = catalogue_de(api)
    connus = {CONNECTE, PUBLIQUE, *catalogue}
    rendues: set[type[Forme]] = set()
    for route in iter_route_contexts(api.routes):
        formes(getattr(route, "response_model", None), rendues)
    for declare in catalogue.values():
        if declare.champ:
            _verifier_le_champ(declare.nom, declare.champ, rendues)
    for route in iter_route_contexts(api.routes):
        dependances = cast("list[Any]", getattr(route, "dependencies", []))
        demandes = [d.dependency for d in dependances if isinstance(d.dependency, Acces)]
        if len(demandes) != 1:
            raise AccesNonDitError(
                f"La route {_nommer(route)} ne dit pas qui peut s'en servir.\n"
                '  Ajoutez-lui « dependencies=[droit("module.action")] », ou '
                "« dependencies=[connecte()] » pour toute personne connectée,\n"
                "  ou « dependencies=[publique()] » si elle est ouverte à tous.\n"
                "  Les trois viennent de app.comptes.acces ; il en faut un, et un seul."
            )
        noms: list[str | None] = [demandes[0].nom]
        if isinstance(demandes[0], _Reserve):
            noms += [demandes[0].ou, demandes[0].avec]
        for nom in noms:
            if nom is None or nom in connus:
                continue
            raise AccesNonDitError(
                f"La route {_nommer(route)} demande le droit « {nom} », qu'aucun module ne "
                "déclare.\n"
                f'  Ajoutez « Droit("{nom}", "Ce qu\'il permet") » aux droits de son module, '
                "dans app/modules/<nom>/droits.py,\n"
                "  ou corrigez le nom."
            )


def _verifier_le_champ(droit: str, champ: str, rendues: set[type[Forme]]) -> None:
    """Refuse une API dont une réponse montrerait à tous un champ réservé.

    Un champ du même nom dans le contrat d'un autre module n'est pas le même champ.

    Args:
        droit: Droit qui le réserve.
        champ: Table et colonne, comme « factures.marge ».
        rendues: Formes que les réponses de l'API contiennent.

    Raises:
        AccesNonDitError: Aucune réponse ne le cache, ou l'une d'elles le montre.
    """
    table, _, colonne = champ.partition(".")
    gardiennes = {f for f in rendues if any(d == droit for _, d in champs_reserves(f))}
    contrats = {f.__module__ for f in gardiennes} | {f"app.contrats.{table}"}
    ouvertes = sorted(
        forme.__name__
        for forme in rendues
        if forme.__module__ in contrats
        and any(colonne in (nom, c.alias) for nom, c in forme.model_fields.items())
        and colonne not in (nom for nom, _ in champs_reserves(forme))
    )
    if gardiennes and not ouvertes:
        return
    ou = f"au champ « {colonne} » de « {', '.join(ouvertes)} »" if ouvertes else "à ce champ"
    raise AccesNonDitError(
        f"Le droit « {droit} » réserve le champ « {colonne} », mais l'API le montrerait à tous.\n"
        f"  Ajoutez « x-droit: {droit} » {ou} dans contrats/{table}.yaml, puis lancez "
        "« kora gen »,\n"
        "  ou retirez « champ » de ce droit."
    )


def _nommer(route: RouteContext) -> str:
    """Nomme une route, avec l'endroit où elle est écrite.

    Args:
        route: Route de l'API, d'un genre quelconque.

    Returns:
        Par exemple « GET /api/factures (backend/app/factures.py:12) ».
    """
    nom = " ".join([*sorted(route.methods or ()), route.path or "sans adresse"])
    code = getattr(route.endpoint, "__code__", None)
    if code is None:
        return nom
    fichier = Path(code.co_filename)
    if fichier.is_relative_to(RACINE):
        fichier = fichier.relative_to(RACINE)
    return f"{nom} ({fichier.as_posix()}:{code.co_firstlineno})"
