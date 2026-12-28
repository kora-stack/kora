"""Réponses données à « kora new », que l'application suit.

Les changer ici suffit : aucune donnée n'est à reprendre.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

type Resolution = Literal["aucune", "sous-domaine", "en-tete"]
"""Façons de reconnaître le client d'une demande : dans l'adresse
(« client.exemple.com »), dans l'en-tête « x-kora-client », ou nulle part si
l'application n'a qu'un client."""

RESOLUTION: Resolution = "sous-domaine"
"""Façon retenue par ce projet."""

IDENTIFIANT = "exemple"
"""Nom court de l'application, comme dans kora.yaml."""

NOM = "Exemple"  # fmt: skip
"""Nom de l'application, montré aux personnes."""

COULEUR = "#171717"
"""Couleur du nom et du bouton dans les e-mails, et des documents imprimés : un dièse, puis six
chiffres ou lettres de a à f. Celles des pages sont dans frontend/src/app/globals.css."""

LOGO = ""
"""Logo des documents imprimés, comme « logo.png » : un PNG ou un JPEG posé à côté de ce fichier.
Vide : le nom de l'application seul."""

COORDONNEES: Sequence[str] = ()
"""Ce qui suit le nom en haut des documents imprimés, une ligne chacune, comme
("Rue des Jardins, Abidjan", "Tél. 27 22 00 00 00")."""

CLIENT_PAR_DEFAUT = "defaut"
"""Nom court du client qui existe toujours, le seul en mono-tenant."""

SOURCES_EXTERIEURES: Mapping[str, Sequence[str]] = {}
"""Services extérieurs auxquels les pages ont droit. Vide : elles ne parlent qu'à
leur serveur. La clé dit pour quoi faire : « img-src » pour des images,
« connect-src » pour des données, « font-src », « style-src » ou « script-src ».

Par exemple, pour un fond de carte :
{"img-src": ["https://tile.openstreetmap.org"]}. Relancez ensuite « kora dev »."""
