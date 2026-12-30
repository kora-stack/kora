"""Ce qu'une personne a écrit dans une case, changé en la valeur que le contrat attend.

Rien n'est deviné : ce qui se lit de deux façons est refusé, et la raison dit quoi écrire.
"""

import math
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import get_origin

from pydantic import NaiveDatetime

from app.forme import liste_de_choix
from app.saisie import normaliser

OBLIGATOIRE = "Cette case est obligatoire."
_ENTIER = "Un nombre entier est attendu, comme 12."
_NOMBRE = "Un nombre est attendu, sans unité, comme 1250,50."
_DATE = "Une date est attendue, comme 31/12/2026."
_HEURE = "Une heure est attendue, comme 14:30."
_JOUR_ET_HEURE = "Une date avec son heure est attendue, comme 31/12/2026 20:30."
_SANS_SECONDES = "Une heure sans les secondes est attendue, comme 14:30."
_OUI_NON = "Écrivez Oui ou Non."
_CHOIX_MONTRES = 10
# Entre deux choix d'une même case. « controler_la_colonne » refuse un nom de choix qui en porte un.
ENTRE_DEUX_CHOIX = re.compile(r"[,;\n]")

# Le point ou la virgule des milliers, ou celui des décimales : « 1.250 » se lit des deux façons.
# « 0,125 » ne se lit que d'une : personne n'écrit zéro millier.
_AMBIGU = re.compile(r"-?(?!0[.,])[0-9]{1,3}([.,][0-9]{3})+")
# Avec un nombre qui n'est pas une somme, une virgule est toujours celle des décimales : « 12,125 ».
_POINT_AMBIGU = re.compile(r"-?[1-9][0-9]{0,2}(\.[0-9]{3})+")
_SOMME = re.compile(r"-?[0-9]+([.,][0-9]+)?")
_ENTIER_ECRIT = re.compile(r"-?[0-9]{1,30}")
_JOUR_FRANCAIS = re.compile(r"([0-9]{1,2})[/.-]([0-9]{1,2})[/.-]([0-9]{4})")
_JOUR_DU_CONTRAT = re.compile(r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})")
# « 14:30 », « 14h30 », « 14 h 30 » ou « 8 h ». Des secondes à zéro ne disent rien de plus.
_HEURE_ECRITE = re.compile(r"([0-9]{1,2})(?::([0-9]{2})(?::00)?|\s?[hH](?:\s?([0-9]{2}))?)")
# Entre le jour et l'heure : une espace, « à », ou le « T » du contrat.
_ENTRE_LES_DEUX = re.compile(r"\s+à\s+|\s+|(?<=[0-9])T(?=[0-9])")


class CaseRefuseeError(Exception):
    """Ce que porte une case ne convient pas. Le message dit quoi y écrire."""


def simplifier(texte: str) -> str:
    """Donne la même écriture à deux titres, ou deux choix, qui se lisent pareil.

    Args:
        texte: Ce qui est écrit.

    Returns:
        Le texte sans accents, ligatures, majuscules, espaces en trop, ni l'étoile d'une colonne
        obligatoire.
    """
    lettres = unicodedata.normalize("NFKD", texte)
    sans = "".join(lettre for lettre in lettres if not unicodedata.combining(lettre))
    # Unicode ne sépare pas « œ » : « L'oeuf » se tape souvent sans lui.
    simple = sans.replace("’", "'").casefold().replace("œ", "oe").replace("æ", "ae")
    return " ".join(simple.split()).rstrip(" *:")


_LETTRES = str.maketrans(
    dict(zip("øłđɛɔŋɲɩʋɓɗɣ\u2010\u2013\u2019\u2018\u02bc", "oldeonniubdg--'''", strict=True))
    | {"œ": "oe", "æ": "ae", "ß": "ss"}
)


def sans_accent(texte: str) -> str:
    """Retire accents et majuscules, comme « kora_sans_accent » le fait dans la base.

    Pour comparer deux noms du même fichier selon la règle qui les comparerait une fois enregistrés.
    « simplifier » va plus loin : elle réunit les espaces, ce qui convient à un titre, pas à un nom.

    Args:
        texte: Le nom.

    Returns:
        Sa clé. Deux noms de même clé se lisent pareil.

    Example:
        ::

            sans_accent("Élise") == sans_accent("ELISE")
    """
    lettres = unicodedata.normalize("NFKD", texte)
    sans = "".join(lettre for lettre in lettres if not "\u0300" <= lettre <= "\u036f")
    return sans.lower().translate(_LETTRES)


def est_vide(case: object) -> bool:
    """Dit si une case n'a rien, ou seulement des espaces.

    Args:
        case: La case.

    Returns:
        Vrai si rien n'y est écrit.
    """
    return case is None or (isinstance(case, str) and not case.strip())


def ecrire_la_case(case: object) -> str:
    """Écrit ce que porte une case, quelle qu'elle soit.

    Pour une valeur que la base garde, prenez « lire_un_texte ».

    Args:
        case: La case.

    Returns:
        Le texte. Un nombre y est tel quel : ni les zéros que sa mise en forme ajoute devant, ni son
        signe « % » n'y sont, car le fichier ne les donne pas.
    """
    match case:
        case bool():
            return "Oui" if case else "Non"
        case int() | float():
            return _ecrire(_nombre(case))
        case datetime():
            return case.strftime(f"%d/%m/%Y {_heure(case)}")
        case date():
            return case.strftime("%d/%m/%Y")
        case time():
            return case.strftime(_heure(case))
        case timedelta():
            minutes, secondes = divmod(round(case.total_seconds()), 60)
            suite = f":{secondes:02}" if secondes else ""
            return f"{minutes // 60}:{minutes % 60:02}{suite}"
        case _:
            return normaliser(str(case))


def lire_un_texte(case: object) -> str:
    """Lit un texte à garder.

    Args:
        case: La case.

    Returns:
        Le texte, écrit comme par « ecrire_la_case ».

    Raises:
        CaseRefuseeError: Il porte un signe que rien ne montre, et que la base refuserait.
    """
    if isinstance(case, float) and not math.isfinite(case):
        raise CaseRefuseeError("Ce nombre est trop grand.")
    texte = ecrire_la_case(case)
    if any(unicodedata.category(signe) == "Cc" and signe not in "\n\r\t" for signe in texte):
        raise CaseRefuseeError("Cette case contient un caractère invisible. Écrivez-la à nouveau.")
    return texte


def _heure(case: datetime | time) -> str:
    """Choisit comment écrire une heure, sans perdre ses secondes.

    Args:
        case: L'heure.

    Returns:
        Le format, avec les secondes s'il y en a.
    """
    return "%H:%M:%S" if case.second else "%H:%M"


def lire_un_entier(case: object) -> int:
    """Lit un nombre entier.

    Args:
        case: La case.

    Returns:
        Le nombre.

    Raises:
        CaseRefuseeError: Ce n'en est pas un.
    """
    if isinstance(case, int | float) and not isinstance(case, bool):
        nombre = _nombre(case)
        if nombre.is_finite() and nombre == nombre.to_integral_value():
            return int(nombre)
    elif isinstance(case, str) and _ENTIER_ECRIT.fullmatch(ecrit := _serrer(case)):
        return int(ecrit)
    raise CaseRefuseeError(_ENTIER)


def lire_une_somme(case: object) -> Decimal:
    """Lit un nombre à virgule, comme un prix.

    Args:
        case: La case.

    Returns:
        Le nombre.

    Raises:
        CaseRefuseeError: Ce n'en est pas un, ou il se lit de deux façons.
    """
    if isinstance(case, int | float) and not isinstance(case, bool):
        if (nombre := _nombre(case)).is_finite():
            return nombre
    elif isinstance(case, str):
        ecrit = _serrer(case)
        if _AMBIGU.fullmatch(ecrit):
            raise CaseRefuseeError(
                f"« {ecrit} » se lit de deux façons. Écrivez les milliers sans point ni virgule, "
                "comme 1250 ou 1250,50."
            )
        if _SOMME.fullmatch(ecrit):
            return Decimal(ecrit.replace(",", "."))
    raise CaseRefuseeError(_NOMBRE)


def lire_un_nombre(case: object) -> Decimal:
    """Lit un nombre qui n'est pas une somme, comme un poids de 12,125 kg.

    La page le lit de la même façon (src/lib/champs.ts) : sa virgule est celle des décimales.

    Args:
        case: La case.

    Returns:
        Le nombre.

    Raises:
        CaseRefuseeError: Ce n'en est pas un, ou il se lit de deux façons, comme « 1.250 ».
    """
    if isinstance(case, str):
        ecrit = _serrer(case)
        if _POINT_AMBIGU.fullmatch(ecrit):
            raise CaseRefuseeError(f"« {ecrit} » se lit de deux façons. Écrivez 1250, ou 1,25.")
        if _SOMME.fullmatch(ecrit):
            return Decimal(ecrit.replace(",", "."))
    return lire_une_somme(case)


def lire_un_jour(case: object) -> date:
    """Lit une date. Le jour vient avant le mois.

    Args:
        case: La case.

    Returns:
        La date.

    Raises:
        CaseRefuseeError: Ce n'en est pas une, ou elle porte une heure.
    """
    match case:
        case datetime():
            if case.time() == time():
                return case.date()
            raise CaseRefuseeError("Une date sans heure est attendue, comme 31/12/2026.")
        case date():
            return case
        case str():
            ecrit = case.strip()
            if trouve := _JOUR_FRANCAIS.fullmatch(ecrit):
                jour, mois, annee = trouve.groups()
            elif trouve := _JOUR_DU_CONTRAT.fullmatch(ecrit):
                annee, mois, jour = trouve.groups()
            else:
                raise CaseRefuseeError(_DATE)
            try:
                return date(int(annee), int(mois), int(jour))
            except ValueError:
                raise CaseRefuseeError(f"« {ecrit} » n'existe pas au calendrier.") from None
        case _:
            raise CaseRefuseeError(_DATE)


def lire_une_heure(case: object) -> time:
    """Lit une heure, sans date.

    Args:
        case: La case.

    Returns:
        L'heure, à la minute.

    Raises:
        CaseRefuseeError: Ce n'en est pas une, ou elle porte une date ou des secondes.
    """
    match case:
        case datetime():
            raise CaseRefuseeError("Une heure sans date est attendue, comme 14:30.")
        case time():
            return _a_la_minute(datetime.combine(date(2000, 1, 1), case)).time()
        case timedelta() if timedelta() <= case < timedelta(days=1):
            # Une cellule mise en forme comme une durée.
            return _a_la_minute(datetime(2000, 1, 1) + case).time()  # noqa: DTZ001
        case str() if trouve := _HEURE_ECRITE.fullmatch(case.strip()):
            heures, minutes, apres_h = trouve.groups()
            try:
                return time(int(heures), int(minutes or apres_h or 0))
            except ValueError:
                raise CaseRefuseeError(f"L'heure « {case.strip()} » n'existe pas.") from None
        case _:
            raise CaseRefuseeError(_HEURE)


def lire_un_jour_et_son_heure(case: object) -> datetime:
    """Lit une date avec son heure, celle du lieu.

    Une date seule est refusée : Excel ne la distingue pas de minuit, et un rendez-vous sans heure
    serait donné pour minuit.

    Args:
        case: La case.

    Returns:
        La date et l'heure, à la minute et sans fuseau.

    Raises:
        CaseRefuseeError: L'une des deux manque ou n'existe pas, ou l'heure porte des secondes.
    """
    match case:
        case datetime():
            return _a_la_minute(case)
        case date():
            raise CaseRefuseeError(_dire_que_l_heure_manque(case))
        case str():
            jour, *heure = _ENTRE_LES_DEUX.split(case.strip(), maxsplit=1)
            if not (_JOUR_FRANCAIS.fullmatch(jour) or _JOUR_DU_CONTRAT.fullmatch(jour)):
                raise CaseRefuseeError(_JOUR_ET_HEURE)
            if not heure:
                raise CaseRefuseeError(_dire_que_l_heure_manque(lire_un_jour(jour)))
            return datetime.combine(lire_un_jour(jour), lire_une_heure(heure[0]))
        case _:
            raise CaseRefuseeError(_JOUR_ET_HEURE)


def _dire_que_l_heure_manque(jour: date) -> str:
    """Explique comment écrire l'heure d'une date.

    Args:
        jour: La date écrite sans elle.

    Returns:
        La phrase. Pour minuit, elle demande des lettres : Excel n'y verrait encore qu'une date.
    """
    ecrit = f"{jour:%d/%m}/{jour.year:04}"
    return f"L'heure manque. Écrivez {ecrit} 20:30, ou {ecrit} à 0 h 00 pour minuit."


def _a_la_minute(moment: datetime) -> datetime:
    """Retire d'un moment ce qu'Excel y ajoute en le calculant.

    Args:
        moment: Le moment. 14:30 y est parfois 14:29:59,94.

    Returns:
        Le moment, à la minute.

    Raises:
        CaseRefuseeError: Il porte vraiment des secondes : les retirer changerait ce qui est écrit.
    """
    try:
        juste = (moment + timedelta(milliseconds=500)).replace(microsecond=0)
    except OverflowError:
        # La dernière demi-seconde de l'an 9999 : aucun calendrier ne va plus loin.
        raise CaseRefuseeError(_SANS_SECONDES) from None
    if juste.second:
        raise CaseRefuseeError(_SANS_SECONDES)
    return juste


def lire_un_oui_ou_non(case: object) -> bool:
    """Lit un oui ou un non. Une case vide n'est ni l'un ni l'autre.

    Args:
        case: La case.

    Returns:
        Vrai pour un oui.

    Raises:
        CaseRefuseeError: Autre chose y est écrit.
    """
    if isinstance(case, bool):
        return case
    mots = {"oui": True, "vrai": True, "non": False, "faux": False}
    if isinstance(case, str) and (lu := mots.get(simplifier(case))) is not None:
        return lu
    raise CaseRefuseeError(_OUI_NON)


def lire_un_choix(case: object, choix: Mapping[str, str]) -> str:
    """Lit un choix d'une liste.

    Args:
        case: La case.
        choix: Nom à l'écran de chaque valeur.

    Returns:
        La valeur du contrat.

    Raises:
        CaseRefuseeError: Ce choix n'est pas dans la liste.
    """
    ecrit = lire_un_texte(case)
    # Le nom exact d'abord : deux choix peuvent ne différer que par un accent.
    for lire in (str, simplifier):
        for valeurs in ({nom: valeur for valeur, nom in choix.items()}, {v: v for v in choix}):
            trouves = {valeur for nom, valeur in valeurs.items() if lire(nom) == lire(ecrit)}
            if len(trouves) == 1:
                return trouves.pop()
    raise CaseRefuseeError(f"Ce choix n'existe pas. {dire_les_choix(list(choix.values()))}")


def lire_plusieurs(case: object, choix: Mapping[str, str]) -> list[str]:
    """Lit plusieurs choix d'une liste, écrits dans une seule case : « Lait, Arachide ».

    Args:
        case: La case. Une virgule, un point-virgule ou un retour à la ligne sépare deux choix.
        choix: Nom à l'écran de chaque valeur.

    Returns:
        Les valeurs du contrat, dans l'ordre de la case.

    Raises:
        CaseRefuseeError: L'un d'eux n'est pas dans la liste, et la raison le nomme. Ou Excel a pris
            deux choix pour un nombre.
    """
    if isinstance(case, float) and not case.is_integer():
        # « 1,10 » est devenu 1,1 dès la saisie : deviner cocherait un autre choix.
        raise CaseRefuseeError(
            "Excel a lu un nombre. Séparez deux choix par un point-virgule, comme « 1 ; 10 »."
        )
    lus: list[str] = []
    for ecrit in ENTRE_DEUX_CHOIX.split(lire_un_texte(case)):
        if est_vide(ecrit):
            continue
        try:
            lus.append(lire_un_choix(ecrit.strip(), choix))
        except CaseRefuseeError:
            raise CaseRefuseeError(
                f"« {ecrit.strip()} » n'est pas dans la liste."
                f" {dire_les_choix(list(choix.values()))} Une virgule sépare deux choix."
            ) from None
    return lus


def dire_les_choix(noms: Sequence[str]) -> str:
    """Donne les premiers choix d'une liste, dans une phrase.

    Args:
        noms: Tous les choix.

    Returns:
        La phrase.
    """
    suite = ", ou un autre de la liste" if len(noms) > _CHOIX_MONTRES else ""
    return f"Écrivez l'un de ceux-ci : {', '.join(noms[:_CHOIX_MONTRES])}{suite}."


LECTURES: Mapping[object, Callable[[object], object]] = {
    bool: lire_un_oui_ou_non,
    int: lire_un_entier,
    Decimal: lire_une_somme,
    date: lire_un_jour,
    time: lire_une_heure,
    NaiveDatetime: lire_un_jour_et_son_heure,
    str: lire_un_texte,
}
"""Comment lire une case, d'après le type du champ dans le contrat. L'ordre compte : le premier que
le champ admet est pris."""


def choisir_la_lecture(
    admis: set[object], choix: Mapping[str, str], decimales: int | None = None
) -> Callable[[object], object] | None:
    """Choisit comment lire les cases d'une colonne.

    Args:
        admis: Types que le champ admet.
        choix: Nom à l'écran de chaque valeur, pour une liste de choix.
        decimales: Pour un nombre à virgule, ses chiffres après la virgule. None pour une somme.

    Returns:
        La fonction, qui lève CaseRefuseeError. None si aucune case ne peut remplir ce champ.
    """
    for genre in admis:
        if liste := liste_de_choix(genre):
            if get_origin(genre) is list:
                return lambda case: [liste(code) for code in lire_plusieurs(case, choix)]
            return lambda case: liste(lire_un_choix(case, choix))
    if Decimal in admis and decimales is not None:
        return lire_un_nombre
    return next((lire for genre, lire in LECTURES.items() if genre in admis), None)


def _nombre(valeur: float) -> Decimal:
    """Lit un nombre tel que le tableur le montre.

    Args:
        valeur: Le nombre, dans l'écriture de la machine.

    Returns:
        Le même, sur quinze chiffres comme Excel : 0,1 + 0,2 y vaut 0,3, et non
        0,30000000000000004.
    """
    return Decimal(valeur) if isinstance(valeur, int) else Decimal(format(valeur, ".15g"))


def _ecrire(nombre: Decimal) -> str:
    """Écrit un nombre comme un texte.

    Args:
        nombre: Le nombre.

    Returns:
        « 12 » pour 12,0, et « 12,5 » pour 12,5.
    """
    entier = nombre == nombre.to_integral_value()
    return format(nombre.to_integral_value() if entier else nombre, "f").replace(".", ",")


def _serrer(texte: str) -> str:
    """Retire les espaces d'un nombre écrit comme un texte.

    Args:
        texte: Ce qui est écrit, comme « 1 250 ».

    Returns:
        Le nombre sans ses espaces, même insécables.
    """
    return "".join(texte.split())
