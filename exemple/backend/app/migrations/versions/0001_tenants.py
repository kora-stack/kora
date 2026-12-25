"""Clients de l'application, et fonctions qui les désignent.

L'application ne lit pas la liste des clients : elle demande un client par son
nom, et n'apprend rien des autres.
"""

import uuid

import sqlalchemy as sa
from alembic import op

from app.projet import CLIENT_PAR_DEFAUT

revision = "0001"
down_revision = None

# Exécutées avec les droits du propriétaire, elles sont les seules portes de
# l'application vers le schéma « kora ». « search_path » vide : personne ne peut
# glisser une autre table à la place de la bonne.
#
# « $1 » et non le nom de l'argument : si une colonne porte le même nom, SQL prend
# la colonne, et toute demande mènerait au premier client de la table.
FONCTIONS = (
    """create function public.kora_tenant(text) returns uuid
       language sql stable security definer set search_path = ''
       as $$ select id from kora.tenants where identifiant = $1 and actif $$""",
    """create function public.kora_version() returns text
       language sql stable security definer set search_path = ''
       as $$ select version_num from kora.alembic_version $$""",
)


def upgrade() -> None:
    """Crée la table des clients, le client par défaut et les deux fonctions."""
    tenants = op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("identifiant", sa.Text, nullable=False, unique=True),
        sa.Column("nom", sa.Text, nullable=False),
        # Un client suspendu garde ses données, mais n'y accède plus.
        sa.Column("actif", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column(
            "cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        # C'est aussi un sous-domaine : mêmes caractères.
        sa.CheckConstraint(
            "identifiant ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'", name="identifiant_de_domaine"
        ),
        schema="kora",
    )
    # Le client par défaut existe toujours : une application à un seul client
    # peut en accueillir d'autres plus tard, sans reprendre ses données.
    op.bulk_insert(
        tenants,
        [{"id": uuid.uuid7(), "identifiant": CLIENT_PAR_DEFAUT, "nom": "Client par défaut"}],
    )
    for fonction in FONCTIONS:
        op.execute(fonction)


def downgrade() -> None:
    """Retire tout ce que la montée a créé."""
    op.execute("drop function public.kora_tenant(text)")
    op.execute("drop function public.kora_version()")
    op.drop_table("tenants", schema="kora")
