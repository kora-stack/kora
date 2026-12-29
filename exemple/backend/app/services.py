"""Services extérieurs : le code secret que chacun demande, comme celui des SMS.

Le développeur annonce ses services dans app/projet.py. Le client donne le code sur son serveur, une
fois l'application installée : il n'est ni dans le code, ni dans le paquet livré. Il vaut pour toute
l'installation, même quand plusieurs clients s'en servent.

« python -m app.services » écrit la liste annoncée, que « kora build » met dans le paquet.

Example:
    Dans app/projet.py::

        SERVICES: Mapping[str, str] = {"sms": "Clé du service de SMS"}

    Là où un SMS part::

        from app import services

        entetes = {"Authorization": f"Bearer {services.secret('sms')}"}
"""

import json
import logging
import re
import sys
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

from app import projet

journal = logging.getLogger("app")

_FORME = re.compile(r"[a-z][a-z0-9_]{0,29}")
"""Un nom de service. Il finit dans une variable d'environnement, et dans une commande."""

_TITRE_MAX = 120
_NOMBRE_MAX = 20

_ESPACES_INSECABLES = str.maketrans({"\u00a0": " ", "\u202f": " "})
"""Celles qu'un titre en français met devant « : » ou « ? »."""

_codes: dict[str, str] = {}
"""Les codes réglés, par nom de service. « regler » les donne, au démarrage."""

_CODE_MIN = 6
"""En dessous, un code n'est pas cherché dans le journal : « 12 » y est partout."""

_masques: dict[str, str] = {}
"""Ce que « masquer » remplace, et par quoi. Le plus long d'abord."""


class ServiceNonRegleError(Exception):
    """Personne n'a encore donné le code d'un service. Le message peut être montré.

    Dans une route, il donne une réponse 503. Dans un travail, il s'écrit à la page « Travaux ».
    """


def annonces() -> dict[str, str]:
    """Donne les services dont se sert l'application.

    Returns:
        Ce que le client lit pour chacun, par nom. Vide si l'application n'en a pas.

    Raises:
        ValueError: SERVICES, dans app/projet.py, est mal rempli, ou en a trop.
    """
    # Un projet créé avant les services n'a pas ce nom.
    services: Mapping[str, str] = getattr(projet, "SERVICES", {})
    if len(services) > _NOMBRE_MAX:
        raise ValueError(
            f"SERVICES, dans app/projet.py : {len(services)} services ; le maximum est de"
            f" {_NOMBRE_MAX}."
        )
    for nom, titre in services.items():
        if _FORME.fullmatch(nom) is None:
            raise ValueError(
                f"SERVICES, dans app/projet.py : « {nom} » n'est pas un nom de service. Prenez des"
                " minuscules sans accent, des chiffres et « _ », comme « sms »."
            )
        lisible = titre.translate(_ESPACES_INSECABLES)
        if not lisible.strip() or len(titre) > _TITRE_MAX or not lisible.isprintable():
            raise ValueError(
                f"SERVICES, dans app/projet.py : dites en une ligne, de {_TITRE_MAX} caractères au"
                f" plus, ce que le client doit donner pour « {nom} »."
            )
    return dict(services)


def variable(nom: str) -> str:
    """Donne le nom de la variable d'environnement qui porte le code d'un service.

    Args:
        nom: Le service, comme « sms ».

    Returns:
        Le nom de la variable, comme « KORA_SERVICE_SMS ».
    """
    return f"KORA_SERVICE_{nom.upper()}"


def lire(environnement: Mapping[str, str]) -> dict[str, str]:
    """Lit les codes des services annoncés.

    Args:
        environnement: Variables à lire, d'ordinaire os.environ.

    Returns:
        Le code de chaque service réglé, par nom. Une variable vide vaut une variable absente.

    Raises:
        ValueError: SERVICES, dans app/projet.py, est mal rempli.
    """
    return {nom: code for nom in annonces() if (code := environnement.get(variable(nom), ""))}


def regler(codes: Mapping[str, str]) -> None:
    """Donne à l'application les codes de ses services. Appelée une fois, à sa préparation.

    Le journal n'écrit ensuite plus aucun d'eux : voir « masquer ». Un test l'appelle aussi, avec un
    faux code.

    Args:
        codes: Le code de chaque service, par nom. Ils remplacent les précédents.

    Example:
        Dans un test::

            services.regler({"sms": "code-d-essai"})
    """
    _codes.clear()
    _codes.update(codes)
    formes = {
        forme: f"[code de {nom}]"
        for nom, code in codes.items()
        for forme in _formes(code)
        if len(forme) >= _CODE_MIN
    }
    _masques.clear()
    _masques.update(sorted(formes.items(), key=lambda paire: -len(paire[0])))
    # Tout le journal passe par là, celui d'uvicorn et des bibliothèques aussi.
    if not isinstance(fabrique := logging.getLogRecordFactory(), _SansCode):
        logging.setLogRecordFactory(_SansCode(fabrique))


def _formes(code: str) -> set[str]:
    """Donne les façons dont un code peut paraître dans un message d'erreur.

    Args:
        code: Le code.

    Returns:
        Tel quel, dans une adresse, comme Python et JSON l'écrivent, et chaque ligne d'une clé.
    """
    return {
        code,
        quote(code, safe=""),
        quote(code),
        repr(code)[1:-1],
        repr(code.encode())[2:-1],
        json.dumps(code)[1:-1],
        *(ligne for ligne in code.split("\n") if not ligne.startswith("-----")),
    }


def masquer(texte: str) -> str:
    """Remplace dans un texte chaque code réglé par « [code de sms] ».

    Une bibliothèque peut citer dans son erreur l'en-tête ou l'adresse qu'elle refuse, et le code
    avec.

    Args:
        texte: Ce qui va être écrit ou montré.

    Returns:
        Le texte, sans aucun code.
    """
    for forme, remplacant in _masques.items():
        texte = texte.replace(forme, remplacant)
    return texte


class _SansCode:
    """Fabrique les lignes du journal, sans aucun code de service, traces comprises."""

    def __init__(self, fabrique: Callable[..., logging.LogRecord]) -> None:
        """Garde la fabrique d'avant.

        Args:
            fabrique: Celle qui fait vraiment les lignes.
        """
        self._fabrique = fabrique
        self._trace = logging.Formatter().formatException

    def __call__(self, *args: Any, **nommes: Any) -> logging.LogRecord:  # noqa: ANN401
        """Fabrique une ligne. Elle ne change que si elle porte un code.

        Args:
            *args: Ce que « logging » donne, dans son ordre.
            **nommes: Le reste, par nom.

        Returns:
            La ligne.
        """
        ligne = self._fabrique(*args, **nommes)
        if not _masques:
            return ligne
        try:
            message = ligne.getMessage()
        except Exception:
            # Un message mal écrit : « logging » le dira lui-même.
            return ligne
        if (sur := masquer(message)) != message:
            ligne.msg, ligne.args = sur, None
        if ligne.exc_info and ligne.exc_info[0] is not None:
            trace = self._trace(ligne.exc_info)
            if (sure := masquer(trace)) != trace:
                # « logging » écrit ce texte s'il est là. L'erreur elle-même ne va pas plus loin.
                ligne.exc_text, ligne.exc_info = sure, None
        return ligne


def est_regle(nom: str) -> bool:
    """Dit si le code d'un service a été donné, pour ne pas proposer ce qui échouerait.

    Args:
        nom: Le service, comme « sms ».

    Returns:
        Vrai si « secret » le rendra.
    """
    return nom in _codes


def secret(nom: str) -> str:
    """Donne le code secret d'un service. À appeler au moment de s'en servir.

    Ne l'écrivez ni dans la base, ni dans le journal, ni dans une réponse : la page n'en a jamais
    besoin.

    Args:
        nom: Le service, tel qu'annoncé dans app/projet.py, comme « sms ».

    Returns:
        Son code, tel que le client l'a donné.

    Raises:
        KeyError: Ce service n'est pas annoncé dans app/projet.py.
        ServiceNonRegleError: Personne n'a encore donné son code.
    """
    if nom in _codes:
        return _codes[nom]
    titre = annonces().get(nom)
    if titre is None:
        raise KeyError(f"« {nom} » n'est pas annoncé dans SERVICES, dans app/projet.py")
    raise ServiceNonRegleError(
        f"Il manque un réglage sur le serveur : « {titre} ». Prévenez la personne qui s'en occupe."
    )


def prevenir(*, developpement: bool) -> None:
    """Écrit au journal, au démarrage, le nom de chaque service encore sans code.

    L'application démarre quand même : tout le reste sert.

    Args:
        developpement: Vrai sous « kora dev » : le code se met alors dans le fichier « .env ».
    """
    for nom, titre in annonces().items():
        if est_regle(nom):
            continue
        faire = (
            f"écrivez {variable(nom)}=… dans le fichier .env, puis relancez « kora dev »"
            if developpement
            else f"donnez-le avec « kora-wrapper secret regler {nom} »"
        )
        journal.warning("⚠ Service « %s » sans code (%s) : %s", nom, titre, faire)


def _ecrire_la_liste() -> None:
    """Écrit sur la sortie les services annoncés, en JSON, pour « kora build »."""
    liste = [{"nom": nom, "titre": titre} for nom, titre in annonces().items()]
    sys.stdout.write(json.dumps(liste, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    _ecrire_la_liste()
