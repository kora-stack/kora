"""Plusieurs rôles par personne."""

import sqlalchemy as sa
from alembic import op

from app.base.audit import tenir_le_journal
from app.base.tables import creer_table_du_client

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    """Range les rôles des comptes dans leur propre table. Chacun garde le sien."""
    creer_table_du_client(
        "roles_des_comptes",
        sa.Column("compte_id", sa.Uuid, nullable=False),
        sa.Column("role", sa.Text),
        sa.Column("role_id", sa.Uuid),
        # Ce qui nomme le rôle dans le journal, même une fois retiré.
        sa.Column(
            "cle",
            sa.Text,
            sa.Computed("coalesce(role, role_id::text)", persisted=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["tenant_id", "compte_id"], ["comptes.tenant_id", "comptes.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "role_id"], ["roles.tenant_id", "roles.id"]),
        sa.CheckConstraint("num_nonnulls(role, role_id) = 1", name="fourni_ou_cree"),
        sa.UniqueConstraint("tenant_id", "compte_id", "cle"),
    )
    op.create_index("roles_des_comptes_du_role", "roles_des_comptes", ["tenant_id", "role_id"])
    # L'identifiant du compte sert aussi à la ligne : plus ancien que ceux à venir, il la range la
    # première, et PostgreSQL 16 ne sait pas en faire un de cette sorte.
    # Sous FORCE, le propriétaire ne pourrait rien écrire dans une table neuve : celle-ci n'en est
    # pas encore dispensée, comme le sont les autres le temps des migrations.
    op.execute("alter table roles_des_comptes no force row level security")
    op.execute(
        "insert into roles_des_comptes (tenant_id, id, compte_id, role, role_id)"
        " select tenant_id, id, id, role, role_id from comptes"
    )
    op.execute("alter table roles_des_comptes force row level security")
    tenir_le_journal("roles_des_comptes", nom="cle", element="compte_id", ignores=("cle",))
    # Emporte aussi la contrainte « un_seul_role », l'index et le lien de ces colonnes.
    op.drop_column("comptes", "role_id")
    op.drop_column("comptes", "role")


def downgrade() -> None:
    """Rend un seul rôle à chacun : administrateur s'il l'est, sinon le premier reçu.

    Une personne sans rôle devient « lecteur », le rôle qui permet le moins.
    """
    op.add_column("comptes", sa.Column("role", sa.Text))
    op.add_column("comptes", sa.Column("role_id", sa.Uuid))
    op.execute("""
        update comptes c set role = r.role, role_id = r.role_id
        from (
            select distinct on (tenant_id, compte_id) tenant_id, compte_id, role, role_id
            from roles_des_comptes
            order by tenant_id, compte_id, (role is not distinct from 'administrateur') desc, id
        ) r
        where r.tenant_id = c.tenant_id and r.compte_id = c.id
    """)
    op.execute("update comptes set role = 'lecteur' where num_nonnulls(role, role_id) = 0")
    op.drop_table("roles_des_comptes")
    op.create_foreign_key(
        "comptes_role", "comptes", "roles", ["tenant_id", "role_id"], ["tenant_id", "id"]
    )
    op.create_check_constraint("un_seul_role", "comptes", "num_nonnulls(role, role_id) = 1")
    op.create_index("comptes_du_role", "comptes", ["tenant_id", "role_id"])
