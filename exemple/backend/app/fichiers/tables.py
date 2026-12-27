"""Table qui dit quels fichiers sont joints à quel élément d'un module, à créer dans une migration.

Example:
    La migration des factures, dont le contrat signé ne se montre pas à tous ::

        creer_les_fichiers("factures")
        reserver_les_fichiers("factures", "contrat", droit="factures.contrat")

    Leur « depot.py » ::

        class FichierDeFacture(Joint, Modele):
            __tablename__ = "fichiers_de_factures"
"""

from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Mapped

from app.base.audit import cacher_le_nom_selon, tenir_le_journal
from app.base.modeles import DuClient
from app.base.tables import (
    CHEMIN,
    COMPTE_COURANT,
    LIMITES,
    RESERVE,
    citer,
    creer_table_du_client,
    texte_sql,
)

PREFIXE = "fichiers_de_"
"""Début du nom de la table des fichiers d'un module."""

# Contrairement à « kora_reserver », rien n'est corrigé en silence : « joindre » ne touche aux
# fichiers d'un champ que si la saisie le demande.
_RESERVER = f"""
create or replace function public.kora_reserver_les_fichiers() returns trigger
language plpgsql {CHEMIN}
as $$
declare
    droits jsonb := nullif(current_setting('{LIMITES}', true), '')::jsonb;
begin
    -- L'élément s'efface pour de bon, et ses liens avec lui : ce n'est pas retirer un fichier. Un
    -- ordre donné directement à cette table est toujours à la profondeur 1.
    if tg_op = 'DELETE' and pg_trigger_depth() > 1 then
        return old;
    end if;
    if {COMPTE_COURANT} is not null
        and tg_argv[1] in (old.champ, new.champ)
        and droits ->> tg_argv[0] is distinct from 'toutes'
        and droits ->> '*' is distinct from 'toutes'
    then
        raise exception 'champ réservé' using errcode = '{RESERVE}', detail = tg_argv[1];
    end if;
    return coalesce(new, old);
end
$$
"""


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
    nom = PREFIXE + table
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
    # Sauf ceux d'un champ personnel : « ordonnance de Fatou.pdf » en dit déjà trop.
    cacher_le_nom_selon(nom, "champ", de=table)


def reserver_les_fichiers(table: str, champ: str, *, droit: str) -> None:
    """Réserve les fichiers d'un champ à qui a un droit, comme le contrat signé d'un bail.

    À appeler dans une migration, après « creer_les_fichiers ». Sans ce droit, personne n'en ajoute
    ni n'en retire, même par une route qui l'oublierait : l'API répond 422 sur ce champ. Supprimer
    l'élément entier reste permis à qui en a le droit.

    Cette fonction protège l'écriture. Pour la lecture, le contrat porte « x-droit » sur ce champ,
    et la route qui rend le fichier demande ce droit. Le module déclare enfin le droit, avec
    « champ ».

    Args:
        table: Nom de la table du module, comme « baux ».
        champ: Nom du champ, comme « contrat ».
        droit: Droit de voir et de changer ces fichiers.
    """
    op.execute(_RESERVER)
    arguments = f"{texte_sql(droit)}, {texte_sql(champ)}"
    op.execute(
        f"create trigger {citer(f'kora_reserver_{champ}')} "
        f"before insert or update or delete on {citer(PREFIXE + table)} for each row "
        f"execute function public.kora_reserver_les_fichiers({arguments})"
    )


def ne_plus_reserver_les_fichiers(table: str, champ: str) -> None:
    """Défait « reserver_les_fichiers ». Inutile si la même migration retire la table des fichiers.

    Args:
        table: Nom de la table du module.
        champ: Nom du champ.
    """
    op.execute(f"drop trigger {citer(f'kora_reserver_{champ}')} on {citer(PREFIXE + table)}")


def oublier_les_fichiers(table: str, champ: str) -> None:
    """Détache tous les fichiers d'un champ, chez tous les clients.

    À appeler dans « downgrade », pour un champ dont la table sert encore à un autre. Les fichiers
    eux-mêmes s'effacent au ménage suivant (app/fichiers/menage.py).

    Args:
        table: Nom de la table du module.
        champ: Nom du champ.
    """
    nom = citer(PREFIXE + table)
    # La règle de séparation cacherait toutes les lignes : une migration n'agit pour aucun client.
    op.execute(f"alter table {nom} no force row level security")
    op.execute(f"delete from {nom} where champ = {texte_sql(champ)}")  # noqa: S608
    op.execute(f"alter table {nom} force row level security")
