"""La file des travaux de fond, telle que le code la voit."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele


class Etat(StrEnum):
    """Où en est un travail."""

    ATTENTE = "attente"
    """À faire, à sa date. Il est en cours si « commence_le » est rempli."""

    RETARD = "retard"
    """Sa date est passée depuis trop longtemps : une personne dit s'il faut encore le faire."""

    FINI = "fini"
    ECHEC = "echec"
    """Tous ses essais ont échoué."""

    ABANDONNE = "abandonne"


class LigneDeTravail(DuClient, Modele):
    """Un travail, créé par la migration 0018.

    Attributes:
        genre: Nom du travail, comme « consultations.rappel ».
        donnees: Ce qu'il lui faut pour se faire. Peut nommer une personne : jamais montré.
        etat: Où il en est.
        regulier: Vrai s'il revient de lui-même.
        a_faire_le: Date à partir de laquelle il peut se faire.
        essais: Nombre d'essais commencés.
        commence_le: Début du dernier essai. None entre deux essais.
        fini_le: Date de sa fin, réussie ou non.
        erreur: Pourquoi le dernier essai a échoué, en une phrase à montrer.
        lance_le: Date où il a été demandé.
        lance_par: Compte de qui l'a demandé. None si l'application a agi seule.
        decide_par: Compte de qui l'a relancé ou abandonné en dernier.
    """

    __tablename__ = "travaux"

    genre: Mapped[str]
    donnees: Mapped[dict[str, Any]] = mapped_column(JSONB)
    etat: Mapped[str] = mapped_column(default=Etat.ATTENTE)
    regulier: Mapped[bool] = mapped_column(default=False)
    a_faire_le: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    essais: Mapped[int] = mapped_column(default=0)
    commence_le: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    fini_le: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    erreur: Mapped[str | None]
    lance_le: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    lance_par: Mapped[uuid.UUID | None]
    decide_par: Mapped[uuid.UUID | None]
