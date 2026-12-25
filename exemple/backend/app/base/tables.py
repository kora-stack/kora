"""Tables séparées par client, à créer dans une migration.

Example:
    Le corps d'une migration qui ajoute les factures::

        def upgrade() -> None:
            creer_table_du_client(
                "factures",
                sa.Column("numero", sa.Text, nullable=False),
                sa.Column("montant", sa.Numeric(14, 2), nullable=False),
                sa.UniqueConstraint("tenant_id", "numero"),
            )


        def downgrade() -> None:
            op.drop_table("factures")
"""

import sqlalchemy as sa
from alembic import op

REGLAGE = "kora.tenant"
"""Réglage PostgreSQL qui porte le client de la transaction en cours."""

CLIENT_COURANT = f"nullif(current_setting('{REGLAGE}', true), '')::uuid"
"""Client de la transaction, en SQL. Vaut NULL si aucun n'est choisi."""

REGLE = f"tenant_id = {CLIENT_COURANT}"
"""Condition que toute ligne lue ou écrite doit remplir. Sans client choisi,
elle n'est jamais vraie : rien ne se lit, rien ne s'écrit."""


def creer_table_du_client(nom: str, *elements: sa.schema.SchemaItem) -> None:
    """Crée une table dont chaque client ne voit que ses lignes.

    C'est la seule façon de créer une table métier. Elle ajoute « tenant_id »,
    rempli tout seul, et « id », puis la règle de séparation. L'application refuse
    de démarrer si une table ne l'a pas.

    Une clé étrangère vers une autre table métier contient toujours « tenant_id » :
    une ligne ne peut ainsi pas en désigner une d'un autre client.

    Args:
        nom: Nom de la table, dans le schéma public.
        *elements: Autres colonnes et contraintes, comme pour « op.create_table ».

    Example:
        Des lignes de facture, liées à leur facture::

            creer_table_du_client(
                "lignes",
                sa.Column("facture_id", sa.Uuid, nullable=False),
                sa.ForeignKeyConstraint(
                    ["tenant_id", "facture_id"], ["factures.tenant_id", "factures.id"]
                ),
            )
    """
    op.create_table(
        nom,
        sa.Column("tenant_id", sa.Uuid, nullable=False, server_default=sa.text(CLIENT_COURANT)),
        sa.Column("id", sa.Uuid, nullable=False),
        *elements,
        sa.PrimaryKeyConstraint("tenant_id", "id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["kora.tenants.id"]),
    )
    table = citer(nom)
    op.execute(f"alter table {table} enable row level security")
    # FORCE : la règle vaut aussi pour le compte qui possède la table.
    op.execute(f"alter table {table} force row level security")
    # Sans « for », la règle vaut pour lire, ajouter, modifier et supprimer.
    op.execute(f"create policy client on {table} using ({REGLE})")


def citer(nom: str) -> str:
    """Met un nom de table entre guillemets, pour l'écrire dans un ordre SQL.

    Args:
        nom: Nom de la table, tel quel.

    Returns:
        Le nom, que ses caractères ne peuvent plus faire sortir des guillemets.
    """
    return '"' + nom.replace('"', '""') + '"'
