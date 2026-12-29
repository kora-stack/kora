"""Table de l'icône des clients, vue par le code. La migration 0023 la crée."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele


class Identite(DuClient, Modele):
    """Icône choisie par un client. Un client sans ligne a celle du projet.

    Attributes:
        icone: PNG carré de 512 points, écrit par « icone.refaire ».
        empreinte: SHA-256 de l'icône. Il est dans l'adresse de l'image : un appareil voit ainsi
            qu'elle a changé.
        change_le: Date de l'envoi.
    """

    __tablename__ = "identites"

    icone: Mapped[bytes]
    empreinte: Mapped[str]
    change_le: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
