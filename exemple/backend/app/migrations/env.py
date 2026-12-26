"""Déroulement des migrations, appelé par Alembic.

« app/base/migrer.py » donne la connexion, dans une transaction déjà ouverte :
si une migration échoue, rien n'a changé.
"""

from alembic import context
from sqlalchemy import Connection, text

from app.base import isolation
from app.base.tables import MIGRATION, citer

# Une seule migration à la fois sur une base. Le nombre est quelconque.
VERROU = 7_305_811


def _regler_force(connexion: Connection, active: bool) -> None:
    """Impose la règle de séparation au propriétaire des tables, ou l'en dispense.

    Args:
        connexion: Connexion du compte propriétaire.
        active: Faux pour l'en dispenser le temps des migrations.
    """
    tables = connexion.execute(
        text("""select n.nspname as schema, c.relname as nom from pg_class c
                join pg_namespace n on n.oid = c.relnamespace
                where c.relrowsecurity and c.relkind in ('r', 'p') and n.nspname = 'public'""")
    )
    for table in tables.all():
        mot = "force" if active else "no force"
        connexion.execute(text(f"alter table {citer(table.nom)} {mot} row level security"))


def _derouler(connexion: Connection) -> None:
    """Applique les migrations demandées, puis contrôle la séparation des clients.

    Args:
        connexion: Connexion du compte propriétaire, dans une transaction.

    Raises:
        IsolationIncompleteError: Une migration laisse une table mal séparée.
    """
    connexion.execute(text("select pg_advisory_xact_lock(:v)"), {"v": VERROU})
    # Hors de portée de l'application : ses droits ne portent que sur « public ».
    connexion.execute(text("create schema if not exists kora"))
    context.configure(connection=connexion, version_table_schema="kora")
    # Sous FORCE, le propriétaire ne voit aucune ligne : corriger des données n'en
    # toucherait aucune, et une clé étrangère non respectée passerait inaperçue.
    _regler_force(connexion, active=False)
    # Une correction de données ne passe pas pour le geste d'une personne.
    connexion.execute(text("select set_config(:r, 'oui', true)"), {"r": MIGRATION})
    context.run_migrations()
    _regler_force(connexion, active=True)
    isolation.exiger(isolation.manques_des_tables(connexion))


_derouler(context.config.attributes["connexion"])
