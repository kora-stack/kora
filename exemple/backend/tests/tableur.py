"""De quoi relire un fichier Excel dans un test, avec un autre logiciel que celui qui l'écrit."""

import io
from typing import Any

from python_calamine import CalamineWorkbook


def relire(contenu: bytes) -> dict[str, list[list[Any]]]:
    """Relit un fichier Excel.

    Args:
        contenu: Le fichier.

    Returns:
        Les cases de chaque feuille, ligne par ligne.
    """
    classeur = CalamineWorkbook.from_filelike(io.BytesIO(contenu))
    return {nom: classeur.get_sheet_by_name(nom).to_python() for nom in classeur.sheet_names}
