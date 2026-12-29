"""Base des types que « kora gen » tire des contrats."""

import contextlib
import re
from collections.abc import Generator
from contextvars import ContextVar
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from functools import cache
from types import UnionType
from typing import Annotated, Any, Union, cast, get_args, get_origin

from pydantic import (
    BaseModel,
    NaiveDatetime,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
)
from pydantic_core import PydanticCustomError

# Seuls les chiffres 0 à 9 : « \d » accepterait ceux des autres écritures.
SOMME = re.compile(r"-?[0-9]+(\.[0-9]+)?")
JOUR = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# À la minute, et sans fuseau : c'est l'heure du lieu. Un programme écrit souvent « :00 » à la fin.
HEURE = re.compile(r"[0-9]{2}:[0-9]{2}(:00)?")
JOUR_ET_HEURE = re.compile(rf"{JOUR.pattern}T{HEURE.pattern}")

_ECRITURES = {time: "HH:MM", NaiveDatetime: "AAAA-MM-JJTHH:MM"}
"""Pour chaque genre d'heure, son écriture dans le JSON. L'API la rend sans les secondes."""

DROIT_DU_CHAMP = "x-droit"
"""Ce qui réserve un champ, dans un contrat : le droit qu'il faut pour le voir."""

# None : hors d'une demande, l'application travaille pour elle-même et voit tout.
_OUVERTS: ContextVar[frozenset[str] | None] = ContextVar("kora_champs_ouverts", default=None)


def ouvrir_les_champs(droits: frozenset[str]) -> None:
    """Dit quels champs réservés la réponse à la demande en cours peut montrer.

    Une route n'a rien à appeler : chaque demande commence sans aucun droit (app/securite.py), puis
    « droit » et « connecte » donnent ceux de la personne.

    Une tâche de fond lancée pendant la demande en hérite : un fichier qu'elle écrit pour la
    personne ne montre pas plus que la page.

    Args:
        droits: Droits de la personne. Vide : aucun champ réservé ne sera montré.
    """
    _OUVERTS.set(droits)


@contextlib.contextmanager
def tous_les_champs() -> Generator[None]:
    """Écrit les champs réservés dans le JSON, le temps d'un bloc.

    Pour ce que l'application garde pour elle-même. « sans_limite » (app/base/portees.py) s'en
    sert : il n'y a rien à appeler en plus.

    Yields:
        Rien.
    """
    avant = _OUVERTS.set(None)
    try:
        yield
    finally:
        _OUVERTS.reset(avant)


class Forme(BaseModel):
    """Refuse une valeur que le contrat n'admet pas, au lieu de la convertir.

    Pydantic est large : il lit « yes » comme un oui, 0 comme le 1er janvier 1970, et une
    somme écrite comme un nombre JSON, déjà arrondie par sa lecture. Ce que l'API
    enregistrerait ne serait alors pas ce qui a été envoyé.

    Le code Python donne ses propres valeurs (`Decimal`, `date`, `time`), qui passent telles
    quelles.

    Un champ que le contrat réserve à un droit (« x-droit ») est vide dans la réponse à qui ne l'a
    pas. C'est fait ici, en écrivant le JSON : aucune route ne peut l'oublier.
    """

    # Sans type de retour : Pydantic en ferait la forme annoncée de toutes les réponses.
    @model_serializer(mode="wrap", when_used="json")
    def _cacher_les_champs_reserves(self, ecrire: SerializerFunctionWrapHandler):  # noqa: ANN202
        """Écrit l'objet, sans les valeurs que la personne ne peut pas voir ni les secondes.

        Args:
            ecrire: L'écriture ordinaire.

        Returns:
            L'objet, prêt pour le JSON.
        """
        rendu: dict[str, Any] = ecrire(self)
        for nom, longueur in _heures(type(self)):
            if isinstance(heure := rendu.get(nom), str):
                rendu[nom] = heure[:longueur]
        ouverts = _OUVERTS.get()
        if ouverts is not None:
            for nom, droit in champs_reserves(type(self)):
                if nom in rendu and droit not in ouverts:
                    rendu[nom] = None
        return rendu

    @field_validator("*", mode="before")
    @classmethod
    def _exiger_l_ecriture_du_contrat(cls, valeur: object, champ: ValidationInfo) -> object:
        """Contrôle l'écriture d'une somme, d'une date, d'une heure, d'un entier ou d'un oui-non.

        Args:
            valeur: Ce qui a été reçu.
            champ: Désigne le champ.

        Returns:
            La même valeur, que Pydantic contrôle ensuite.

        Raises:
            PydanticCustomError: Elle n'a pas la bonne écriture.
        """
        if valeur is None or champ.field_name is None:
            return valeur
        admis = genres(cls.model_fields[champ.field_name].annotation)
        refus = None
        if Decimal in admis and not isinstance(valeur, Decimal):
            refus = None if _suit(SOMME, valeur) else "decimal_parsing"
        elif time in admis and not isinstance(valeur, time):
            refus = None if _suit(HEURE, valeur) else "time_parsing"
        elif NaiveDatetime in admis and not isinstance(valeur, datetime):
            refus = None if _suit(JOUR_ET_HEURE, valeur) else "datetime_parsing"
        elif date in admis and not isinstance(valeur, date):
            refus = None if _suit(JOUR, valeur) else "date_parsing"
        elif int in admis and isinstance(valeur, bool | str):
            refus = "int_type"
        elif bool in admis and not isinstance(valeur, bool):
            refus = "bool_type"
        if refus:
            # Le genre choisit la phrase, dans app/erreurs.py.
            raise PydanticCustomError(refus, "Écriture refusée par le contrat.")
        return valeur


@cache
def _heures(forme: type[Forme]) -> tuple[tuple[str, int], ...]:
    """Donne les champs d'une forme qui portent une heure du lieu.

    Args:
        forme: La forme, tirée d'un contrat.

    Returns:
        Le nom de chacun dans le code et dans le JSON, s'ils diffèrent, avec la longueur de ce
        qu'il écrit.
    """
    return tuple(
        (ecrit, len(ecriture))
        for nom, champ in forme.model_fields.items()
        for genre, ecriture in _ECRITURES.items()
        if genre in genres(champ.annotation)
        for ecrit in {nom, champ.alias or nom}
    )


@cache
def champs_reserves(forme: type[Forme]) -> tuple[tuple[str, str], ...]:
    """Donne les champs réservés d'une forme.

    Args:
        forme: La forme, tirée d'un contrat.

    Returns:
        Le nom de chacun dans le code et dans le JSON, s'ils diffèrent, avec le droit demandé.
    """
    reserves: list[tuple[str, str]] = []
    for nom, champ in forme.model_fields.items():
        extra = champ.json_schema_extra
        lus = cast("dict[str, object]", extra) if isinstance(extra, dict) else {}
        droit = lus.get(DROIT_DU_CHAMP)
        if isinstance(droit, str):
            reserves += [(ecrit, droit) for ecrit in {nom, champ.alias or nom}]
    return tuple(reserves)


def champs_caches(forme: type[Forme]) -> frozenset[str]:
    """Donne les champs réservés que la personne de la demande en cours ne peut pas voir.

    Pour ce qui sort autrement qu'en JSON, comme un fichier Excel : rien n'y cache un champ à la
    place de celui qui l'écrit.

    Args:
        forme: La forme, tirée d'un contrat.

    Returns:
        Leurs noms. Vide hors d'une demande : l'application y travaille pour elle-même.
    """
    ouverts = _OUVERTS.get()
    if ouverts is None:
        return frozenset()
    return frozenset(nom for nom, droit in champs_reserves(forme) if droit not in ouverts)


def formes(annotation: object, vues: set[type[Forme]]) -> None:
    """Réunit les formes qu'une réponse peut contenir, à toute profondeur.

    Args:
        annotation: Type de la réponse, comme « list[Facture] | None ».
        vues: Formes déjà trouvées ; celles-ci s'y ajoutent.
    """
    if isinstance(annotation, type) and issubclass(annotation, Forme):
        if annotation not in vues:
            vues.add(annotation)
            for champ in annotation.model_fields.values():
                formes(champ.annotation, vues)
        return
    for partie in get_args(annotation):
        formes(partie, vues)


def _suit(motif: re.Pattern[str], valeur: object) -> bool:
    """Dit si une valeur est un texte qui suit un motif, du début à la fin.

    Args:
        motif: Le motif.
        valeur: La valeur reçue.

    Returns:
        Vrai si elle le suit.
    """
    return isinstance(valeur, str) and motif.fullmatch(valeur) is not None


def liste_de_choix(genre: object) -> type[Enum] | None:
    """Trouve la liste où se choisit une valeur, ou plusieurs à la fois.

    Args:
        genre: L'un des types que rend « genres », comme « Statut » ou « list[Allergie] ».

    Returns:
        La liste, comme « Allergie ». None si la valeur ne se choisit pas.
    """
    if get_origin(genre) is list:
        genre = get_args(genre)[0]
    return genre if isinstance(genre, type) and issubclass(genre, Enum) else None


def genres(annotation: object) -> set[object]:
    """Donne les types qu'un champ admet, sans leurs limites.

    Args:
        annotation: Type du champ, comme « Annotated[int, Field(ge=0)] | None ».

    Returns:
        Les types, comme « int » et « None ».
    """
    if get_origin(annotation) is Annotated:
        return genres(get_args(annotation)[0])
    if get_origin(annotation) in (Union, UnionType):
        return {genre for choix in get_args(annotation) for genre in genres(choix)}
    return {annotation}
