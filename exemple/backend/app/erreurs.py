"""Erreurs de l'API : réponses au format RFC 9457 et compte rendu au journal.

Quatre sortes d'erreurs arrivent ici, et toutes repartent avec la même forme,
« Probleme », décrite dans contrats/commun.yaml :

- celles qu'une route lève exprès, avec HTTPException ;
- les données qui ne suivent pas la forme demandée ;
- la base de données absente, qui donne une réponse 503 ;
- les erreurs imprévues, dont le client ne reçoit qu'une référence.

Example:
    Refuser une demande depuis une route ; ce module fait le reste::

        from fastapi import HTTPException

        raise HTTPException(409, "Cette facture est déjà réglée.")
"""

import logging
import secrets
import textwrap
import time
import traceback
from collections.abc import Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.activite import partie
from app.base import duree
from app.base.connexion import ATTENTE, BaseIndisponibleError, TravailArreteError
from app.base.evenements import SuiteRefuseeError
from app.base.portees import HorsDePorteeError
from app.base.unicite import DejaPrisError
from app.base.verrous import VerrouilleError
from app.carnet import Carnet
from app.contrats.commun import ErreurDeChamp, Probleme
from app.diagnostic import Endroit, expliquer, raconter
from app.lenteurs import LENTE, raconter_les_recherches
from app.reglages import RACINE, Reglages
from app.saisie import SaisieRefuseeError
from app.services import ServiceNonRegleError

journal = logging.getLogger("app")

REQUETE_MONTREE = 500
"""Longueur, en caractères, de ce que le journal garde d'une requête arrêtée."""

# Nom court de chaque erreur, en français. Un code absent garde son nom anglais.
TITRES = {
    400: "Demande incorrecte",
    401: "Connexion nécessaire",
    403: "Accès refusé",
    404: "Introuvable",
    405: "Méthode non admise",
    409: "Conflit",
    413: "Contenu trop volumineux",
    415: "Format non pris en charge",
    422: "Données refusées",
    429: "Trop de demandes",
    500: "Erreur interne",
    503: "Service indisponible",
    507: "Place insuffisante",
}
# Phrase donnée quand la route n'en a pas fourni.
DETAILS = {
    404: "Cette adresse n'existe pas.",
    405: "Cette adresse n'accepte pas cette méthode.",
}

# Ce qui ne va pas dans un champ, d'après le genre que Pydantic donne à l'erreur. Les
# mots entre accolades viennent de lui aussi. Un genre absent garde sa phrase anglaise.
_ENTIER = "Un nombre entier est attendu."
_NOMBRE = "Un nombre est attendu."
_TROP_GRAND = "Ce nombre est trop grand."
_TROP_DE_CHIFFRES = "Ce nombre a trop de chiffres."
_DATE = "Une date est attendue."
_HEURE = "Une heure est attendue, comme 14:30."
_JOUR_ET_HEURE = "Une date avec son heure est attendue."
_OUI_NON = "Un oui ou un non est attendu."
_IDENTIFIANT = "Un identifiant est attendu."
_OBJET = "Un objet est attendu."
CHAMPS = {
    "missing": "Ce champ est obligatoire.",
    "extra_forbidden": "Ce champ n'existe pas.",
    "string_type": "Un texte est attendu.",
    "string_unicode": "Ce texte contient un caractère interdit.",
    "string_too_short": "{min_length} caractères au moins.",
    "string_too_long": "{max_length} caractères au plus.",
    "int_type": _ENTIER,
    "int_parsing": _ENTIER,
    "int_parsing_size": _TROP_GRAND,
    "int_from_float": _ENTIER,
    "greater_than": "Plus de {gt}.",
    "less_than": "Moins de {lt}.",
    "greater_than_equal": "{ge} au moins.",
    "less_than_equal": "{le} au plus.",
    "decimal_type": _NOMBRE,
    "decimal_parsing": _NOMBRE,
    "finite_number": _NOMBRE,
    "decimal_max_places": "{decimal_places} chiffres au plus après la virgule.",
    # Pydantic compte aussi les chiffres d'après la virgule : 0,333333333333333 en a trop
    # sans être grand.
    "decimal_max_digits": _TROP_DE_CHIFFRES,
    "decimal_whole_digits": _TROP_GRAND,
    "date_type": _DATE,
    "date_parsing": _DATE,
    "date_from_datetime_parsing": _DATE,
    "date_from_datetime_inexact": _DATE,
    "time_type": _HEURE,
    "time_parsing": _HEURE,
    "datetime_type": _JOUR_ET_HEURE,
    "datetime_parsing": _JOUR_ET_HEURE,
    "datetime_from_date_parsing": _JOUR_ET_HEURE,
    "timezone_naive": "Une heure du lieu est attendue, sans fuseau.",
    "bool_type": _OUI_NON,
    "bool_parsing": _OUI_NON,
    "uuid_type": _IDENTIFIANT,
    "uuid_parsing": _IDENTIFIANT,
    "list_type": "Une liste est attendue.",
    "too_short": "Choisissez-en au moins {min_length}.",
    "too_long": "Choisissez-en au plus {max_length}.",
    "dict_type": _OBJET,
    "model_type": _OBJET,
    "model_attributes_type": _OBJET,
    "json_invalid": "Le contenu n'est pas du JSON bien écrit.",
}

# Sans 0, 1, I, L, O et U : la référence se dicte au téléphone.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"

METHODES = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
"""Méthodes que le carnet nomme. Une autre est un texte choisi par un visiteur."""


class ProblemeError(HTTPException):
    """Refus que la page doit reconnaître, ou qui nomme des champs.

    Une route la lève comme HTTPException, qui suffit dans les autres cas.

    Attributes:
        genre: Désigne ce genre d'erreur, comme « kora:preuve-necessaire ».
        erreurs: Champs refusés, ou None.

    Example:
        Refuser un champ après un contrôle que le contrat ne sait pas exprimer::

            raise ProblemeError(
                422, "Cette date est passée.", erreurs=[ErreurDeChamp(champ="body.date", …)]
            )
    """

    def __init__(
        self,
        code: int,
        detail: str,
        *,
        genre: str = "about:blank",
        erreurs: list[ErreurDeChamp] | None = None,
    ) -> None:
        """Prépare le refus.

        Args:
            code: Code HTTP.
            detail: Ce qui s'est passé, pour la personne.
            genre: Champ « type » de la réponse.
            erreurs: Champs refusés, s'il y en a.
        """
        super().__init__(code, detail)
        self.genre = genre
        self.erreurs = erreurs


MODIFIE = "kora:modifie-entre-temps"
"""Genre du refus d'une modification faite sur une version dépassée."""


VERROU = "kora:verrouille"
"""Genre du refus d'un changement sur un élément que son circuit de validation protège."""


DEJA_PRIS = "kora:deja-pris"
"""Genre du refus d'une valeur unique qu'un autre élément a déjà."""


class ModifieEntreTempsError(ProblemeError):
    """L'élément a changé depuis que la personne l'a lu : réponse 409.

    La page montre alors ce qui diffère, au lieu d'effacer le travail d'un autre.
    """

    def __init__(self) -> None:
        """Prépare le refus."""
        super().__init__(
            409,
            "Quelqu'un a modifié cet élément entre-temps. Fermez cette fenêtre, puis "
            "regardez-le avant de recommencer.",
            genre=MODIFIE,
        )


def installer(api: FastAPI, reglages: Reglages, carnet: Carnet) -> None:
    """Donne à toutes les erreurs d'une application la même forme.

    À appeler une fois, juste après la création de l'application FastAPI.

    Args:
        api: Application FastAPI à équiper. Elle est modifiée.
        reglages: Réglages de l'application ; ils décident si le journal reçoit un
            bloc court (développement) ou la trace complète (production).
        carnet: Où noter les erreurs imprévues, pour la console de diagnostic.
    """
    # La classe de Starlette, dont hérite celle de FastAPI : les adresses
    # inconnues lèvent la première, les routes la seconde.
    api.add_exception_handler(HTTPException, _erreur_http)
    api.add_exception_handler(RequestValidationError, _donnee_refusee)
    api.add_exception_handler(SaisieRefuseeError, _saisie_refusee)
    api.add_exception_handler(SuiteRefuseeError, _suite_refusee)
    api.add_exception_handler(BaseIndisponibleError, _base_indisponible)
    api.add_exception_handler(TravailArreteError, _travail_arrete)
    api.add_exception_handler(ServiceNonRegleError, _service_non_regle)
    api.add_exception_handler(HorsDePorteeError, _hors_de_portee)
    api.add_exception_handler(VerrouilleError, _verrouille)
    api.add_exception_handler(DejaPrisError, _deja_pris)
    # Un middleware plutôt qu'un gestionnaire : Starlette relance toujours
    # l'erreur après un gestionnaire général, et le serveur en écrirait la
    # trace une seconde fois.
    api.add_middleware(ErreursInternes, reglages=reglages, carnet=carnet)


def repondre(probleme: Probleme, entetes: Mapping[str, str] | None = None) -> Response:
    """Crée la réponse HTTP qui porte un problème.

    Une route n'en a pas besoin : lever HTTPException suffit. Elle sert au code qui
    répond hors d'une route, comme un middleware.

    Args:
        probleme: Le problème à décrire. Son champ « status » donne le code HTTP.
        entetes: En-têtes à ajouter à la réponse, par exemple « Retry-After ».

    Returns:
        La réponse, de type « application/problem+json ».

    Example:
        Répondre depuis un middleware pendant une maintenance::

            probleme = Probleme(
                type="about:blank",
                title="Service indisponible",
                status=503,
                detail="Maintenance en cours.",
            )
            await repondre(probleme, {"retry-after": "120"})(scope, receive, send)
    """
    return Response(
        # Un champ facultatif sans valeur est absent, comme le veut le contrat.
        probleme.model_dump_json(exclude_none=True),
        status_code=probleme.status,
        headers=dict(entetes or {}),
        media_type="application/problem+json",
    )


def _titre(code: int) -> str:
    """Donne le nom court d'un code HTTP.

    Args:
        code: Code HTTP, par exemple 404.

    Returns:
        Le nom français de TITRES, ou le nom anglais officiel s'il n'y est pas.
    """
    return TITRES.get(code) or HTTPStatus(code).phrase


async def _erreur_http(_: Request, erreur: Exception) -> Response:
    """Répond à une erreur levée par une route, ou à une adresse inconnue.

    FastAPI appelle cette fonction ; elle est branchée par « installer ».

    Args:
        _: La demande reçue, dont la réponse ne dépend pas.
        erreur: L'erreur levée, toujours une HTTPException.

    Returns:
        La réponse, avec le code et les en-têtes de l'erreur.
    """
    # FastAPI n'appelle cette fonction que pour ce genre d'erreur ; le contrôle
    # sert au typage. Il en va de même dans _donnee_refusee.
    assert isinstance(erreur, HTTPException)  # noqa: S101
    code = erreur.status_code
    # Sans détail donné par la route, Starlette met le nom anglais du code.
    detail = erreur.detail
    if detail == HTTPStatus(code).phrase:
        detail = DETAILS.get(code, _titre(code) + ".")
    elif detail == "There was an error parsing the body":
        # FastAPI, devant un nombre de milliers de chiffres, par exemple.
        detail = "Le contenu envoyé est illisible."
    precis = isinstance(erreur, ProblemeError)
    return repondre(
        Probleme(
            type=erreur.genre if precis else "about:blank",
            title=_titre(code),
            status=code,
            detail=detail,
            erreurs=erreur.erreurs if precis else None,
        ),
        # Par exemple « Allow », obligatoire avec le code 405.
        erreur.headers,
    )


async def _base_indisponible(_: Request, __: Exception) -> Response:
    """Répond quand la base de données manque.

    FastAPI appelle cette fonction. La raison n'est pas donnée au visiteur ; le
    journal l'a déjà reçue, une seule fois et non à chaque demande.

    Args:
        _: La demande reçue, dont la réponse ne dépend pas.
        __: L'erreur levée, qui n'apprend rien de plus.

    Returns:
        Une réponse 503, qui dit au navigateur quand réessayer.
    """
    return repondre(
        Probleme(
            type="about:blank",
            title=_titre(503),
            status=503,
            detail="Les données sont indisponibles pour l'instant. Réessayez dans un moment.",
        ),
        {"retry-after": str(int(ATTENTE))},
    )


async def _service_non_regle(_: Request, erreur: Exception) -> Response:
    """Répond quand il manque le code d'un service extérieur, comme celui des SMS.

    Args:
        _: La demande reçue.
        erreur: Le manque, dont le message est une phrase prête à montrer.

    Returns:
        Une réponse 503 : la même demande réussira une fois le code donné.
    """
    return repondre(Probleme(type="about:blank", title=_titre(503), status=503, detail=str(erreur)))


async def _hors_de_portee(_: Request, erreur: Exception) -> Response:
    """Répond à qui change un élément que ses droits ne lui laissent pas changer.

    Args:
        _: La demande reçue.
        erreur: Le refus, dont le message est une phrase prête à montrer.

    Returns:
        Une réponse 403.
    """
    return repondre(Probleme(type="about:blank", title=_titre(403), status=403, detail=str(erreur)))


async def _verrouille(_: Request, erreur: Exception) -> Response:
    """Répond à qui change un élément envoyé pour validation, ou déjà validé.

    Args:
        _: La demande reçue.
        erreur: Le refus, dont le message est une phrase prête à montrer.

    Returns:
        Une réponse 409.
    """
    return repondre(Probleme(type=VERROU, title=_titre(409), status=409, detail=str(erreur)))


async def _deja_pris(requete: Request, erreur: Exception) -> Response:
    """Répond à qui donne une valeur unique qu'un autre élément a déjà.

    Args:
        requete: La demande reçue. Son adresse dit si la personne a ce champ sous les yeux : une
            facture peut faire ajouter un paiement par un autre module, et une fiche qui sort de la
            corbeille n'est pas ouverte.
        erreur: Le refus.

    Returns:
        Une réponse 409, qui nomme le champ si la page le montre.
    """
    assert isinstance(erreur, DejaPrisError)  # noqa: S101
    # « /api/bons-de-commande » remplit la table « bons_de_commande ».
    module, _, suite = requete.url.path.removeprefix("/api/").partition("/")
    saisi = module.replace("-", "_") == erreur.table and not suite.startswith(
        ("corbeille", "import")
    )
    return repondre(
        Probleme(
            type=DEJA_PRIS,
            title=_titre(409),
            status=409,
            detail=str(erreur),
            erreurs=[ErreurDeChamp(champ=f"body.{erreur.champ}", message=erreur.phrase)]
            if saisi
            else None,
        )
    )


async def _travail_arrete(requete: Request, erreur: Exception) -> Response:
    """Répond quand PostgreSQL a arrêté un travail trop long, et l'écrit au journal.

    Args:
        requete: La demande reçue, pour la nommer dans le journal.
        erreur: L'arrêt, toujours une TravailArreteError.

    Returns:
        Une réponse 503 : la même demande peut réussir plus tard.
    """
    assert isinstance(erreur, TravailArreteError)  # noqa: S101
    cause = (
        "elle attendait ce que quelqu'un d'autre changeait"
        if erreur.occupe
        else "elle durait trop longtemps"
    )
    journal.warning(
        "✗ Requête arrêtée par PostgreSQL sur %s : %s\n  %s",
        nommer(requete.scope),
        cause,
        erreur.requete[:REQUETE_MONTREE],
    )
    if erreur.numero:
        detail = (
            "Un autre ajout est en cours, peut-être un gros fichier Excel, et chaque numéro attend "
            "le précédent. Rien n'a été enregistré : réessayez dans une minute."
        )
    elif erreur.occupe:
        detail = (
            "Quelqu'un d'autre est en train de changer la même chose. Rien n'a été enregistré : "
            "réessayez dans un instant."
        )
    else:
        detail = (
            "Cette demande prend trop de temps : elle a été arrêtée, et rien n'a été enregistré. "
            "Demandez-en moins à la fois, ou réessayez plus tard."
        )
    return repondre(
        Probleme(type="about:blank", title=_titre(503), status=503, detail=detail),
        {"retry-after": str(ATTENTE)},
    )


def dire_le_refus(genre: str, anglais: str, precisions: Mapping[str, object]) -> str:
    """Dit à la personne ce qui ne va pas dans un champ.

    Args:
        genre: Genre de l'erreur, donné par Pydantic.
        anglais: Phrase de Pydantic, gardée si CHAMPS n'en a pas pour ce genre.
        precisions: Ce que Pydantic ajoute, comme la limite dépassée.

    Returns:
        La phrase à montrer sous le champ.
    """
    if genre == "string_too_short" and precisions.get("min_length") == 1:
        # « 1 caractères au moins » ne dirait pas que le champ est vide.
        genre = "missing"
    return CHAMPS.get(genre, "{msg}").format(msg=anglais, **precisions)


async def _donnee_refusee(requete: Request, erreur: Exception) -> Response:
    """Répond à des données refusées, en nommant chaque champ en cause.

    FastAPI appelle cette fonction quand une demande ne suit pas la forme annoncée
    par la route. Le terminal reçoit aussi une ligne par champ.

    Args:
        requete: La demande reçue, pour la nommer dans le journal.
        erreur: Le refus, toujours une RequestValidationError.

    Returns:
        Une réponse 422, dont « erreurs » liste les champs refusés.
    """
    assert isinstance(erreur, RequestValidationError)  # noqa: S101
    # « loc » est le chemin du champ : ("body", "lignes", 0, "montant")
    # devient « body.lignes.0.montant ».
    return _refuser_les_champs(
        requete,
        [
            ErreurDeChamp(
                champ=".".join(str(partie) for partie in refus["loc"]),
                message=dire_le_refus(refus["type"], refus["msg"], refus.get("ctx", {})),
            )
            for refus in erreur.errors()
        ],
    )


async def _saisie_refusee(requete: Request, erreur: Exception) -> Response:
    """Répond à une saisie que le métier d'un module refuse (app/saisie.py).

    Args:
        requete: La demande reçue.
        erreur: Le refus, toujours une SaisieRefuseeError.

    Returns:
        La même réponse 422 que pour une donnée d'une autre forme que le contrat.
    """
    assert isinstance(erreur, SaisieRefuseeError)  # noqa: S101
    return _refuser_les_champs(
        requete,
        [
            ErreurDeChamp(champ=f"body.{champ}", message=raison)
            for champ, raison in erreur.refus.items()
        ],
        {f"body.{champ}": raison for champ, raison in erreur.au_journal.items()},
    )


async def _suite_refusee(requete: Request, erreur: Exception) -> Response:
    """Répond qu'un autre module, qui suit ce changement, ne l'accepte pas.

    Args:
        requete: La demande reçue, pour la nommer dans le journal.
        erreur: Le refus, toujours une SuiteRefuseeError.

    Returns:
        Une réponse 409. Elle ne nomme aucun champ à la page : ce ne serait pas l'un des siens.
    """
    assert isinstance(erreur, SuiteRefuseeError)  # noqa: S101
    raisons = lire_les_raisons(erreur)
    journal.warning(
        "✗ « %s » refuse la suite de %s\n  %s",
        erreur.module,
        nommer(requete.scope),
        "\n  ".join(_lisible(raison) for raison in raisons),
    )
    return repondre(
        Probleme(
            type="about:blank",
            title=_titre(409),
            status=409,
            detail=f"Rien n'a été enregistré : « {erreur.module} » suit ce changement, et ne "
            f"l'accepte pas. {' '.join(raisons)}",
        )
    )


def lire_les_raisons(erreur: SuiteRefuseeError) -> list[str]:
    """Dit pourquoi un autre module n'accepte pas la suite d'un changement.

    Args:
        erreur: Son refus.

    Returns:
        Une phrase par raison. Aucune ne montre une valeur de cet autre module : la personne n'a
        peut-être pas le droit de la voir, et le journal reçoit ces phrases aussi.
    """
    if isinstance(erreur.refus, VerrouilleError | DejaPrisError):
        return [str(erreur.refus)]
    if isinstance(erreur.refus, SaisieRefuseeError):
        return [f"{champ} : {raison}" for champ, raison in erreur.refus.au_journal.items()]
    return [
        f"{'.'.join(str(partie) for partie in refus['loc'])} : "
        + dire_le_refus(refus["type"], refus["msg"], refus.get("ctx", {}))
        for refus in erreur.refus.errors(include_input=False)
    ]


def _refuser_les_champs(
    requete: Request, champs: list[ErreurDeChamp], au_journal: Mapping[str, str] | None = None
) -> Response:
    """Répond que des champs ne conviennent pas, et l'écrit au journal.

    Args:
        requete: La demande reçue, pour la nommer dans le journal.
        champs: Les champs, et ce qui ne va pas dans chacun.
        au_journal: La phrase du journal, par champ, là où celle de la réponse montre une valeur.

    Returns:
        Une réponse 422, dont « erreurs » liste les champs.
    """
    # La valeur reçue n'est pas écrite : ce peut être un mot de passe.
    phrases = au_journal or {}
    journal.warning(
        "\n  ".join(
            [
                f"✗ Données refusées sur {nommer(requete.scope)}",
                # Un champ peut être refusé pour deux raisons : la liste les garde toutes.
                *(
                    f"{_lisible(refus.champ)} : {_lisible(phrases.get(refus.champ, refus.message))}"
                    for refus in champs
                ),
            ]
        )
    )
    return repondre(
        Probleme(
            type="about:blank",
            title=_titre(422),
            status=422,
            detail="Un ou plusieurs champs ne conviennent pas.",
            erreurs=champs,
        )
    )


class ErreursInternes:
    """Middleware qui transforme une erreur imprévue en réponse 500.

    Le client ne voit qu'une référence de huit caractères. Le journal reçoit la
    même, avec l'explication, et le carnet aussi, sans aucun message : l'utilisateur
    donne la référence au support, qui retrouve l'erreur.

    Attributes:
        app: Application à protéger.
        reglages: Réglages, qui décident de la forme du compte rendu.
        carnet: Où l'erreur est notée pour la console de diagnostic.
    """

    def __init__(self, app: ASGIApp, reglages: Reglages, carnet: Carnet) -> None:
        """Entoure une application ASGI.

        Args:
            app: Application à protéger, donnée par FastAPI.
            reglages: Réglages de l'application.
            carnet: Carnet de l'application.
        """
        self.app = app
        self.reglages = reglages
        self.carnet = carnet

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Transmet une demande, et répond à la place de l'application si elle échoue.

        Args:
            scope: Description de la demande, au sens de la norme ASGI.
            receive: Fonction qui lit la suite de la demande.
            send: Fonction qui envoie la réponse.

        Raises:
            Exception: L'erreur d'origine, si la réponse avait déjà commencé : il est
                alors trop tard pour en envoyer une autre.
        """
        # Le démarrage, l'arrêt et les WebSockets ne se terminent pas par une
        # réponse HTTP : rien à transformer.
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Une fois le code et les en-têtes envoyés, il est trop tard pour
        # répondre 500 : on note donc le code de la réponse, qui la commence.
        suivi = _Suivi(duree.suivre(scope))
        try:
            await self.app(scope, suivi.recevoir(receive), suivi.envoyer(send))
        except Exception as erreur:
            # La même référence va au client et au journal : elle permet de
            # retrouver l'erreur sans rien montrer de ses détails.
            reference = "".join(secrets.choice(ALPHABET) for _ in range(8))
            journal.error(rapport(erreur, scope, reference, self.reglages))
            self._noter(scope, suivi, erreur, reference)
            if suivi.statut:
                # Le début de la réponse est déjà parti : seule la coupure de
                # la connexion dit au client qu'elle est incomplète.
                raise
            reponse = repondre(
                Probleme(
                    type="about:blank",
                    title=_titre(500),
                    status=500,
                    detail=f"Une erreur est survenue. Référence à donner au support : {reference}.",
                    reference=reference,
                )
            )
            await reponse(scope, receive, send)
        else:
            self._noter(scope, suivi)

    def _noter(
        self,
        scope: Scope,
        suivi: _Suivi,
        erreur: Exception | None = None,
        reference: str = "",
    ) -> None:
        """Ajoute la demande au carnet si elle a échoué ou duré, ou si le mode détaillé est allumé.

        Un défaut du carnet ne change pas la réponse.

        Args:
            scope: Description de la demande. Son adresse et sa méthode viennent du visiteur : la
                note prend le modèle de la route, et une méthode connue.
            suivi: Ce qu'elle a duré, et ce qu'elle a demandé à la base.
            erreur: L'erreur imprévue, s'il y en a une.
            reference: Référence donnée au client.
        """
        try:
            secondes = suivi.secondes()
            route: str = getattr(scope.get("route"), "path", "")
            lente = secondes >= LENTE and bool(route)
            if lente and suivi.statut == HTTPStatus.SERVICE_UNAVAILABLE:
                # La base arrêtée fait attendre chaque page. Elle a sa propre alerte.
                lente = bool(suivi.mesure.faites)
            en_detail = bool(route) and self.carnet.detaille
            if erreur is None and not lente and not en_detail:
                return
            titres: Mapping[str, str] = getattr(scope["app"].state, "titres", {})
            note: dict[str, object] = {
                "sorte": "demande",
                "http.request.method": (
                    scope["method"] if scope["method"] in METHODES else "_OTHER"
                ),
                "http.route": route,
                "http.response.status_code": 500 if erreur else suivi.statut,
                "page": titres.get(partie(route), "") if route else "",
                "client": scope.get("state", {}).get("client_servi", ""),
                "duree_ms": round(secondes * 1000, 1),
                "base_ms": round(suivi.mesure.secondes * 1000, 1),
            }
            if erreur is not None:
                note |= {"reference": reference, **raconter(erreur, RACINE, _route(scope))}
            if lente or en_detail:
                note |= raconter_les_recherches(suivi.mesure, RACINE)
            if erreur is not None or lente:
                self.carnet.noter(note)
            else:
                self.carnet.detailler(note)
        except Exception:
            nom = f"L'erreur {reference}" if reference else "Une demande lente"
            journal.exception("✗ %s n'est pas notée pour le diagnostic", nom)


class _Suivi:
    """Suit une demande : le code de sa réponse, et le temps que l'application y a passé.

    Le visiteur qui envoie un gros fichier par un téléphone lent, ou qui en reçoit un, n'est pas une
    lenteur de l'application : ce temps est retiré.

    Attributes:
        mesure: Ce qu'elle demande à la base.
        statut: Code de la réponse, ou 0 tant qu'elle n'a pas commencé.
    """

    def __init__(self, mesure: duree.Mesure) -> None:
        """Commence à suivre.

        Args:
            mesure: Ce que la demande demande à la base.
        """
        self.mesure = mesure
        self.statut = 0
        self._depart = time.perf_counter()
        self._chez_le_visiteur = 0.0
        self._fin: float | None = None

    def secondes(self) -> float:
        """Dit le temps passé par l'application.

        Returns:
            Des secondes, jusqu'à la fin de la réponse, ou jusqu'ici si elle n'est pas partie
            entière. Ce que l'application fait ensuite ne fait attendre personne.
        """
        fin = time.perf_counter() if self._fin is None else self._fin
        return max(fin - self._depart - self._chez_le_visiteur, 0.0)

    def recevoir(self, receive: Receive) -> Receive:
        """Entoure la lecture de la demande.

        Args:
            receive: Fonction qui lit la suite de la demande.

        Returns:
            La même, chronométrée jusqu'au dernier morceau. Ensuite, l'application ne lit plus que
            pour savoir si le visiteur est parti, pendant qu'elle travaille.
        """
        entiere = False

        async def lire() -> Message:
            """Lit un morceau.

            Returns:
                Le morceau, au sens de la norme ASGI.
            """
            nonlocal entiere
            if entiere:
                return await receive()
            depart = time.perf_counter()
            message = await receive()
            self._chez_le_visiteur += time.perf_counter() - depart
            entiere = not message.get("more_body", False)
            return message

        return lire

    def envoyer(self, send: Send) -> Send:
        """Entoure l'envoi de la réponse.

        Args:
            send: Fonction qui envoie la réponse.

        Returns:
            La même, chronométrée.
        """

        async def ecrire(message: Message) -> None:
            """Transmet un morceau de réponse.

            Args:
                message: Le morceau, au sens de la norme ASGI.
            """
            if message["type"] == "http.response.start":
                self.statut = message["status"]
            depart = time.perf_counter()
            await send(message)
            self._chez_le_visiteur += time.perf_counter() - depart
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                self._fin = time.perf_counter()
                self.mesure.arreter()

        return ecrire


def rapport(erreur: Exception, scope: Scope, reference: str, reglages: Reglages) -> str:
    """Rédige ce que le journal dit d'une erreur imprévue.

    En production, la trace entière : on ne pourra peut-être pas reproduire
    l'erreur. En développement, un bloc court, et la trace seulement avec
    « kora dev --trace ».

    Args:
        erreur: L'erreur imprévue.
        scope: Description de la demande qui l'a provoquée.
        reference: Référence donnée au client.
        reglages: Réglages, qui décident de la forme.

    Returns:
        Le texte à écrire dans le journal, sur plusieurs lignes.
    """
    entete = f"✗ Erreur sur {nommer(scope)}"
    trace = "".join(traceback.format_exception(erreur)).rstrip()
    if not reglages.developpement:
        # Décalée, lignes vides comprises : la page « Journaux » sait ainsi où l'erreur finit, et
        # montre son message avec sa référence.
        suite = textwrap.indent(trace, "  ", lambda _: True)
        return f"{entete}, référence {reference}\n{suite}"
    lignes = [entete, *expliquer(erreur, RACINE, _route(scope)), f"Référence : {reference}"]
    if not reglages.trace:
        return "\n  ".join([*lignes, "Trace complète : kora dev --trace"])
    return "\n  ".join(lignes) + "\n" + trace


def nommer(scope: Scope) -> str:
    """Nomme une demande dans le journal, par exemple « GET /api/etat ».

    Les paramètres de l'adresse sont laissés de côté : ils peuvent contenir des
    données personnelles, qui n'ont rien à faire dans un journal.

    Args:
        scope: Description de la demande.

    Returns:
        La méthode et le chemin. Un saut de ligne y est remplacé par son code : un
        visiteur ajouterait sinon de fausses lignes au journal.
    """
    return f"{scope['method']} {_lisible(scope['path'])}"


def _lisible(texte: str) -> str:
    """Prépare pour le journal un texte qu'un visiteur a pu écrire, comme le nom d'un champ.

    Args:
        texte: Le texte reçu.

    Returns:
        Le même, où chaque caractère qui ne s'affiche pas est remplacé par son code. Un saut de
        ligne ajouterait sinon de fausses lignes, et une séquence de terminal en cacherait.
    """
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in texte)


def _route(scope: Scope) -> Endroit | None:
    """Cherche où la route demandée est écrite dans le code.

    Sert quand l'erreur vient d'une bibliothèque sans passer par le projet, par
    exemple si la réponse d'une route ne suit pas la forme annoncée.

    Args:
        scope: Description de la demande. FastAPI y range la fonction de la route
            dans « endpoint » quand il l'a trouvée.

    Returns:
        La première ligne de la fonction, ou None si aucune route ne correspond.
    """
    # FastAPI range la fonction de la route dans « endpoint » quand il la trouve.
    code = getattr(scope.get("endpoint"), "__code__", None)
    if code is None:
        return None
    return Endroit(code.co_filename, code.co_firstlineno, code.co_name)
