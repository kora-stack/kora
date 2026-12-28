"""Registre des fiches effacées, gardé à côté de la base.

Une base restaurée revient avant les derniers effacements : la personne y serait de nouveau. Ce
fichier, lui, ne revient pas en arrière. L'application le compare à la base avant d'ouvrir, et
refait ce qui manque.

Il ne contient ni nom, ni champ : seulement une table et un identifiant.
"""

import json
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

FICHIER = "effacements.jsonl"
"""Son nom, dans le dossier de données. Le wrapper le cherche sous ce nom, pour
le sauvegarder avec la base."""

journal = logging.getLogger("app")


@dataclass(frozen=True, slots=True)
class Effacement:
    """Une fiche effacée.

    Attributes:
        id: Identifiant de cet effacement. La même fiche peut en avoir deux, si quelqu'un l'a
            remplie de nouveau entre-temps.
        client: Client à qui est la fiche.
        table: Table où elle est.
        element: Son identifiant.
        le: Date de l'effacement.
    """

    id: UUID
    client: UUID
    table: str
    element: UUID
    le: datetime


class Registre:
    """Le fichier, une ligne par effacement. On y ajoute, on n'en retire jamais."""

    def __init__(self, chemin: Path) -> None:
        """Prépare le registre, sans rien écrire.

        Args:
            chemin: Son emplacement. Le fichier est créé au premier effacement.
        """
        self.chemin = chemin
        self._dits: set[str] = set()

    def prevenir(self, message: str, *valeurs: object) -> None:
        """Écrit un avertissement au journal technique, une seule fois par lancement.

        Tant que la base reste fermée, l'application réessaie toutes les cinq secondes : le même
        avertissement remplirait le journal.

        Args:
            message: Le message, avec ses « %s ».
            *valeurs: Ce qui les remplace.
        """
        dit = message % valeurs
        if dit not in self._dits:
            self._dits.add(dit)
            journal.warning("%s", dit)

    def lire(self) -> dict[UUID, Effacement]:
        """Lit tous les effacements.

        Returns:
            Les effacements, par identifiant. Une ligne illisible est passée, et le journal
            technique le dit : elle vient d'un serveur coupé pendant l'écriture, et la base l'a
            encore.
        """
        try:
            texte = self.chemin.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return {}
        lus: dict[UUID, Effacement] = {}
        for numero, ligne in enumerate(texte.split("\n"), 1):
            if not ligne.strip():
                continue
            try:
                lu = _comprendre(ligne)
            except KeyError, TypeError, ValueError:
                self.prevenir(
                    "✗ Données personnelles : %s a une ligne illisible, la %d", self.chemin, numero
                )
                continue
            lus[lu.id] = lu
        return lus

    def ajouter(self, effacements: Iterable[Effacement]) -> None:
        """Ajoute des effacements, et attend que le disque les ait notés.

        Args:
            effacements: Les effacements, déjà validés dans la base.
        """
        lignes = "".join(f"{_ecrire(effacement)}\n" for effacement in effacements)
        if not lignes:
            return
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        # Un seul geste, à la fin du fichier : deux demandes au même instant ne se mélangent pas.
        fichier = os.open(self.chemin, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fichier, "rb+", buffering=0) as ouvert:
            # Une ligne coupée ne doit pas rendre illisible celle qui la suit.
            if ouvert.seek(0, os.SEEK_END) and (ouvert.seek(-1, os.SEEK_END), ouvert.read(1))[
                1
            ] != (b"\n"):
                lignes = "\n" + lignes
            ouvert.write(lignes.encode())
            os.fsync(ouvert.fileno())


def _comprendre(ligne: str) -> Effacement:
    """Lit une ligne.

    Args:
        ligne: La ligne.

    Returns:
        L'effacement.

    Raises:
        ValueError: Ce n'en est pas un.
    """
    lue = json.loads(ligne)
    if not isinstance(lue["table"], str):
        raise ValueError("la table n'est pas un nom")
    return Effacement(
        id=UUID(lue["id"]),
        client=UUID(lue["client"]),
        table=lue["table"],
        element=UUID(lue["element"]),
        le=datetime.fromisoformat(lue["le"]),
    )


def _ecrire(effacement: Effacement) -> str:
    """Écrit une ligne.

    Args:
        effacement: L'effacement.

    Returns:
        La ligne, sans son retour.
    """
    return json.dumps(
        {
            "id": str(effacement.id),
            "client": str(effacement.client),
            "table": effacement.table,
            "element": str(effacement.element),
            "le": effacement.le.isoformat(),
        }
    )
