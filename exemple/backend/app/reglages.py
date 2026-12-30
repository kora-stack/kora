"""Réglages de l'application, lus dans son environnement.

Rien n'est écrit en dur : le wrapper en production, et « kora dev » en
développement, choisissent le port et le donnent par des variables KORA_*.

Pour ajouter un réglage : un champ dans Reglages, puis sa lecture dans
Reglages.lire.
"""

import base64
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app import services
from app.courriel.boite import Boite, BoiteInvalideError
from app.projet import CLIENT_PAR_DEFAUT, RESOLUTION, Resolution

RACINE = Path(__file__).resolve().parents[2]
"""Dossier du projet, qui contient backend/ et frontend/."""


FUSEAU = ZoneInfo("Africa/Abidjan")
"""Fuseau du lieu, si rien d'autre n'est réglé. C'est aussi l'heure universelle."""

PLACE_PAR_CLIENT = None if RESOLUTION == "aucune" else 10 * 1024**3
"""Octets de fichiers d'un client, au plus, si rien d'autre n'est réglé : 10 Go. Une application qui
n'a qu'un client n'a pas de limite : il n'y a personne à protéger de lui."""

type Antivirus = Literal["exige", "systeme", "aucun"]
"""« exige » : ClamAV ou l'antivirus de Windows lit chaque fichier. « systeme » : celui qui
surveille déjà le disque du serveur le fait seul. Dans les deux cas, un fichier pas contrôlé est
refusé. « aucun » : rien n'est contrôlé."""

_ICI = ("127.0.0.1", "::1", "localhost")
"""Cette machine : rien n'y passe par le réseau."""

_UN_HOTE = re.compile(r"[0-9a-f:.]*:[0-9a-f:.]*|[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})*", re.ASCII)
"""Une adresse IPv6, ou un nom de machine."""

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
class AccesAuStockage:
    """Un stockage S3, et la clé de l'application.

    Attributes:
        adresse: Où il est, avec le seau : « https://fichiers.exemple.ci:8333/kora ».
        cle: Identifiant de la clé. Elle ne doit ouvrir que ce seau.
        secret: Son secret. Il ne s'affiche pas avec le reste.
        region: Région déclarée par le stockage. Garage refuse une autre que la sienne.
    """

    adresse: str
    cle: str
    secret: str = field(repr=False)
    region: str = "us-east-1"

    @classmethod
    def lire(cls, environnement: Mapping[str, str]) -> AccesAuStockage | None:
        """Lit KORA_STOCKAGE, KORA_STOCKAGE_CLE, KORA_STOCKAGE_SECRET et KORA_STOCKAGE_REGION.

        Args:
            environnement: Variables à lire.

        Returns:
            L'accès, ou None si KORA_STOCKAGE n'est pas réglé.

        Raises:
            ReglageInvalideError: L'adresse ne convient pas, la clé ou son secret manque, ou l'un
                d'eux contient un caractère qu'aucun stockage n'accepte.
        """
        adresse = environnement.get("KORA_STOCKAGE")
        if not adresse:
            return None
        if not _est_un_seau(adresse):
            # Le message ne cite pas la valeur : quelqu'un a pu y mettre un mot de passe.
            raise ReglageInvalideError(
                "KORA_STOCKAGE attend l'adresse d'un stockage S3 suivie du nom du seau, comme "
                "« https://fichiers.exemple.ci:8333/kora ». Seul un stockage installé sur cette "
                "machine peut se passer de « https » : « http://127.0.0.1:8333/kora »."
            )
        lus = list[str]()
        for nom, defaut in (("CLE", ""), ("SECRET", ""), ("REGION", "us-east-1")):
            # Lue dans un fichier, une valeur garde souvent sa fin de ligne.
            valeur = environnement.get(f"KORA_STOCKAGE_{nom}", "").strip() or defaut
            if not valeur:
                raise ReglageInvalideError(
                    f"KORA_STOCKAGE_{nom} n'est pas réglé : le stockage des fichiers demande une "
                    "clé et son secret."
                )
            if re.fullmatch(r"[!-~]+", valeur) is None:
                raise ReglageInvalideError(
                    f"KORA_STOCKAGE_{nom} contient une espace, un accent ou un autre caractère "
                    "inattendu. Recopiez la valeur donnée par le stockage."
                )
            lus.append(valeur)
        return cls(adresse.rstrip("/"), *lus)


def _est_un_seau(adresse: str) -> bool:
    """Dit si une adresse désigne un seau, sans que son contenu passe en clair sur le réseau.

    Args:
        adresse: L'adresse.

    Returns:
        Vrai si elle convient.
    """
    try:
        lue = urlsplit(adresse)
        # Lire le port le contrôle.
        chiffre = lue.scheme == "https" and lue.port != 0
    except ValueError:
        return False
    return (
        _UN_HOTE.fullmatch(lue.hostname or "") is not None
        and "@" not in lue.netloc
        and not lue.query
        and not lue.fragment
        and (chiffre or (lue.scheme == "http" and lue.hostname in _ICI))
        and re.fullmatch(r"/[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/?", lue.path) is not None
    )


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
        place_par_client: Octets de fichiers qu'un client peut garder, ou None sans limite. Un
            client ne prend ainsi pas la place des autres.
        antivirus: Ce qu'il faut de l'antivirus du serveur pour accepter un fichier.
        clamav: Porte de ClamAV, un fichier ou « machine:port ». None pour la chercher aux endroits
            habituels.
        stockage: Stockage S3 où ranger les fichiers, ou None pour les ranger dans « donnees ».
        domaine: Domaine de l'installation. « acme » se lit dans « acme.exemple.ci »
            si le domaine est « exemple.ci ».
        resolution: Où se lit le client d'une demande. Choisi à la création du projet.
        client_par_defaut: Client servi quand l'application n'en a qu'un.
        fuseau: Fuseau du lieu, pour les travaux qui reviennent à heure fixe.
        boite: Boîte d'envoi des e-mails, ou None si aucune n'est réglée.
        adresse: Adresse publique de l'application, comme « https://exemple.ci:8443 », pour les
            liens des e-mails. None si le serveur n'a pas de domaine.
        activite: Vrai si le wrapper attend de savoir ce que vise chaque demande
            (app/activite.py).
        direct: Clé qui signe l'accès à ce que le wrapper envoie aux pages (app/direct.py), ou None
            s'il n'envoie rien. Elle ne s'affiche pas avec les autres réglages.
        version: Version de l'application livrée, comme « 1.4.0 », pour ses notes de diagnostic
            (app/carnet.py). Vide avec « kora dev ».
        services: Code secret de chaque service extérieur réglé (app/services.py). Ils ne
            s'affichent pas avec les autres réglages.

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
    place_par_client: int | None = PLACE_PAR_CLIENT
    antivirus: Antivirus = "exige"
    clamav: str | None = None
    stockage: AccesAuStockage | None = None
    domaine: str | None = None
    resolution: Resolution = RESOLUTION
    client_par_defaut: str = CLIENT_PAR_DEFAUT
    fuseau: ZoneInfo = FUSEAU
    boite: Boite | None = None
    adresse: str | None = None
    activite: bool = False
    direct: bytes | None = field(default=None, repr=False)
    version: str = ""
    services: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)

    @classmethod
    def lire(cls, environnement: Mapping[str, str]) -> Reglages:
        """Lit les réglages dans des variables d'environnement.

        Args:
            environnement: Variables à lire, d'ordinaire os.environ. Sont lues
                KORA_PORT et KORA_SECRET (obligatoires), KORA_HOTE (127.0.0.1 par
                défaut), KORA_BASE, KORA_DONNEES, KORA_FICHIERS_PAR_CLIENT (en octets, 0 pour
                aucune limite), KORA_ANTIVIRUS, KORA_CLAMAV, KORA_DOMAINE, KORA_ADRESSE,
                KORA_COURRIEL, KORA_FUSEAU, KORA_DIRECT (en base64), KORA_ACTIVITE,
                KORA_APPLICATION_VERSION, KORA_DEV et KORA_TRACE (« 1 » pour activer), et celles
                d'« AccesAuStockage.lire » et de « services.lire ».

        Returns:
            Les réglages, contrôlés.

        Raises:
            ReglageInvalideError: KORA_PORT manque ou n'est pas un port, KORA_SECRET manque
                ou se devine, KORA_FICHIERS_PAR_CLIENT n'est pas un nombre,
                KORA_ANTIVIRUS n'est pas une valeur connue, KORA_FUSEAU n'existe pas,
                KORA_COURRIEL ne décrit pas une boîte, SERVICES est mal rempli dans
                app/projet.py, ou KORA_STOCKAGE est mal réglé ou donné hors
                de « kora dev ».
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
        place = environnement.get("KORA_FICHIERS_PAR_CLIENT", "")
        if place and not (place.isascii() and place.isdigit()):
            raise ReglageInvalideError(
                f"KORA_FICHIERS_PAR_CLIENT vaut « {place} », qui n'est pas un nombre d'octets."
            )
        antivirus = environnement.get("KORA_ANTIVIRUS") or "exige"
        if antivirus not in ("exige", "systeme", "aucun"):
            raise ReglageInvalideError(
                f"KORA_ANTIVIRUS vaut « {antivirus} ». Valeurs admises : exige, systeme, aucun."
            )
        try:
            codes = services.lire(environnement)
        except ValueError as erreur:
            raise ReglageInvalideError(str(erreur)) from None
        try:
            boite = Boite.lire(environnement)
        except BoiteInvalideError as erreur:
            raise ReglageInvalideError(str(erreur)) from None
        return cls(
            hote=environnement.get("KORA_HOTE", "127.0.0.1"),
            port=int(port),
            secret=secret,
            developpement=environnement.get("KORA_DEV") == "1",
            trace=environnement.get("KORA_TRACE") == "1",
            # Vide vaut absent : une variable vidée n'est pas une adresse.
            base=environnement.get("KORA_BASE") or None,
            donnees=Path(donnees) if (donnees := environnement.get("KORA_DONNEES")) else None,
            place_par_client=(int(place) or None) if place else PLACE_PAR_CLIENT,
            antivirus=antivirus,
            clamav=environnement.get("KORA_CLAMAV") or None,
            stockage=AccesAuStockage.lire(environnement),
            domaine=environnement.get("KORA_DOMAINE") or None,
            fuseau=lire_le_fuseau(environnement.get("KORA_FUSEAU", "")),
            boite=boite,
            adresse=environnement.get("KORA_ADRESSE", "").rstrip("/") or None,
            activite=environnement.get("KORA_ACTIVITE") == "1",
            direct=base64.b64decode(environnement.get("KORA_DIRECT", "")) or None,
            version=environnement.get("KORA_APPLICATION_VERSION", ""),
            services=codes,
        )


def lire_le_fuseau(nom: str) -> ZoneInfo:
    """Trouve un fuseau par son nom.

    Args:
        nom: Un continent et une ville, comme « Europe/Paris ». Vide : le fuseau de départ.

    Returns:
        Le fuseau.

    Raises:
        ReglageInvalideError: Aucun fuseau ne porte ce nom.
    """
    if not nom:
        return FUSEAU
    try:
        return ZoneInfo(nom)
    # ValueError : un nom qui ressemble à un chemin. OSError : celui d'un continent, un dossier.
    except KeyError, ValueError, OSError:
        raise ReglageInvalideError(
            f"KORA_FUSEAU vaut « {nom} », qui n'est pas un fuseau horaire. Écrivez un continent et"
            " une ville, comme « Africa/Abidjan »."
        ) from None
