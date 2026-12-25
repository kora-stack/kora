"""Base commune des modèles, c'est-à-dire des tables vues par le code.

Un modèle décrit une table qui existe déjà : c'est une migration qui la crée,
avec « creer_table_du_client ».
"""

import uuid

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
