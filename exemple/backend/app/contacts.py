"""Téléphone, adresse e-mail et lien web : la règle de chacun.

La page a la même règle, dans « frontend/src/lib/contacts.ts » : changez les deux ensemble. Un champ
passe par « Controle » (app/saisie.py), qui dit à la personne quoi écrire.

Une règle écarte une faute de frappe, et ce qui serait dangereux à ouvrir. Elle ne dit pas que le
numéro ou l'adresse existe : seul un appel ou un envoi le prouverait.
"""

import re
import unicodedata
from dataclasses import dataclass
from itertools import islice
from typing import Final, Literal

LONGUEURS: Final = {"telephone": 40, "email": 254, "web": 500}
"""Caractères gardés, au plus. Le contrat d'un module a les mêmes nombres."""

_TELEPHONE = re.compile(r"\(?\+?[0-9 .()-]+")
_CHIFFRES = range(6, 16)
"""Chiffres d'un numéro : de ceux d'un petit pays aux quinze d'un numéro international."""

type CodePays = Literal["BF", "BJ", "CI", "CM", "FR", "GH", "GN", "GW", "ML", "NE", "SN", "TG"]
"""Pays dont Kora connaît la règle, en deux lettres."""


@dataclass(frozen=True, slots=True)
class Pays:
    """Ce qu'il faut savoir des numéros d'un pays.

    Attributes:
        indicatif: Ce qui se compose après le « + ».
        groupes: Taille de chaque groupe de chiffres, comme on les lit dans le pays. Leur somme est
            le nombre de chiffres : une ligne par longueur permise.
        exemple: Un numéro qui n'est à personne, tel qu'on l'écrit dans le pays.
        zero: Vrai si un 0 s'écrit devant dans le pays, et disparaît après l'indicatif.
    """

    indicatif: str
    groupes: tuple[tuple[int, ...], ...]
    exemple: str
    zero: bool = False


_PAR_DEUX = (2, 2, 2, 2)

PAYS: Final[dict[CodePays, Pays]] = {
    "BF": Pays("226", (_PAR_DEUX,), "70 00 00 00"),
    "BJ": Pays("229", ((2, *_PAR_DEUX),), "01 00 00 00 00"),
    "CI": Pays("225", ((2, *_PAR_DEUX),), "07 00 00 00 00"),
    "CM": Pays("237", ((1, *_PAR_DEUX),), "6 00 00 00 00"),
    "FR": Pays("33", ((1, *_PAR_DEUX),), "06 39 98 00 00", zero=True),
    "GH": Pays("233", ((2, 3, 4),), "010 000 0000", zero=True),
    "GN": Pays("224", ((3, 2, 2, 2), _PAR_DEUX), "620 00 00 00"),
    "GW": Pays("245", ((3, 3, 3),), "950 000 000"),
    "ML": Pays("223", (_PAR_DEUX,), "70 00 00 00"),
    "NE": Pays("227", (_PAR_DEUX,), "90 00 00 00"),
    "SN": Pays("221", ((2, 3, 2, 2),), "77 000 00 00"),
    "TG": Pays("228", (_PAR_DEUX,), "90 00 00 00"),
}
"""La règle de chaque pays, lue dans libphonenumber le 29 décembre 2026.

Seule la longueur est contrôlée : un opérateur reçoit de nouveaux débuts de numéro, et la règle
deviendrait fausse sans que personne le voie. Pour ajouter un pays, écrivez sa ligne ici, dans
« CodePays », et dans « frontend/src/lib/contacts.ts »."""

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


def lire_un_telephone(texte: str, pays: CodePays | None = None) -> str | None:
    """Lit un numéro de téléphone.

    Args:
        texte: Ce qui a été saisi.
        pays: Pays du champ, comme « CI ». Un numéro n'a alors qu'une écriture, avec son indicatif,
            et doit avoir le nombre de chiffres du pays. Un numéro étranger passe avec son « + ».
            Sans pays, le numéro garde la façon dont il est écrit.

    Returns:
        Le numéro, une seule espace entre deux groupes, ou None si ce n'en est pas un.

    Example:
        ::

            lire_un_telephone(" +225 07  00 00 00 00 ")  # « +225 07 00 00 00 00 »
            lire_un_telephone("07.00.00.00.00", "CI")  # « +225 07 00 00 00 00 »
            lire_un_telephone("07 00 00 00", "CI")  # None : il manque deux chiffres
    """
    numero = re.sub(_ESPACES, " ", _nettoyer(texte))
    if _TELEPHONE.fullmatch(numero) is None or len(numero) > LONGUEURS["telephone"]:
        return None
    if pays is not None:
        return _lire_dans_un_pays(numero, PAYS[pays])
    return numero if sum(signe.isdecimal() for signe in numero) in _CHIFFRES else None


def compter_les_chiffres(pays: CodePays) -> str:
    """Dit combien de chiffres une personne écrit pour un numéro de son pays.

    Args:
        pays: Le pays.

    Returns:
        « 10 », ou « 9 ou 8 » si le pays a deux longueurs.
    """
    regle = PAYS[pays]
    return " ou ".join(str(sum(groupes) + regle.zero) for groupes in regle.groupes)


def _lire_dans_un_pays(numero: str, pays: Pays) -> str | None:
    """Écrit un numéro de la seule façon que le champ garde.

    Args:
        numero: Des chiffres et les signes permis entre eux.
        pays: Le pays du champ.

    Returns:
        Le numéro avec son indicatif, ou None si le compte des chiffres n'est pas bon.
    """
    chiffres = re.sub("[^0-9]", "", numero)
    if "+" not in numero:
        # D'abord le numéro du pays : dix chiffres qui commencent par 00 en sont peut-être un.
        ici = _grouper(chiffres, pays, avec_zero=pays.zero)
        if ici is not None:
            return ici
        if not chiffres.startswith("00"):
            # « 225 07 00 00 00 00 » : le + est oublié, mais le compte est exact.
            suite = chiffres.removeprefix(pays.indicatif)
            return None if suite == chiffres else _grouper(suite, pays)
        chiffres = chiffres[2:]
        numero = re.sub("^[^0-9]*0[^0-9]*0", "", numero)
    for autre in PAYS.values():
        if chiffres.startswith(autre.indicatif):
            return _grouper(chiffres.removeprefix(autre.indicatif), autre)
    # Le « (0) » de « +44 (0)20 » se lit, mais ne se compose pas depuis l'étranger.
    groupes = re.findall("[0-9]+", numero.replace("(0)", " ", 1))
    if chiffres.startswith("0") or sum(map(len, groupes)) not in _CHIFFRES:
        return None
    return "+" + " ".join(groupes)


def _grouper(chiffres: str, pays: Pays, *, avec_zero: bool | None = None) -> str | None:
    """Écrit un numéro d'un pays connu, avec son indicatif et ses groupes.

    Args:
        chiffres: Ses chiffres, sans l'indicatif.
        pays: Son pays.
        avec_zero: Vrai si le 0 du pays doit être là, faux s'il n'existe pas. Sans rien, il peut
            être là ou non : « +33 (0)6 » et « +33 6 » se lisent tous deux.

    Returns:
        Le numéro, ou None si le compte des chiffres n'est pas bon.
    """
    if avec_zero is None:
        avec_zero = pays.zero and chiffres.startswith("0")
    if avec_zero:
        if not chiffres.startswith("0"):
            return None
        chiffres = chiffres[1:]
        if chiffres.startswith("0"):
            # « 0033 6 12 34 5 » : un numéro international trop court, et non un numéro du pays.
            return None
    for groupes in pays.groupes:
        if sum(groupes) == len(chiffres):
            suite = iter(chiffres)
            return " ".join(
                [f"+{pays.indicatif}", *("".join(islice(suite, taille)) for taille in groupes)]
            )
    return None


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
