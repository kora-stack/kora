"""Boîte d'envoi : le serveur d'e-mails de l'équipe, et comment y entrer.

Kora n'envoie rien lui-même : il confie chaque message à la boîte que l'équipe a déjà, chez Google,
Microsoft ou son hébergeur. « kora-wrapper courriel regler » la règle sur le serveur, et
l'application la reçoit dans KORA_COURRIEL.
"""

import ipaddress
import re
from collections.abc import Mapping
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

TLS_DIRECT = 465
"""Port où la connexion est chiffrée dès le premier octet. Sur les autres, elle le devient ensuite,
par « STARTTLS »."""

_ICI = ("127.0.0.1", "::1", "localhost")
"""Cette machine : rien n'y passe par le réseau."""


class BoiteInvalideError(Exception):
    """La boîte d'envoi est mal réglée. Le message peut être montré : il ne cite aucune valeur."""


def est_un_email(texte: str) -> bool:
    """Écarte une faute de frappe évidente. Seul un envoi prouverait que l'adresse existe.

    Args:
        texte: Adresse sans espace autour.

    Returns:
        Vrai pour « awa@exemple.ci » comme pour « awa@serveur ».
    """
    nom, _, domaine = texte.rpartition("@")
    return (
        bool(nom and domaine)
        and "@" not in nom
        and len(texte) <= 254
        and texte.isprintable()
        and re.search(r"[\s<>,;\"]", texte) is None
    )


class AccesMicrosoft(BaseModel):
    """Clé d'application de Microsoft 365, qui remplace le mot de passe.

    Attributes:
        locataire: Identifiant de l'annuaire de l'équipe chez Microsoft.
        application: Identifiant de l'application déclarée dans cet annuaire.
        secret: Son secret. Il ne s'affiche pas avec le reste.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    # Le locataire entre dans une adresse : rien d'autre qu'un identifiant ou un nom de domaine.
    locataire: Annotated[str, Field(pattern=r"^[A-Za-z0-9.-]{1,255}$")]
    application: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
    secret: Annotated[str, Field(min_length=1, repr=False)]


class Boite(BaseModel):
    """Serveur d'e-mails auquel l'application confie ses messages.

    Attributes:
        serveur: Nom du serveur, comme « smtp.gmail.com ».
        port: Son port. 465 : chiffré d'emblée. Tout autre : chiffré ensuite, et refusé sinon.
        expediteur: Adresse d'où partent les messages.
        compte: Compte qui ouvre la boîte. Vide si le serveur n'en demande pas.
        mot_de_passe: Son mot de passe. Il ne s'affiche pas avec le reste.
        microsoft: Clé d'application, à la place du mot de passe.

    Example:
        Dans un test::

            Boite(serveur="127.0.0.1", port=2525, expediteur="ecole@exemple.ci")
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    serveur: str
    port: Annotated[int, Field(ge=1, le=65535)]
    expediteur: str
    compte: str = ""
    mot_de_passe: Annotated[str, Field(repr=False)] = ""
    microsoft: AccesMicrosoft | None = None

    @property
    def locale(self) -> bool:
        """Vrai si le serveur est sur cette machine : le chiffrement n'y est pas exigé."""
        return self.serveur in _ICI

    @field_validator("serveur")
    @classmethod
    def _controler_le_serveur(cls, nom: str) -> str:
        """Refuse ce qui n'est pas le nom d'une machine, comme « smtp.exemple.ci:587 ».

        Args:
            nom: Le nom, ou une adresse IP.

        Returns:
            Le même.

        Raises:
            ValueError: Il ne convient pas.
        """
        if ":" in nom:
            ipaddress.ip_address(nom)
        elif re.fullmatch(r"[A-Za-z0-9._-]{1,253}", nom) is None:
            raise ValueError("ce n'est pas le nom d'un serveur")
        return nom

    @model_validator(mode="after")
    def _controler(self) -> Self:
        """Refuse une boîte qui ne pourrait rien envoyer.

        Returns:
            La boîte.

        Raises:
            ValueError: L'expéditeur n'est pas une adresse, ou le compte et sa clé ne vont pas
                ensemble.
        """
        if not est_un_email(self.expediteur):
            raise ValueError("l'expéditeur n'est pas une adresse e-mail")
        if self.mot_de_passe and self.microsoft:
            raise ValueError("donnez un mot de passe ou une clé d'application, pas les deux")
        if bool(self.compte) != bool(self.mot_de_passe or self.microsoft):
            raise ValueError("le compte et son mot de passe vont ensemble")
        return self

    @classmethod
    def lire(cls, environnement: Mapping[str, str]) -> Boite | None:
        """Lit la boîte dans KORA_COURRIEL.

        Args:
            environnement: Variables à lire, d'ordinaire os.environ.

        Returns:
            La boîte, ou None si aucune n'est réglée.

        Raises:
            BoiteInvalideError: Le réglage ne se lit pas, ou ne permettrait aucun envoi.
        """
        texte = environnement.get("KORA_COURRIEL", "")
        if not texte:
            return None
        try:
            return cls.model_validate_json(texte)
        except ValidationError as ecart:
            # Ni la valeur ni sa place dans le texte : un mot de passe est juste à côté.
            champs = sorted({str(erreur["loc"][0]) for erreur in ecart.errors() if erreur["loc"]})
            detail = f" ({', '.join(champs)})" if champs else ""
            raise BoiteInvalideError(
                f"KORA_COURRIEL ne décrit pas une boîte d'envoi{detail}. Réglez-la de nouveau avec"
                " « kora-wrapper courriel regler »."
            ) from None
