"""E-mails : le nom court du client, pour écrire l'adresse de ses pages dans un message."""

from alembic import op

from app.base.tables import CHEMIN, CLIENT_COURANT

revision = "0019"
down_revision = "0018"


def upgrade() -> None:
    """Crée la fonction.

    L'application ne lit pas la liste des clients. Celle-ci ne lui dit que le nom de celui qu'elle
    sert, qui est déjà dans l'adresse de chacune de ses pages.
    """
    op.execute(
        f"""create function public.kora_nom_du_client() returns text
           language sql stable security definer {CHEMIN}
           as $$ select identifiant from kora.tenants where id = {CLIENT_COURANT} $$"""  # noqa: S608
    )


def downgrade() -> None:
    """Retire la fonction."""
    op.execute("drop function public.kora_nom_du_client()")
