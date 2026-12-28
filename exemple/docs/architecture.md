# Exemple : architecture

Ce document décrit l'architecture retenue à la création du projet. Chaque décision est tracée dans [adr/](adr/).

## Monolithe modulaire

- Un seul déploiement, découpé en modules isolés.
- Un module correspond à un contexte métier (DDD) et s'organise en ports et adaptateurs : le métier ne dépend ni de la base ni des services externes.
- Un module n'en appelle un autre que par ce que celui-ci déclare public. Les événements entre modules sont à venir.
- Un module doit pouvoir sortir en service séparé sans réécriture.

## Contrat d'abord

- Chaque module décrit son API dans un contrat OpenAPI.
- Les types Python (`backend/app/contrats/`) et TypeScript (`frontend/src/contrats/`) sont générés depuis ce contrat : le typage est fort de bout en bout.
- Aucune forme d'API ne s'invente hors du contrat.
- `kora gen` refait les types après une modification ; un test échoue si c'est oublié.

## Modules

À sa création, le projet ne contient aucun module métier, seulement les comptes et les rôles. `kora module add` en crée un, complet : contrat OpenAPI, table, API, droits, page, tests et documentation. Il marche tout de suite, et `docs/modules/<nom>.md` dit où changer quoi. Le code créé appartient au projet : kora n'y revient jamais.

| Dossier d'un module | Contenu |
| --- | --- |
| `backend/app/modules/<nom>/` | L'API. `__init__.py` donne `MODULE` (`backend/app/module.py`) : le titre, les droits et les routes. |
| `frontend/src/modules/<nom>/` | Les pages. `menu.ts` donne `MENU` (`frontend/src/lib/menu.ts`) : l'adresse, le titre et le droit de la page. `tuile.ts` donne `TUILE` (`frontend/src/lib/tuile.ts`) : ce que l'accueil en montre. `aide.ts` donne `AIDE` (`frontend/src/lib/aide.ts`) : ce que la page « Aide » en dit. Ce que Ctrl+K en trouve est dans `backend/app/modules/<nom>/__init__.py`, à `recherche`. |

`kora gen` inscrit chaque module dans `backend/app/modules/registre.py`, `frontend/src/modules/registre.ts` et `frontend/src/modules/registre-aide.ts`, que l'application lit. Ces fichiers ne se modifient pas à la main.

Quatre règles gardent les modules séparés. `kora test` et `pnpm lint` échouent si l'une n'est pas suivie :

1. Un module n'appelle un autre que par son fichier `public.py`. Ses pages demandent les données d'un autre à l'API.
2. Deux modules ne s'appellent pas l'un l'autre, même en passant par un troisième.
3. Le socle (`base`, `comptes`, `droits`…) n'appelle aucun module.
4. Un fichier `metier.py` ne connaît ni la base ni le web : ses règles se testent seules.

Un module peut aussi réagir à ce qui arrive dans un autre : il s'abonne à ses annonces par l'argument `abonnements` de `Module` (`backend/app/base/evenements.py`). Celui qui est écouté ne le sait pas. Tout se fait dans la même transaction.

Ce qui est long ou revient à heure fixe est un travail de fond, donné par l'argument `travaux` de `Module` (`backend/app/travaux/travail.py`). La file est dans PostgreSQL, et la page « Travaux » montre ce qui attend ou échoue.

Retirer un module : retirer d'abord les liens des modules qui le désignent (leur champ, et sa colonne par une migration), puis supprimer ses deux dossiers, ses pages dans `frontend/src/app/`, ses tests des deux côtés, son contrat et sa documentation, lancer `kora gen`, puis écrire une migration qui retire sa table, par `op.drop_table("<table>")`, précédé de `op.drop_table("fichiers_de_<table>")` s'il reçoit des fichiers et de la même ligne pour chaque table de ses lignes s'il en a (`billets`) : écrit ainsi, `kora module add` sait que le nom est de nouveau libre. Celle qui l'a créée reste.

Deux branches qui ajoutent chacune un module donnent deux migrations du même numéro. Après la fusion, lancez `kora doctor --fix` : il demande laquelle est déjà livrée, change le numéro de l'autre, puis refait les deux registres, même si git y a laissé un conflit. Un développeur qui avait déjà la migration renumérotée efface ensuite sa base de développement (`docs/exploitation.md`).

## Stack

- Stack : FastAPI + Next.js (`fastapi-next`), soit une API en Python avec FastAPI et une interface web en TypeScript avec Next.js.
- Base de données : PostgreSQL, seul moteur de base de données du projet, avec SQLAlchemy et des migrations Alembic.
- Typage strict : pyright en mode strict pour Python, TypeScript en mode strict pour l'interface web.
- Raison du choix : Type de projet « IA, données, traitements » : FastAPI + Next.js donne accès à l'écosystème Python pour l'IA et les données.

La décision est détaillée dans [adr/0001-choix-de-la-stack.md](adr/0001-choix-de-la-stack.md).

## API et pages

- Les pages sont compilées en fichiers statiques, que FastAPI sert à côté de l'API : un seul processus, et pas de Node.js sur le serveur.
- Toute l'API est sous `/api/`. Ses erreurs suivent la RFC 9457, dans la forme décrite par `contrats/commun.yaml`.
- En développement, Next.js sert les pages et relaie `/api/` vers FastAPI.

## Données

- `backend/app/base/` ouvre la base et donne à chaque route une session où seules les données du client de la demande existent.
- `backend/app/migrations/` contient les migrations. Elles s'appliquent toutes ou pas du tout, avec un compte que l'application n'a pas.
- Une table métier se crée avec `creer_table_du_client`, qui ajoute `tenant_id` et la règle de séparation. Ce contrôle est refait à la fin de chaque migration et à chaque démarrage.
- L'application démarre même si PostgreSQL manque. Les routes qui ont besoin de données répondent alors 503, et tout reprend seul.

## Multi-tenant

Exemple est multi-tenant : l'application sert plusieurs clients, isolés les uns des autres dans PostgreSQL.

- Isolation : RLS sur base partagée (`rls`), soit une seule base partagée, une colonne `tenant_id` sur chaque table, des règles RLS avec FORCE et un rôle applicatif sans privilège.
- Résolution du client : Sous-domaine (`sous-domaine`) : chaque client a son sous-domaine, lu par le serveur frontal Caddy, puis l'application applique les règles RLS de ce client.
- Client par défaut : `defaut`.
- `tenant_id` est présent partout, et aucune requête ne s'écrit sans filtre de tenant.
- L'application refuse de démarrer si l'isolation n'est pas en place.
- Les fichiers, les canaux temps réel et les politiques de droits sont rangés ou préfixés par tenant.

La décision est détaillée dans [adr/0002-multi-tenant.md](adr/0002-multi-tenant.md).

## Organisation des fichiers

- `README.md` est la seule porte d'entrée du projet.
- `backend/` porte l'API, `frontend/` les pages, `contrats/` leur contrat OpenAPI.
- `docs/` porte la documentation : ce document, [exploitation.md](exploitation.md), [securite.md](securite.md) et les décisions de [adr/](adr/).
- La racine reste propre : hors de `README.md` et `CHANGELOG.md`, elle ne reçoit que des fichiers d'outillage.
