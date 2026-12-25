"""Rangement des copies de secours : un fichier chiffré par client.

La clé vient de KORA_SECRET, sur la même machine : le chiffrement protège une copie
emportée ou modifiée, pas un serveur déjà pris.
"""

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from app.secours.copie import Copie, CopieRefuseeError
from app.secret import SecretIllisibleError, chiffrer, cle, dechiffrer

USAGE = "copie de secours"
"""Usage de la clé. Le changer rend illisibles les copies déjà écrites."""
_SUFFIXE = ".copie"
_ESSAIS = 20 if os.name == "nt" else 1
"""Essais sur un fichier occupé. Sous Windows, un antivirus tient un instant celui qui vient
d'être écrit, et le remplacer est alors refusé."""
_ENTRE_ESSAIS = 0.02
"""Secondes entre deux essais."""


@dataclass(frozen=True, slots=True)
class _Contenu:
    """Ce qui est chiffré.

    Attributes:
        copie: La copie.
        format: Numéro de cette forme, à augmenter quand « Copie » change : une
            application plus ancienne ou plus récente refuse alors le fichier.
    """

    copie: Copie
    format: Literal[1]


_CONTENU = TypeAdapter(_Contenu)


class Fichiers:
    """Dossier des copies de secours.

    Attributes:
        dossier: Son emplacement. Il est créé à la première écriture.

    Example:
        Écrire puis relire la copie d'un client::

            fichiers = Fichiers(dossier, reglages.secret)
            fichiers.ecrire(copie)
            fichiers.lire(copie.client)
    """

    def __init__(self, dossier: Path, secret: str) -> None:
        """Prépare le dossier, sans encore le créer.

        Args:
            dossier: Emplacement du dossier.
            secret: Secret de l'application (Reglages.secret).
        """
        self.dossier = dossier
        self._cle = cle(secret, USAGE)
        self._verrou = threading.Lock()

    def ecrire(self, copie: Copie) -> None:
        """Remplace la copie d'un client, d'un seul geste.

        Une coupure de courant laisse l'ancienne ou la nouvelle, jamais un mélange. Le
        fichier porte la date de la copie, que « kora-wrapper status » lit sans la clé.

        Args:
            copie: La copie à garder.

        Raises:
            OSError: Le disque est plein ou refuse l'écriture. L'ancienne reste.
        """
        clair = _CONTENU.dump_json(_Contenu(copie, 1))
        chiffre = chiffrer(self._cle, clair, lie_a=copie.client.bytes)
        definitif = self._fichier(copie.client)
        provisoire = definitif.with_suffix(".provisoire")
        with self._verrou:
            self.dossier.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Le nom provisoire est toujours le même : un essai manqué ne laisse pas de
            # fichiers s'entasser.
            with open(provisoire, "wb", opener=_en_prive) as sortie:
                sortie.write(chiffre)
                sortie.flush()
                os.fsync(sortie.fileno())
            # Réécrite pendant une panne, la copie n'en est pas plus récente.
            date = copie.ecrite_le.timestamp()
            os.utime(provisoire, (date, date))
            _insister(lambda: os.replace(provisoire, definitif))

    def lire(self, client: UUID, *, sans_age: bool = False) -> Copie:
        """Lit la copie d'un client, si elle peut servir.

        Args:
            client: Identifiant du client.
            sans_age: Vrai pour lire aussi une copie trop vieille ou datée du futur. Elle
                n'ouvre plus rien, mais dit encore quelles sessions sont à fermer.

        Returns:
            La copie.

        Raises:
            CopieRefuseeError: Elle est absente, abîmée, celle d'un autre client,
                écrite par une autre version de l'application, ou trop vieille.
        """
        try:
            with self._verrou:
                chiffre = _insister(self._fichier(client).read_bytes)
        except FileNotFoundError as erreur:
            raise CopieRefuseeError("il n'y a aucune copie") from erreur
        except OSError as erreur:
            raise CopieRefuseeError(f"la copie ne se lit pas ({erreur.strerror})") from erreur
        try:
            copie = _CONTENU.validate_json(dechiffrer(self._cle, chiffre, lie_a=client.bytes)).copie
        except SecretIllisibleError as erreur:
            raise CopieRefuseeError(
                "la copie est abîmée, vient d'un autre client, ou KORA_SECRET a changé"
            ) from erreur
        # Sans la cause : elle citerait le contenu.
        except ValidationError:
            raise CopieRefuseeError("la copie vient d'une autre version de l'application") from None
        if not sans_age:
            copie.exiger_l_age()
        return copie

    def effacer(self, client: UUID) -> None:
        """Efface la copie d'un client, s'il en a une.

        Args:
            client: Identifiant du client.

        Raises:
            OSError: Le disque refuse.
        """
        with self._verrou:
            _insister(lambda: self._fichier(client).unlink(missing_ok=True))

    def clients(self) -> list[UUID]:
        """Liste les clients qui ont une copie, bonne ou non.

        Returns:
            Leurs identifiants. Un fichier étranger au dossier est ignoré.
        """
        trouves: list[UUID] = []
        for fichier in self.dossier.glob(f"*{_SUFFIXE}"):
            try:
                trouves.append(UUID(fichier.stem))
            except ValueError:
                continue
        return trouves

    def _fichier(self, client: UUID) -> Path:
        """Donne l'emplacement d'une copie.

        Args:
            client: Identifiant du client.

        Returns:
            Le fichier, qui peut ne pas exister.
        """
        return self.dossier / f"{client}{_SUFFIXE}"


def _insister[T](geste: Callable[[], T]) -> T:
    """Refait un geste sur un fichier tant que Windows le dit occupé.

    Args:
        geste: Le geste, sans argument.

    Returns:
        Ce que le geste rend.

    Raises:
        PermissionError: Toujours occupé après une demi-seconde environ, ou vraiment
            interdit.
    """
    for _ in range(_ESSAIS - 1):
        try:
            return geste()
        except PermissionError:
            time.sleep(_ENTRE_ESSAIS)
    return geste()


def _en_prive(chemin: str, drapeaux: int) -> int:
    """Ouvre un fichier que seul le compte de l'application peut lire.

    Args:
        chemin: Fichier à ouvrir.
        drapeaux: Façon de l'ouvrir, donnée par « open ».

    Returns:
        Le numéro du fichier ouvert.
    """
    return os.open(chemin, drapeaux, 0o600)
