"""Rôles : ceux que Kora fournit, et les tables de ceux que chaque client crée.

Les rôles fournis sont dans le code : ils suivent ainsi les modules ajoutés, sans
migration. La migration 0003 crée les tables.
"""

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele

ADMINISTRATEUR = "administrateur"
MEMBRE = "membre"
LECTEUR = "lecteur"

ROLES = {ADMINISTRATEUR: "Administrateur", MEMBRE: "Membre", LECTEUR: "Lecteur"}
"""Rôles fournis : la clé gardée dans la base, et le nom montré aux personnes."""

NOM_MAXIMAL = 60
"""Longueur maximale du nom d'un rôle, celle du contrat (contrats/roles.yaml)."""


class Role(DuClient, Modele):
    """Un rôle créé par un client.

    Attributes:
        nom: Son nom, unique chez le client sans différence de majuscules.
    """

    __tablename__ = "roles"

    nom: Mapped[str]


class DroitDuRole(DuClient, Modele):
    """Un droit donné par un rôle.

    Attributes:
        role_id: Le rôle.
        droit: Nom du droit. Il peut avoir disparu du code : il ne donne alors rien.
    """

    __tablename__ = "droits_des_roles"

    role_id: Mapped[uuid.UUID]
    droit: Mapped[str]


class VersionDesDroits(DuClient, Modele):
    """Numéro qui change avec les rôles d'un client : une ligne par client, au plus.

    Il dit à l'application que les règles gardées en mémoire ne sont plus à jour. La
    ligne sert aussi de verrou : qui la réserve est seul à gérer les comptes et les
    rôles de ce client.

    Attributes:
        version: Le numéro. Un client sans ligne en est à 0.
    """

    __tablename__ = "versions_des_droits"

    version: Mapped[int] = mapped_column(sa.BigInteger)
