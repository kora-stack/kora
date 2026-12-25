"""Base des types que « kora gen » tire des contrats."""

import re
from datetime import date
from decimal import Decimal
from types import UnionType
from typing import Annotated, Union, get_args, get_origin

from pydantic import BaseModel, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

# Seuls les chiffres 0 à 9 : « \d » accepterait ceux des autres écritures.
SOMME = re.compile(r"-?[0-9]+(\.[0-9]+)?")
JOUR = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Forme(BaseModel):
    """Refuse une valeur que le contrat n'admet pas, au lieu de la convertir.

    Pydantic est large : il lit « yes » comme un oui, 0 comme le 1er janvier 1970, et une
    somme écrite comme un nombre JSON, déjà arrondie par sa lecture. Ce que l'API
    enregistrerait ne serait alors pas ce qui a été envoyé.

    Le code Python donne ses propres valeurs (`Decimal`, `date`), qui passent telles quelles.
    """

    @field_validator("*", mode="before")
    @classmethod
    def _exiger_l_ecriture_du_contrat(cls, valeur: object, champ: ValidationInfo) -> object:
        """Contrôle l'écriture d'une somme, d'une date, d'un entier ou d'un oui-non.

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
        genres = _genres(cls.model_fields[champ.field_name].annotation)
        refus = None
        if Decimal in genres and not isinstance(valeur, Decimal):
            refus = None if _suit(SOMME, valeur) else "decimal_parsing"
        elif date in genres and not isinstance(valeur, date):
            refus = None if _suit(JOUR, valeur) else "date_parsing"
        elif int in genres and isinstance(valeur, bool | str):
            refus = "int_type"
        elif bool in genres and not isinstance(valeur, bool):
            refus = "bool_type"
        if refus:
            # Le genre choisit la phrase, dans app/erreurs.py.
            raise PydanticCustomError(refus, "Écriture refusée par le contrat.")
        return valeur


def _suit(motif: re.Pattern[str], valeur: object) -> bool:
    """Dit si une valeur est un texte qui suit un motif, du début à la fin.

    Args:
        motif: Le motif.
        valeur: La valeur reçue.

    Returns:
        Vrai si elle le suit.
    """
    return isinstance(valeur, str) and motif.fullmatch(valeur) is not None


def _genres(annotation: object) -> set[object]:
    """Donne les types qu'un champ admet, sans leurs limites.

    Args:
        annotation: Type du champ, comme « Annotated[int, Field(ge=0)] | None ».

    Returns:
        Les types, comme « int » et « None ».
    """
    if get_origin(annotation) is Annotated:
        return _genres(get_args(annotation)[0])
    if get_origin(annotation) in (Union, UnionType):
        return {genre for choix in get_args(annotation) for genre in _genres(choix)}
    return {annotation}
