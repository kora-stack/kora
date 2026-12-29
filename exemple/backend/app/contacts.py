"""Téléphone, adresse e-mail et lien web : la règle de chacun.

La page a la même règle, dans « frontend/src/lib/contacts.ts » : changez les deux ensemble. Un champ
passe par « Controle » (app/saisie.py), qui dit à la personne quoi écrire.

Une règle écarte une faute de frappe, et ce qui serait dangereux à ouvrir. Elle ne dit pas que le
numéro ou l'adresse existe : seul un appel ou un envoi le prouverait.
"""

import re
import unicodedata
from typing import Final

LONGUEURS: Final = {"telephone": 40, "email": 254, "web": 500}
"""Caractères gardés, au plus. Le contrat d'un module a les mêmes nombres."""

_TELEPHONE = re.compile(r"\(?\+?[0-9 .()-]+")
_CHIFFRES = range(6, 16)
"""Chiffres d'un numéro : de ceux d'un petit pays aux quinze d'un numéro international."""

_PROTOCOLE = re.compile(r"[a-z][a-z0-9+.-]*:(?![0-9])|//", re.IGNORECASE)
"""Début d'une adresse qui dit déjà comment s'ouvrir. « exemple.ci:8080 » n'en est pas un."""

# « [^\W_] » : une lettre ou un chiffre, accents compris. Un nom et un mot de passe devant l'adresse
# n'y entrent pas : « https://banque.ci@autre.ci » mènerait à « autre.ci ».
# Le « _ » du milieu sert sur un réseau local : « http://mon_serveur ».
_MOT = r"[^\W_](?:[\w-]*[^\W_])?"
_PORT = r"(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[0-9]{1,4})"
_LIEN = re.compile(
    rf"https?://{_MOT}(?:\.{_MOT})*\.?(?::{_PORT})?(?:[/?#][^\s<>\"\\]*)?", re.IGNORECASE
)
_SANS_PROTOCOLE = re.compile(rf"{_MOT}(?:\.{_MOT})+\.?(?![^:/?#])")

_ESPACES = r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+"
"""Ceux de la page. Le « \\s » de Python en compte d'autres : une même saisie passerait ici, et pas
dans la page."""


_EFFACE = re.compile(r"Effacé(?: [0-9a-f]{12})?")
"""Ce que l'effacement d'une personne laisse dans un champ obligatoire : « EFFACE » de
app/base/tables.py."""


def est_efface(texte: str) -> bool:
    """Reconnaît ce que l'effacement d'une personne a laissé dans un champ obligatoire.

    Args:
        texte: La valeur du champ.

    Returns:
        Vrai pour « Effacé ». La fiche se modifie alors encore, sans redemander ce que l'on a promis
        d'oublier.
    """
    return _EFFACE.fullmatch(texte) is not None


def _nettoyer(texte: str) -> str:
    """Retire ce qu'un copier-coller ajoute sans que rien ne le montre.

    Args:
        texte: Ce qui a été saisi.

    Returns:
        Le texte, sans signe invisible ni espace autour.
    """
    normal = unicodedata.normalize("NFC", texte)
    visible = "".join(signe for signe in normal if unicodedata.category(signe) != "Cf")
    return re.sub(rf"\A{_ESPACES}|{_ESPACES}\Z", "", visible)


def lire_un_telephone(texte: str) -> str | None:
    """Lit un numéro de téléphone, sans changer la façon dont il est écrit.

    Args:
        texte: Ce qui a été saisi.

    Returns:
        Le numéro, une seule espace entre deux groupes, ou None si ce n'en est pas un.

    Example:
        ::

            lire_un_telephone(" +225 07  00 00 00 00 ")  # « +225 07 00 00 00 00 »
    """
    numero = re.sub(_ESPACES, " ", _nettoyer(texte))
    chiffres = sum(signe.isdecimal() for signe in numero)
    convient = (
        _TELEPHONE.fullmatch(numero) is not None
        and chiffres in _CHIFFRES
        and len(numero) <= LONGUEURS["telephone"]
    )
    return numero if convient else None


def est_un_email(texte: str) -> bool:
    """Écarte une faute de frappe évidente. Seul un envoi prouverait que l'adresse existe.

    Args:
        texte: Adresse sans espace autour.

    Returns:
        Vrai pour « awa@exemple.ci » comme pour « awa@serveur ».
    """
    nom, _, domaine = texte.rpartition("@")
    return (
        bool(nom and domaine)
        and "@" not in nom
        and len(texte) <= LONGUEURS["email"]
        and texte.isprintable()
        and re.search(r"[\s<>,;\"]", texte) is None
    )


def lire_un_email(texte: str) -> str | None:
    """Lit une adresse e-mail.

    Args:
        texte: Ce qui a été saisi.

    Returns:
        L'adresse, avec ses majuscules, ou None si ce n'en est pas une.
    """
    adresse = _nettoyer(texte)
    return adresse if est_un_email(adresse) else None


def lire_un_lien(texte: str) -> str | None:
    """Lit l'adresse d'une page web, que l'écran pourra ouvrir sans danger.

    Seuls « http » et « https » passent : « javascript: » exécuterait du code dans la page de qui
    touche le lien.

    Args:
        texte: Ce qui a été saisi.

    Returns:
        L'adresse, avec « https:// » devant s'il manquait, ou None si ce n'en est pas une.

    Example:
        ::

            lire_un_lien("exemple.ci/menu")  # « https://exemple.ci/menu »
    """
    lien = _nettoyer(texte)
    if len(lien) > LONGUEURS["web"]:
        return None
    if _PROTOCOLE.match(lien) is None:
        # Sans point, « bonjour » deviendrait une adresse.
        if _SANS_PROTOCOLE.match(lien) is None:
            return None
        lien = f"https://{lien}"
    convient = (
        _LIEN.fullmatch(lien) is not None and lien.isprintable() and len(lien) <= LONGUEURS["web"]
    )
    return lien if convient else None
