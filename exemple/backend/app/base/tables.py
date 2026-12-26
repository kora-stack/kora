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

COMPTE = "kora.compte"
"""Réglage PostgreSQL qui porte la personne pour qui la transaction agit. Voir
« app.base.connexion.agir_pour »."""

COMPTE_COURANT = f"nullif(current_setting('{COMPTE}', true), '')::uuid"
"""Compte de cette personne, en SQL. Vaut NULL quand l'application agit seule."""

MIGRATION = "kora.migration"
"""Réglage PostgreSQL qui dit que la transaction est une migration. app/migrations/env.py le
pose."""

# La base ne croit pas la requête : ce qu'elle dit de l'auteur ou de la date est remplacé.
#
# Une migration qui corrige des données n'est pas le geste d'une personne : la fiche garde
# l'auteur et la date qu'elle avait.
#
# « clock_timestamp » et non « now » : l'heure du geste. « now » est celle du début de la
# transaction, qui peut avoir commencé avant l'ajout de ce qu'elle modifie.
_SUIVRE = f"""
create or replace function public.kora_suivre() returns trigger
language plpgsql set search_path = ''
as $$
begin
    if current_setting('{MIGRATION}', true) = 'oui' then
        return new;
    end if;
    if tg_op = 'INSERT' then
        new.ajoute_le := clock_timestamp();
        new.ajoute_par := {COMPTE_COURANT};
        new.modifie_le := null;
        new.modifie_par := null;
    else
        new.ajoute_le := old.ajoute_le;
        new.ajoute_par := old.ajoute_par;
        new.modifie_le := clock_timestamp();
        new.modifie_par := {COMPTE_COURANT};
    end if;
    return new;
end
$$
"""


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


def suivre_les_changements(table: str) -> None:
    """Fait écrire par PostgreSQL qui ajoute et qui modifie chaque ligne, et quand.

    À appeler dans une migration, après « creer_table_du_client », ou plus tard pour une
    table qui existe déjà. Ses anciennes lignes restent sans auteur ni date : personne ne
    les a notés.

    La table reçoit « ajoute_le », « ajoute_par », « modifie_le » et « modifie_par ». Le
    modèle les déclare en héritant de « app.base.modeles.Suivie ». Aucune requête n'a à les
    remplir, ni ne peut les changer.

    Args:
        table: Nom de la table, qui a été créée par « creer_table_du_client ».

    Example:
        Une migration pour un module créé avant le suivi::

            def upgrade() -> None:
                suivre_les_changements("factures")


            def downgrade() -> None:
                ne_plus_suivre("factures")
    """
    for geste in ("ajoute", "modifie"):
        op.add_column(table, sa.Column(f"{geste}_le", sa.DateTime(timezone=True)))
        op.add_column(table, sa.Column(f"{geste}_par", sa.Uuid))
        # Avec le client : l'auteur ne peut pas être un compte d'une autre entreprise.
        op.create_foreign_key(
            None, table, "comptes", ["tenant_id", f"{geste}_par"], ["tenant_id", "id"]
        )
    # Créée ici et non par une migration du socle : un projet déjà créé a donné les numéros
    # suivants à ses modules.
    op.execute(_SUIVRE)
    op.execute(
        f"create trigger kora_suivre before insert or update on {citer(table)} "
        "for each row execute function public.kora_suivre()"
    )


def ne_plus_suivre(table: str) -> None:
    """Défait « suivre_les_changements » : la table oublie les auteurs et les dates.

    À appeler dans « downgrade ». Inutile si la même migration retire la table.

    Args:
        table: Nom de la table.
    """
    op.execute(f"drop trigger kora_suivre on {citer(table)}")
    for colonne in ("modifie_par", "modifie_le", "ajoute_par", "ajoute_le"):
        op.drop_column(table, colonne)


def citer(nom: str) -> str:
    """Met un nom de table entre guillemets, pour l'écrire dans un ordre SQL.

    Args:
        nom: Nom de la table, tel quel.

    Returns:
        Le nom, que ses caractères ne peuvent plus faire sortir des guillemets.
    """
    return '"' + nom.replace('"', '""') + '"'
