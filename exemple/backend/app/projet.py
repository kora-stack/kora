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
"""Couleur du nom et du bouton dans les e-mails, des documents imprimés et de la fenêtre de
l'application installée : un dièse, puis six chiffres ou lettres de a à f. Celles des pages sont
dans frontend/src/app/globals.css."""

LOGO = ""
"""Logo des documents imprimés, comme « logo.png » : un PNG ou un JPEG posé à côté de ce fichier.
Vide : le nom de l'application seul."""

COORDONNEES: Sequence[str] = ()
"""Ce qui suit le nom en haut des documents imprimés, une ligne chacune, comme
("Rue des Jardins, Abidjan", "Tél. 27 22 00 00 00")."""

INSTALLABLE = True
"""Permet d'installer l'application sur un téléphone ou un ordinateur, avec son icône et sa fenêtre.
False l'éteint, et remet le menu en haut des pages sur un téléphone."""

MENUS_DU_TELEPHONE: Sequence[str] = ()
"""Pages à mettre en bas d'un téléphone, sous le pouce : quatre adresses au plus, comme
("/rendez-vous/", "/clients/"). Vide : les premières du menu. Chacun ne voit que celles que ses
droits lui ouvrent."""

CLIENT_PAR_DEFAUT = "defaut"
"""Nom court du client qui existe toujours, le seul en mono-tenant."""

SOURCES_EXTERIEURES: Mapping[str, Sequence[str]] = {}
"""Services extérieurs auxquels les pages ont droit. Vide : elles ne parlent qu'à
leur serveur. La clé dit pour quoi faire : « img-src » pour des images,
« connect-src » pour des données, « font-src », « style-src » ou « script-src ».

Par exemple, pour un fond de carte :
{"img-src": ["https://tile.openstreetmap.org"]}. Relancez ensuite « kora dev »."""

SERVICES: Mapping[str, str] = {}
"""Services extérieurs que l'application appelle avec un code secret : un envoi de SMS, un paiement
par téléphone. Le nom, puis ce que le client doit donner, qu'il lira sur son serveur.

Par exemple : {"sms": "Clé du service de SMS"}. Le code se lit avec « services.secret("sms") », et
n'est jamais écrit ici. Voir app/services.py."""
