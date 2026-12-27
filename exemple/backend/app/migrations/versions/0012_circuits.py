"""Circuits de validation : leurs réglages, les demandes et les décisions.

Un module n'en suit un que si sa migration appelle « suivre_un_circuit ».
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.base.audit import tenir_le_journal
from app.base.tables import creer_table_du_client, suivre_les_changements
from app.circuits.tables import ETATS_EN_PLACE, installer_les_gardes, retirer_les_gardes

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    """Crée les tables, et ce qui empêche d'en réécrire l'histoire."""
    creer_table_du_client(
        "circuits_de_validation",
        sa.Column("module", sa.Text, nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column("regles", JSONB, nullable=False),
        sa.UniqueConstraint("tenant_id", "module", "numero"),
    )
    suivre_les_changements("circuits_de_validation")
    creer_table_du_client(
        "demandes_de_validation",
        sa.Column("module", sa.Text, nullable=False),
        # Sans clé étrangère : chaque module a sa table. PostgreSQL vérifie à l'envoi.
        sa.Column("element_id", sa.Uuid, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("circuit_id", sa.Uuid, nullable=False),
        sa.Column("etapes", JSONB, nullable=False),
        sa.Column("valeur", sa.Text, nullable=False),
        sa.Column("etat", sa.Text, nullable=False),
        sa.Column("etape", sa.Integer, nullable=False),
        sa.Column("ajoute_par", sa.Uuid),
        sa.Column("auteurs", sa.ARRAY(sa.Uuid), nullable=False),
        sa.Column("envoyee_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("envoyee_par", sa.Uuid),
        sa.ForeignKeyConstraint(
            ["tenant_id", "circuit_id"],
            ["circuits_de_validation.tenant_id", "circuits_de_validation.id"],
        ),
        sa.ForeignKeyConstraint(["tenant_id", "envoyee_par"], ["comptes.tenant_id", "comptes.id"]),
        # Une dépense ne se valide jamais toute seule.
        sa.CheckConstraint("jsonb_array_length(etapes) > 0", name="demande_avec_etapes"),
    )
    # Une seule à la fois par élément. Sert aussi au verrou, à chaque changement d'un élément.
    op.create_index(
        "validation_en_place",
        "demandes_de_validation",
        ["tenant_id", "module", "element_id"],
        unique=True,
        postgresql_where=sa.text(f"etat in ({ETATS_EN_PLACE})"),
    )
    op.create_index(
        "validation_par_element",
        "demandes_de_validation",
        ["tenant_id", "element_id", "envoyee_le"],
    )
    creer_table_du_client(
        "decisions_de_validation",
        sa.Column("demande_id", sa.Uuid, nullable=False),
        sa.Column("element_id", sa.Uuid, nullable=False),
        sa.Column("nom", sa.Text, nullable=False),
        sa.Column("etape", sa.Integer, nullable=False),
        sa.Column("geste", sa.Text, nullable=False),
        sa.Column("motif", sa.Text),
        sa.Column("candidats", sa.ARRAY(sa.Uuid)),
        sa.Column("le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("par", sa.Uuid),
        sa.ForeignKeyConstraint(
            ["tenant_id", "demande_id"],
            ["demandes_de_validation.tenant_id", "demandes_de_validation.id"],
        ),
        sa.ForeignKeyConstraint(["tenant_id", "par"], ["comptes.tenant_id", "comptes.id"]),
        sa.UniqueConstraint("tenant_id", "demande_id", "etape", "geste"),
        sa.CheckConstraint(
            "geste in ('valide', 'renvoie', 'refuse', 'reprend', 'rouvre')", name="geste_connu"
        ),
        sa.CheckConstraint(
            "geste in ('valide', 'reprend') or btrim(motif, E' \\n\\t') <> ''", name="motif_dit"
        ),
    )
    installer_les_gardes()
    tenir_le_journal("circuits_de_validation", nom="module")
    tenir_le_journal(
        "demandes_de_validation",
        nom="nom",
        element="element_id",
        # Déjà dans le journal, sous une autre forme.
        ignores=("circuit_id", "etapes", "ajoute_par", "auteurs", "envoyee_le", "envoyee_par"),
    )
    tenir_le_journal(
        "decisions_de_validation",
        nom="nom",
        element="element_id",
        ignores=("demande_id", "le", "par"),
    )


def downgrade() -> None:
    """Retire les tables. Le journal d'audit garde ce qui a été décidé."""
    for table in ("decisions_de_validation", "demandes_de_validation", "circuits_de_validation"):
        op.drop_table(table)
    retirer_les_gardes()
