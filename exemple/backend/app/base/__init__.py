"""Base de données : PostgreSQL, où chaque client ne voit que ses lignes.

Une application sert plusieurs clients avec les mêmes tables. Chaque ligne porte
l'identifiant de son client, « tenant_id », et PostgreSQL n'en montre que celles
du client choisi pour la transaction. Un filtre oublié dans le code ne montre
donc rien de trop.

- « connexion » ouvre la base et donne les sessions ;
- « client » trouve le client d'une demande, et sert aux routes ;
- « modeles » décrit les tables pour le code ;
- « tables » les crée, dans une migration ;
- « isolation » vérifie que la séparation est en place ;
- « migrer » applique les migrations : « python -m app.base ».

Example:
    Lire les factures du client de la demande, sans écrire aucun filtre::

        @routeur.get("/api/factures", operation_id="listerFactures")
        async def lister(session: SessionDuClient) -> list[Facture]:
            return list(await session.scalars(select(Facture)))
"""

import logging

# Alembic annonce chacune de ses extensions dès qu'on l'importe. Ces lignes, sans
# intérêt ici, couvriraient celles de l'application. Ses avertissements restent.
logging.getLogger("alembic").setLevel(logging.WARNING)
