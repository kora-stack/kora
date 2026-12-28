"""Table des fichiers joints. La migration 0010 la crée."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele


class LigneFichier(DuClient, Modele):
    """Ce que la base sait d'un fichier. Son contenu est dans le rangement.

    Son contenu ne change jamais : remplacer un fichier ajoute une autre ligne. Un fichier que plus
    rien ne désigne est effacé par « app.fichiers.menage ».

    Attributes:
        champ: Champ pour lequel il a été envoyé, comme « factures.facture_scannee ».
        nom: Son nom, nettoyé par « genres.reconnaitre ».
        genre: Son type, lu dans son contenu, comme « application/pdf ».
        taille: Sa taille, en octets.
        empreinte: SHA-256 de son contenu, en hexadécimal.
        envoye_par: Compte de qui l'a envoyé.
        envoye_le: Date de l'envoi, ou « menage.SANS_DELAI » s'il est à supprimer au plus vite.
    """

    __tablename__ = "fichiers_joints"

    champ: Mapped[str]
    nom: Mapped[str]
    genre: Mapped[str]
    taille: Mapped[int] = mapped_column(sa.BigInteger)
    empreinte: Mapped[str]
    envoye_par: Mapped[UUID]
    envoye_le: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
