"""Réglages de l'application, lus dans son environnement.

Rien n'est écrit en dur : le wrapper en production, et « kora dev » en
développement, choisissent le port et le donnent par des variables KORA_*.

Pour ajouter un réglage : un champ dans Reglages, puis sa lecture dans
Reglages.lire.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from app.projet import CLIENT_PAR_DEFAUT, RESOLUTION, Resolution

RACINE = Path(__file__).resolve().parents[2]
"""Dossier du projet, qui contient backend/ et frontend/."""


_LONGUEUR_SECRET = 43
"""Caractères d'un secret de 32 octets en base64, le plus court accepté."""

_VARIETE_SECRET = 12
"""Caractères différents qu'un secret tiré au hasard contient toujours. Une phrase
recopiée, comme « changez-moi », en a moins."""


class ReglageInvalideError(Exception):
    """Un réglage manque ou ne convient pas.

    Le message dit quoi faire ; il peut être montré tel quel.
    """


@dataclass(frozen=True, slots=True)
class Reglages:
    """Réglages de l'application, figés après leur lecture.

    Attributes:
        hote: Adresse d'écoute. La machine elle-même, sauf demande contraire.
        port: Port d'écoute, toujours donné par ce qui lance l'application.
        secret: Secret dont l'application tire ses clés (app/secret.py). Il ne
            s'affiche pas avec les autres réglages.
        developpement: Vrai sous « kora dev » : l'API seule est servie, et les
            erreurs sont montrées en bloc court.
        trace: En développement, ajoute la trace complète sous chaque erreur.
        front: Dossier du front compilé.
        base: Adresse de la base, avec le compte de l'application. Elle contient un
            mot de passe : elle ne s'affiche pas avec les autres réglages.
        donnees: Dossier où l'application garde ses propres fichiers, comme la copie de
            secours (app/secours), ou None si rien ne le donne.
        domaine: Domaine de l'installation. « acme » se lit dans « acme.exemple.ci »
            si le domaine est « exemple.ci ».
        resolution: Où se lit le client d'une demande. Choisi à la création du projet.
        client_par_defaut: Client servi quand l'application n'en a qu'un.

    Example:
        Dans un test, les réglages se donnent directement::

            reglages = Reglages(hote="127.0.0.1", port=1, secret=SECRET, front=tmp_path)
    """

    hote: str
    port: int
    secret: str = field(repr=False)
    developpement: bool = False
    trace: bool = False
    front: Path = RACINE / "frontend" / "out"
    base: str | None = field(default=None, repr=False)
    donnees: Path | None = None
    domaine: str | None = None
    resolution: Resolution = RESOLUTION
    client_par_defaut: str = CLIENT_PAR_DEFAUT

    @classmethod
    def lire(cls, environnement: Mapping[str, str]) -> Reglages:
        """Lit les réglages dans des variables d'environnement.

        Args:
            environnement: Variables à lire, d'ordinaire os.environ. Sont lues
                KORA_PORT et KORA_SECRET (obligatoires), KORA_HOTE (127.0.0.1 par
                défaut), KORA_BASE, KORA_DONNEES, KORA_DOMAINE, KORA_DEV et KORA_TRACE
                (« 1 » pour activer).

        Returns:
            Les réglages, contrôlés.

        Raises:
            ReglageInvalideError: KORA_PORT manque ou n'est pas un port, ou
                KORA_SECRET manque ou se devine.
        """
        # Pas de port par défaut : il pourrait déjà servir à un autre logiciel.
        port = environnement.get("KORA_PORT")
        if port is None:
            raise ReglageInvalideError(
                "KORA_PORT n'est pas réglé. En développement, lancez « kora dev » : "
                "il choisit un port libre et le donne à l'application."
            )
        # isdigit() seul accepterait des chiffres d'autres écritures, comme « ٣ ».
        if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
            raise ReglageInvalideError(f"KORA_PORT vaut « {port} », qui n'est pas un port.")
        secret = environnement.get("KORA_SECRET", "")
        # Le message ne cite pas la valeur : il finit dans un journal.
        if len(secret) < _LONGUEUR_SECRET or len(set(secret)) < _VARIETE_SECRET:
            raise ReglageInvalideError(
                f"KORA_SECRET {'se devine' if secret else "n'est pas réglé"}. « kora dev » et "
                "l'application installée le donnent d'eux-mêmes. Pour un lancement à la main, "
                "tirez-en un avec « openssl rand -base64 32 »."
            )
        return cls(
            hote=environnement.get("KORA_HOTE", "127.0.0.1"),
            port=int(port),
            secret=secret,
            developpement=environnement.get("KORA_DEV") == "1",
            trace=environnement.get("KORA_TRACE") == "1",
            # Vide vaut absent : une variable vidée n'est pas une adresse.
            base=environnement.get("KORA_BASE") or None,
            donnees=Path(donnees) if (donnees := environnement.get("KORA_DONNEES")) else None,
            domaine=environnement.get("KORA_DOMAINE") or None,
        )
