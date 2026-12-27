"""Place des fichiers d'un seul client.

L'application lit la place du client de la demande par une fonction, et n'apprend rien des autres :
voir la migration 0001. « kora-wrapper tenant place » la règle.
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"

FONCTION = """create function public.kora_place() returns bigint
    language sql stable security definer set search_path = ''
    as $$ select place from kora.tenants
          where id = nullif(current_setting('kora.tenant', true), '')::uuid $$"""


def upgrade() -> None:
    """Ajoute la colonne, vide pour qui suit la limite de tous, et la fonction."""
    op.add_column("tenants", sa.Column("place", sa.BigInteger), schema="kora")
    # 0 : sans limite.
    op.create_check_constraint("place_positive", "tenants", "place >= 0", schema="kora")
    op.execute(FONCTION)


def downgrade() -> None:
    """Retire la fonction et la colonne : chaque client suit de nouveau la limite de tous."""
    op.execute("drop function public.kora_place()")
    op.drop_column("tenants", "place", schema="kora")
