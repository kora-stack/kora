"""Documents imprimés : le nom du client, pour l'écrire en haut."""

from alembic import op

from app.base.tables import CHEMIN, CLIENT_COURANT

revision = "0020"
down_revision = "0019"


def upgrade() -> None:
    """Crée la fonction.

    L'application ne lit pas la liste des clients. Celle-ci ne lui dit que le nom de celui qu'elle
    sert.
    """
    op.execute(
        f"""create function public.kora_titre_du_client() returns text
           language sql stable security definer {CHEMIN}
           as $$ select nom from kora.tenants where id = {CLIENT_COURANT} $$"""  # noqa: S608
    )


def downgrade() -> None:
    """Retire la fonction."""
    op.execute("drop function public.kora_titre_du_client()")
