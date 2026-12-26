"""Rôles : ceux que Kora fournit, et les tables de ceux que chaque client crée.

Les rôles fournis sont dans le code : ils suivent ainsi les modules ajoutés, sans
migration. Les migrations 0003, 0007 et 0008 créent les tables.
"""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.base.modeles import DuClient, Modele, Suivie
from app.base.portees import Portee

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
        portee: Éléments qu'il permet de toucher : « siennes », « equipe » ou « toutes ».
    """

    __tablename__ = "droits_des_roles"

    role_id: Mapped[uuid.UUID]
    droit: Mapped[str]
    portee: Mapped[str] = mapped_column(server_default="toutes")


class Equipe(DuClient, Modele):
    """Des personnes qui travaillent ensemble, et peuvent voir les éléments les unes des autres.

    Attributes:
        nom: Son nom, unique chez le client sans différence de majuscules.
    """

    __tablename__ = "equipes"

    nom: Mapped[str]


class MembreDeLEquipe(DuClient, Modele):
    """Une personne dans une équipe. Elle peut être dans plusieurs.

    Attributes:
        equipe_id: L'équipe.
        compte_id: Son compte.
    """

    __tablename__ = "membres_des_equipes"

    equipe_id: Mapped[uuid.UUID]
    compte_id: Mapped[uuid.UUID]


class VersionDuRole(Suivie, DuClient, Modele):
    """Ce qu'un rôle était après un changement. « roles » en ajoute une à chaque fois.

    « ajoute_le » et « ajoute_par » disent quand et par qui. Ne pas confondre avec
    « VersionDesDroits », un simple compteur.

    Attributes:
        role_id: Le rôle.
        numero: 1 pour la première.
        nom: Son nom à ce moment-là.
        droits: Noms de ses droits, triés.
        limites: Portée de ceux qui ne valaient pas pour tous les éléments.
    """

    __tablename__ = "versions_des_roles"

    role_id: Mapped[uuid.UUID]
    numero: Mapped[int]
    nom: Mapped[str]
    droits: Mapped[list[str]] = mapped_column(ARRAY(sa.Text))
    limites: Mapped[dict[str, Portee]] = mapped_column(JSONB)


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
