"""Ce que dit un message, et la forme qu'il prend pour partir."""

import html
import re
from datetime import datetime
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, formataddr
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app import projet


def _lire_la_couleur() -> str:
    """Lit la couleur de l'application.

    Returns:
        COULEUR, dans app/projet.py. Un projet créé avant les e-mails ne l'a pas : le presque noir
        des pages la remplace.

    Raises:
        ValueError: Ce n'est pas une couleur que toutes les messageries comprennent.
    """
    couleur = str(getattr(projet, "COULEUR", "#171717"))
    if re.fullmatch(r"#[0-9a-fA-F]{6}", couleur) is None:
        raise ValueError(
            f"COULEUR, dans app/projet.py, vaut « {couleur} ». Écrivez un dièse et six chiffres ou"
            " lettres de a à f, comme « #0b6e4f »."
        )
    return couleur


COULEUR = _lire_la_couleur()
"""Couleur du trait sous le nom de l'application, et du bouton."""

OBJET_MAX = 200
"""Nombre de caractères d'un objet."""


class Bouton(BaseModel):
    """Bouton d'un message.

    Attributes:
        texte: Ce qu'il fait, comme « Voir le rendez-vous ».
        chemin: Page de l'application qu'il ouvre, comme « /rendez-vous/?voir=… ».
    """

    model_config = ConfigDict(frozen=True)

    texte: Annotated[str, Field(min_length=1, max_length=80)]
    # « //ailleurs.example » mènerait à un autre site.
    chemin: Annotated[str, Field(pattern=r"^/([^/\\\s<>\"][^\s<>\"]*)?$")]


class Message(BaseModel):
    """Un e-mail à envoyer.

    Attributes:
        numero: Le sien. Envoyé deux fois après une coupure, il garde le même, et la plupart des
            messageries n'en montrent qu'un.
        a: Adresse de la personne. Une seule : personne ne voit l'adresse d'une autre. Elle n'est
            contrôlée qu'à l'envoi : une faute de frappe dans une fiche n'arrête ainsi que ce
            message, et pas ceux des 200 autres.
        sujet: Son objet, sur une ligne. Coupé après 200 caractères.
        texte: Son contenu. Une ligne vide sépare deux paragraphes.
        bouton: Bouton placé à la fin, ou None.
        jusqu_a: Date après laquelle il n'a plus de sens, ou None.
    """

    model_config = ConfigDict(frozen=True)

    numero: UUID
    a: str
    sujet: Annotated[str, Field(min_length=1, max_length=OBJET_MAX)]
    texte: Annotated[str, Field(min_length=1, max_length=100_000)]
    bouton: Bouton | None = None
    jusqu_a: datetime | None = None

    @field_validator("a", mode="before")
    @classmethod
    def _sans_espace_autour(cls, valeur: str) -> str:
        """Retire ce qu'un copier-coller laisse autour d'une adresse.

        Args:
            valeur: L'adresse reçue.

        Returns:
            L'adresse seule.
        """
        return valeur.strip()

    @field_validator("sujet", mode="before")
    @classmethod
    def _sur_une_ligne(cls, valeur: str) -> str:
        """Met l'objet sur une ligne : une seconde deviendrait un autre en-tête du message.

        Args:
            valeur: L'objet reçu, qui peut contenir une saisie.

        Returns:
            L'objet, les blancs réduits à une espace, coupé s'il est trop long : il contient
            souvent un titre saisi par une personne.
        """
        objet = " ".join(valeur.split())
        return objet if len(objet) <= OBJET_MAX else objet[: OBJET_MAX - 1].rstrip() + "…"

    @model_validator(mode="after")
    def _controler(self) -> Self:
        """Refuse un message qui ne partirait jamais.

        Returns:
            Le message.

        Raises:
            ValueError: La date n'a pas de fuseau.
        """
        if self.jusqu_a is not None and self.jusqu_a.tzinfo is None:
            raise ValueError("la date n'a pas de fuseau")
        return self


def rediger(message: Message, expediteur: str, le: datetime, page: str = "") -> EmailMessage:
    """Met un message dans la forme que les messageries attendent.

    Il part en deux versions : du texte, que toutes savent lire, et une page simple, avec le nom et
    la couleur de l'application. Elle ne charge aucune image : la messagerie la cacherait, et une
    image à distance dirait quand la personne l'a lue.

    Args:
        message: Le message.
        expediteur: Adresse d'où il part.
        le: Date du message.
        page: Adresse entière de la page que son bouton ouvre. Sans objet s'il n'en a pas.

    Returns:
        L'e-mail, à confier à la boîte d'envoi.
    """
    courriel = EmailMessage(policy=SMTP)
    courriel["From"] = formataddr((projet.NOM, expediteur))
    courriel["To"] = message.a
    courriel["Subject"] = message.sujet
    courriel["Date"] = format_datetime(le)
    courriel["Message-ID"] = f"<{message.numero}@{expediteur.rpartition('@')[2]}>"
    # Une réponse automatique « je suis en congé » n'y répond pas.
    courriel["Auto-Submitted"] = "auto-generated"
    # Les deux versions partent en ASCII : un serveur ancien refuse ou abîme le reste.
    courriel.set_content(_en_texte(message, page), cte="quoted-printable")
    courriel.add_alternative(_en_page(message, page), subtype="html", cte="quoted-printable")
    return courriel


def _en_texte(message: Message, page: str) -> str:
    """Écrit la version en texte.

    Args:
        message: Le message.
        page: Adresse que son bouton ouvre.

    Returns:
        Le texte, avec l'adresse du bouton en toutes lettres.
    """
    parties = [message.texte.strip()]
    if message.bouton is not None:
        parties.append(f"{message.bouton.texte} :\n{page}")
    return "\n\n".join([*parties, f"-- \n{projet.NOM}"]) + "\n"


def _en_page(message: Message, page: str) -> str:
    """Écrit la version en page.

    Les messageries ignorent une feuille de style : tout est écrit sur chaque élément.

    Args:
        message: Le message.
        page: Adresse que son bouton ouvre.

    Returns:
        La page. Tout ce qui vient du message y est du texte, jamais du code.
    """
    paragraphes = re.split(r"\n\s*\n", message.texte.replace("\r\n", "\n").strip())
    corps = "\n".join(
        f'<p style="margin:0 0 16px">{html.escape(bloc).replace("\n", "<br>")}</p>'
        for bloc in paragraphes
    )
    if message.bouton is not None:
        adresse, encre = html.escape(page), _encre(COULEUR)
        corps += (
            f'\n<p style="margin:24px 0"><a href="{adresse}" style="display:inline-block;'
            f"padding:12px 20px;border-radius:6px;background:{COULEUR};color:{encre};"
            f'font-weight:600;text-decoration:none">{html.escape(message.bouton.texte)}</a></p>'
            '\n<p style="margin:0;font-size:13px;color:#666666">Le bouton ne marche pas ? Copiez'
            " cette adresse dans votre navigateur :<br>"
            f'<span style="word-break:break-all">{adresse}</span></p>'
        )
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>{html.escape(message.sujet)}</title>
</head>
<body style="margin:0;padding:24px 16px;background:#ffffff;color:#1f1f1f;\
font:16px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif">
<div style="max-width:560px;margin:0 auto">
<p style="margin:0 0 24px;padding:0 0 12px;border-bottom:2px solid {COULEUR};font-size:18px;\
font-weight:700">{html.escape(projet.NOM)}</p>
{corps}
</div>
</body>
</html>
"""


def _encre(fond: str) -> str:
    """Choisit la couleur du texte posé sur un fond, pour qu'il se lise.

    Args:
        fond: Couleur du fond, comme « #0b6e4f ».

    Returns:
        Noir sur un fond clair, blanc sur un fond foncé.
    """
    rouge, vert, bleu = (int(fond[rang : rang + 2], 16) for rang in (1, 3, 5))
    return "#000000" if 0.299 * rouge + 0.587 * vert + 0.114 * bleu > 150 else "#ffffff"
