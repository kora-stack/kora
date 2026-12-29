# Types issus de contrats/installable.yaml : modifiez le contrat, pas ce fichier, puis
# lancez « kora gen ».

from enum import StrEnum
from typing import Literal

from app.forme import Forme
from pydantic import AwareDatetime, ConfigDict


class MonIdentite(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    nom: str
    """
    Nom sous l'icône.
    """
    image: str
    """
    Adresse de l'icône. Elle change avec l'image.
    """
    change_le: AwareDatetime | None
    """
    Quand ce client a mis la sienne. Vide, c'est celle du projet.
    """


class FormeDIcone(StrEnum):
    """
    « petite » : 192 points de côté. « grande » : 512. « pleine » : sans coin vide, pour Android qui la découpe en rond. « apple » : pour un iPhone, sur fond blanc.
    """

    petite = 'petite'
    grande = 'grande'
    pleine = 'pleine'
    apple = 'apple'


class Purpose(StrEnum):
    any = 'any'
    maskable = 'maskable'


class Icone(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    src: str
    sizes: str
    type: Literal['image/png']
    purpose: Purpose


class Display(StrEnum):
    """
    « standalone » : sa propre fenêtre. « browser » : la fonction est éteinte.
    """

    standalone = 'standalone'
    browser = 'browser'


class Manifeste(Forme):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: str
    name: str
    short_name: str
    lang: str
    start_url: str
    scope: str
    display: Display
    """
    « standalone » : sa propre fenêtre. « browser » : la fonction est éteinte.
    """
    background_color: str
    theme_color: str
    icons: list[Icone]
