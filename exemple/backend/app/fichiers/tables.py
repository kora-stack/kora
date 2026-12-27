"""Table qui dit quels fichiers sont joints à quel élément d'un module, à créer dans une migration.

Example:
    La migration des factures ::

        creer_les_fichiers("factures")

    Leur « depot.py » ::

        class FichierDeFacture(Joint, Modele):
            __tablename__ = "fichiers_de_factures"
"""

from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Mapped

from app.base.audit import tenir_le_journal
from app.base.modeles import DuClient
from app.base.tables import creer_table_du_client


class Joint(DuClient):
    """Un fichier joint à un élément.

    Attributes:
        element_id: L'élément.
        champ: Son champ, comme « scan ».
        rang: Place du fichier dans ce champ, à partir de 0 : page 1, page 2, page 3.
        fichier_id: Le fichier. Il n'est joint qu'une fois.
        nom: Le nom du fichier, pour le journal.
    """

    element_id: Mapped[UUID]
    champ: Mapped[str]
    rang: Mapped[int]
    fichier_id: Mapped[UUID]
    nom: Mapped[str]


def creer_les_fichiers(table: str) -> None:
    """Crée la table des fichiers d'un module. Une seule sert à tous ses champs.

    PostgreSQL refuse alors de joindre le fichier d'un autre client, ou le même fichier à deux
    éléments. Les liens d'un élément effacé pour de bon s'effacent avec lui ; ses fichiers, au
    ménage suivant (app/fichiers/menage.py).

    Args:
        table: Nom de la table du module, créée par « creer_table_du_client ».
    """
    nom = f"fichiers_de_{table}"
    creer_table_du_client(
        nom,
        sa.Column("element_id", sa.Uuid, nullable=False),
        sa.Column("champ", sa.Text, nullable=False),
        sa.Column("rang", sa.Integer, nullable=False),
        sa.Column("fichier_id", sa.Uuid, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        # Elle sert aussi d'index au ménage, qui cherche les fichiers que rien ne désigne.
        sa.UniqueConstraint("tenant_id", "fichier_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "element_id"], [f"{table}.tenant_id", f"{table}.id"], ondelete="cascade"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "fichier_id"], ["fichiers_joints.tenant_id", "fichiers_joints.id"]
        ),
    )
    # PostgreSQL le nomme : le nom de la table est déjà long.
    op.create_index(None, nom, ["tenant_id", "element_id"])
    # Dans l'histoire de l'élément : « a ajouté scan2.jpg ».
    tenir_le_journal(nom, nom="nom", element="element_id", ignores=("rang",))
