# ADR 0002 : multi-tenant

- Statut : accepté
- Date : 2026-12-25

## Contexte

Une application Kora Stack décide une fois, à sa création, si elle sert un seul client ou plusieurs. Dans les deux cas, PostgreSQL est le seul moteur de base de données et chaque donnée porte un `tenant_id` : l'isolation des clients se fait dans PostgreSQL même.

## Décision

Exemple est multi-tenant : l'application sert plusieurs clients.

- Isolation : RLS sur base partagée (`rls`), soit une seule base partagée, une colonne `tenant_id` sur chaque table, des règles RLS avec FORCE et un rôle applicatif sans privilège. Ce mode convient à beaucoup de petits clients.
- Résolution du client : Sous-domaine (`sous-domaine`) : chaque client a son sous-domaine, lu par le serveur frontal Caddy, puis l'application applique les règles RLS de ce client.
- Client par défaut : `defaut`.

## Conséquences

- `tenant_id` est présent partout, et aucune requête ne s'écrit sans filtre de tenant.
- L'application refuse de démarrer si l'isolation n'est pas en place.
- Les fichiers, les canaux temps réel et les politiques de droits sont rangés ou préfixés par tenant.
- Chaque module teste qu'un client ne voit jamais les données d'un autre.
- Chaque client demande un sous-domaine : un enregistrement DNS joker, ou un enregistrement par client, est à prévoir à l'installation.
- Changer d'isolation ou de résolution se décide par un nouvel ADR, qui remplace celui-ci.
