"""Base commune des modèles, c'est-à-dire des tables vues par le code.

Un modèle décrit une table qui existe déjà : c'est une migration qui la crée,
avec « creer_table_du_client ».
"""

import uuid
from datetime import datetime
from typing import Any, ClassVar

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.base.tables import CLIENT_COURANT


class Modele(DeclarativeBase):
    """Classe dont hérite tout modèle."""


class DuClient:
    """Colonnes communes à toutes les tables séparées par client.

    Aucune des deux ne se remplit à la main : le code crée un objet sans penser au
    client, et PostgreSQL y met celui de la transaction.

    Attributes:
        tenant_id: Client à qui la ligne appartient.
        id: Identifiant de la ligne. Un UUIDv7 : il ne se devine pas, et range les
            lignes par date de création.

    Example:
        Le modèle des factures::

            class Facture(DuClient, Modele):
                __tablename__ = "factures"

                numero: Mapped[str]
                montant: Mapped[Decimal] = mapped_column(sa.Numeric(14, 2))
    """

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=sa.text(CLIENT_COURANT), sort_order=-2
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7, sort_order=-1)


class Suivie:
    """Colonnes d'une table dont PostgreSQL note les changements.

    La migration de la table appelle « suivre_les_changements ». Le code ne remplit aucune
    de ces colonnes : la base remplacerait la valeur, sans que l'objet en mémoire le sache.
    « app.comptes.suivi.lire_le_suivi » les rend prêtes à montrer.

    Attributes:
        ajoute_le: Date de l'ajout. None pour une ligne d'avant le suivi.
        ajoute_par: Compte de qui l'a ajoutée. None si l'application a agi seule.
        modifie_le: Date du dernier changement. None s'il n'y en a pas eu.
        modifie_par: Compte de qui l'a fait. None si l'application a agi seule.

    Example:
        ::

            class Facture(Suivie, DuClient, Modele):
                __tablename__ = "factures"
    """

    # SQLAlchemy relit ce que la base a écrit, au lieu de le deviner, et tout de suite : plus
    # tard, lire la colonne ferait une requête là où le code n'en attend pas, donc une erreur.
    __mapper_args__: ClassVar[dict[str, Any]] = {"eager_defaults": True}

    ajoute_le: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.FetchedValue()
    )
    ajoute_par: Mapped[uuid.UUID | None] = mapped_column(server_default=sa.FetchedValue())
    modifie_le: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.FetchedValue(),
        server_onupdate=sa.FetchedValue(),
    )
    modifie_par: Mapped[uuid.UUID | None] = mapped_column(
        server_default=sa.FetchedValue(), server_onupdate=sa.FetchedValue()
    )


class Cherchable:
    """Colonne d'une table où l'on cherche sans tenir compte des accents.

    La migration de la table appelle « chercher_dans ». Seul PostgreSQL écrit cette colonne, et le
    code ne s'en sert que dans « app.base.recherche.contient ».

    Attributes:
        kora_recherche: Le texte des champs cherchés, sans accents ni majuscules. Une requête ne
            la lit pas, et la demander à un objet lu est une erreur.

    Example:
        ::

            class Facture(Cherchable, Jetable, Modele):
                __tablename__ = "factures"
    """

    kora_recherche: Mapped[str] = mapped_column(
        server_default=sa.FetchedValue(),
        server_onupdate=sa.FetchedValue(),
        deferred=True,
        deferred_raiseload=True,
    )


class Jetable(Suivie, DuClient):
    """Colonnes d'une table qui a une corbeille.

    La migration de la table appelle « ajouter_une_corbeille ». Une ligne supprimée n'est vue
    d'aucune requête : voir « app.base.corbeille ».

    Attributes:
        version: Avance à chaque changement de la ligne. La migration la crée :
            « sa.Column("version", sa.Integer, nullable=False, server_default="1") ».
        supprime_le: Date de la suppression. None pour une ligne en place.
        supprime_par: Compte de qui l'a supprimée. None si l'application a agi seule.

    Example:
        ::

            class Facture(Jetable, Modele):
                __tablename__ = "factures"
    """

    version: Mapped[int] = mapped_column(default=1)
    supprime_le: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.FetchedValue(),
        server_onupdate=sa.FetchedValue(),
    )
    supprime_par: Mapped[uuid.UUID | None] = mapped_column(
        server_default=sa.FetchedValue(), server_onupdate=sa.FetchedValue()
    )
