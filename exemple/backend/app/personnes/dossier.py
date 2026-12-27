"""Le dossier compressé que l'on remet à une personne.

Elle le lit sans l'application : « donnees.html » s'ouvre dans un navigateur. « donnees.json » porte
la même chose pour un autre logiciel, et « fichiers/ » les fichiers joints.
"""

import asyncio
import json
import re
import zipfile
from collections.abc import Sequence
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

from app.fichiers.rangement import Attente, Rangement
from app.personnes.recherche import Fiche

PERDU = "ce fichier n'est plus sur le serveur"
"""Dit à la place d'un fichier que le rangement n'a plus."""

SANS_LE_COMPTE = (
    "Un compte pour se connecter à l'application n'est pas dans ce dossier : la personne qui l'a le"
    " voit dans « Mon compte »."
)
"""La recherche ne passe pas par les comptes : le dossier ne doit pas paraître tout dire."""

_STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; max-width: 42rem; margin: 2rem auto; padding: 0 1rem }
h2 { margin-top: 2rem; font-size: 1.1rem }
dt { color: #555 }
dd { margin: 0 0 .5rem; white-space: pre-wrap; overflow-wrap: anywhere }
""".strip()


async def composer(
    fiches: Sequence[Fiche],
    vers: Path,
    rangement: Rangement | None,
    client: UUID,
    le: datetime,
    reserves: Sequence[str],
) -> None:
    """Écrit le dossier compressé.

    Args:
        fiches: Les fiches choisies.
        vers: Où l'écrire. S'il existe, il est remplacé.
        rangement: Où sont les fichiers joints. None : l'application n'en garde pas.
        client: Client à qui ils sont.
        le: Date écrite dans le dossier.
        reserves: Champs que la personne qui le prépare n'a pas le droit de voir. Le dossier dit
            qu'ils y manquent.

    Raises:
        RangementIndisponibleError: Les fichiers ne se lisent pas. Le dossier est à effacer.
    """
    copie = vers.with_name(vers.name + "-copie")
    places: dict[UUID, str | None] = {}
    try:
        with await asyncio.to_thread(zipfile.ZipFile, vers, "w", zipfile.ZIP_DEFLATED) as dossier:
            for fichier in (fichier for fiche in fiches for fichier in fiche.fichiers):
                if fichier.id in places:
                    continue
                if rangement is None or not await rangement.copier(client, fichier.id, copie):
                    places[fichier.id] = None
                    continue
                # Un numéro devant : deux fichiers peuvent porter le même nom.
                nom = re.sub(r"[\\/:]", "_", fichier.nom)
                place = f"fichiers/{len(places) + 1:03} {nom}"
                # Une photo ou un PDF est déjà compressé.
                await asyncio.to_thread(dossier.write, copie, place, zipfile.ZIP_STORED)
                places[fichier.id] = place
            dossier.writestr("donnees.html", _en_page(fiches, places, le, reserves))
            dossier.writestr("donnees.json", _en_json(fiches, places, le, reserves))
    finally:
        await asyncio.to_thread(Attente.oublier, copie)


def _en_json(
    fiches: Sequence[Fiche], places: dict[UUID, str | None], le: datetime, reserves: Sequence[str]
) -> str:
    """Écrit les données pour un autre logiciel.

    Args:
        fiches: Les fiches.
        places: Place de chaque fichier dans le dossier. None s'il manque.
        le: Date du dossier.
        reserves: Champs qui n'y sont pas.

    Returns:
        Le texte. Une date y est au format international, et une somme est un texte, pour rester
        juste.
    """
    contenu = {
        "le": le.isoformat(timespec="seconds"),
        "a_savoir": SANS_LE_COMPTE,
        "champs_non_remis": [*reserves],
        "fiches": [
            {
                "module": fiche.fouille.mots.titre,
                "nom": fiche.nom,
                "dans_la_corbeille": fiche.supprimee,
                # Une liste : deux champs peuvent avoir le même libellé.
                "champs": [
                    {"champ": fiche.fouille.mots.libelle(colonne), "valeur": valeur}
                    for colonne, valeur in fiche.valeurs.items()
                ],
                "fichiers": [
                    {
                        "champ": fiche.fouille.mots.libelle(fichier.champ),
                        "nom": fichier.nom,
                        "place": places[fichier.id],
                    }
                    for fichier in fiche.fichiers
                ],
            }
            for fiche in fiches
        ],
    }
    return json.dumps(contenu, ensure_ascii=False, indent=2, default=str)


def _en_page(
    fiches: Sequence[Fiche], places: dict[UUID, str | None], le: datetime, reserves: Sequence[str]
) -> str:
    """Écrit les données pour la personne.

    Args:
        fiches: Les fiches.
        places: Place de chaque fichier dans le dossier. None s'il manque.
        le: Date du dossier.
        reserves: Champs qui n'y sont pas.

    Returns:
        Une page web qui se lit seule, sans rien charger.
    """
    morceaux = [
        '<!doctype html>\n<html lang="fr">\n<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width">',
        f"<title>Données personnelles</title>\n<style>{_STYLE}</style>",
        f"<h1>Données personnelles</h1>\n<p>Préparé le {le:%d/%m/%Y}.</p>",
    ]
    if reserves:
        morceaux.append(
            f"<p>Ces champs ne sont pas dans ce dossier : {escape('; '.join(reserves))}.</p>"
        )
    for fiche in fiches:
        mots = fiche.fouille.mots
        titre = f"{mots.titre} : {fiche.nom}" if fiche.nom else mots.titre
        morceaux.append(f"<h2>{escape(titre)}{' (supprimé)' if fiche.supprimee else ''}</h2>\n<dl>")
        for colonne, valeur in fiche.valeurs.items():
            libelle, texte = escape(mots.libelle(colonne)), escape(mots.ecrire(colonne, valeur))
            morceaux.append(f"<dt>{libelle}</dt><dd>{texte}</dd>")
        for fichier in fiche.fichiers:
            place = places[fichier.id]
            lien = (
                f"{escape(fichier.nom)} ({PERDU})"
                if place is None
                else f'<a href="{escape(_en_adresse(place))}">{escape(fichier.nom)}</a>'
            )
            morceaux.append(f"<dt>{escape(mots.libelle(fichier.champ))}</dt><dd>{lien}</dd>")
        morceaux.append("</dl>")
    morceaux.append(f"<p>{SANS_LE_COMPTE}</p>")
    return "\n".join(morceaux) + "\n</html>\n"


def _en_adresse(place: str) -> str:
    """Écrit la place d'un fichier comme une adresse.

    Args:
        place: Sa place, comme « fichiers/001 reçu n° 5.pdf ».

    Returns:
        L'adresse, où « # » et « ? » ne coupent plus le nom.
    """
    return quote(place)
