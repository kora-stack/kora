# Exemple

Exemple (`exemple`) est un projet de l'organisation Acme Industrie, construit sur le framework Kora Stack.

## Démarrer

Il faut Node.js 24, [pnpm](https://pnpm.io/fr/) et [uv](https://docs.astral.sh/uv/), qui installe lui-même Python 3.14. S'ils manquent, Kora propose de les télécharger dans son dossier, sans rien changer au système. Depuis le dossier du projet :

```bash
kora uv sync --project backend
kora pnpm --dir frontend install
kora dev
```

`kora dev` lance la base de données, l'API et les pages sur des ports libres, puis affiche l'adresse à ouvrir. Une modification du code est prise en compte sans relancer. Ctrl+C arrête tout.

Tant que personne n'est connecté, la page d'accueil montre l'état du front-end, de l'API et de la base, et les premiers pas. Elle n'existe que sous `kora dev` : l'application livrée ne la contient pas. Pour ne plus la voir, suivez le commentaire de `frontend/src/app/page.tsx`.

La première fois, `kora dev` affiche aussi le lien du premier compte : ouvrez-le pour choisir votre mot de passe et entrer. Relancé, il en donne un autre tant que personne n'est entré.

La base est un PostgreSQL à part, lancé avec Docker, ou avec le PostgreSQL installé sur le poste (16 ou plus récent). Il faut donc l'un des deux. Les données restent d'une fois à l'autre.

## Livrer

`kora build` contrôle le projet, lance ses tests, puis fabrique les paquets installables, `.deb` et `.exe`, dans `paquets/`. L'installation est décrite dans [docs/exploitation.md](docs/exploitation.md).

## Ce que contient le projet

- `backend/` : l'API, en Python avec FastAPI. Elle sert aussi les pages compilées.
- `frontend/` : les pages, en TypeScript avec Next.js.
- `contrats/` : la description OpenAPI de l'API, d'où viennent les types des deux côtés.
- `docs/` : la documentation.

La connexion des personnes est fournie : comptes, mot de passe, clés d'accès, double authentification et codes de secours. Leurs droits aussi : rôles, équipes, invitation et gestion des utilisateurs, sur `/utilisateurs/`, `/roles/` et `/equipes/`. L'intégration continue aussi, pour GitHub : `.github/workflows/ci.yml` contrôle chaque PR.

## Votre logo

Remplacez ces fichiers, en gardant leur nom :

- `frontend/src/app/favicon.ico` : l'icône de l'onglet ;
- `frontend/src/app/apple-icon.png` : celle de l'application installée sur un téléphone ou un ordinateur, 512 × 512 pixels ;
- `frontend/src/components/kora/GriotChargeur.tsx` : l'animation montrée pendant une attente.

## Organisation

- Nom : Acme Industrie
- Identifiant : `acme`
- Domaine par défaut : `acme.example`

## Stack

- Stack retenue : FastAPI + Next.js (`fastapi-next`)
- Raison du choix : Type de projet « IA, données, traitements » : FastAPI + Next.js donne accès à l'écosystème Python pour l'IA et les données.

La décision et les critères sacrifiés sont détaillés dans [docs/adr/0001-choix-de-la-stack.md](docs/adr/0001-choix-de-la-stack.md).

## Multi-tenant

Exemple est multi-tenant : l'application sert plusieurs clients, isolés les uns des autres dans PostgreSQL.

- Isolation : RLS sur base partagée (`rls`), soit une seule base partagée, une colonne `tenant_id` sur chaque table, des règles RLS avec FORCE et un rôle applicatif sans privilège.
- Résolution du client : Sous-domaine (`sous-domaine`) : chaque client a son sous-domaine, lu par le serveur frontal Caddy, puis l'application applique les règles RLS de ce client.
- Client par défaut : `defaut`.

La décision est détaillée dans [docs/adr/0002-multi-tenant.md](docs/adr/0002-multi-tenant.md).

## Documentation

Ce README est la seule porte d'entrée du projet ; le reste est dans `docs/`.

- [docs/architecture.md](docs/architecture.md) : monolithe modulaire, contrats, modules, stack et isolation des clients.
- [docs/exploitation.md](docs/exploitation.md) : installation et exploitation, à compléter au fil du projet.
- [docs/securite.md](docs/securite.md) : règles de sécurité, isolation des clients et droits.
- [docs/adr/](docs/adr/) : décisions d'architecture, une par fichier, à partir du modèle [docs/adr/0000-modele.md](docs/adr/0000-modele.md).
- [CHANGELOG.md](CHANGELOG.md) : journal des modifications.
- [AGENTS.md](AGENTS.md) : règles du projet pour les agents de code. `CLAUDE.md` l'importe, pour Claude Code. `.mcp.json` lui donne les outils de Kora.

## Configuration

Les variables d'environnement que vous pouvez régler sont listées dans `.env.example`, sans aucune valeur. Les valeurs réelles vont dans un fichier `.env`, que `.gitignore` écarte du dépôt : aucun secret n'est versionné.

## Commandes

`kora verifier` lance tous les contrôles et tous les tests, et dit quoi corriger. Lancez-le avant de demander une relecture. Pour un seul contrôle :

| Vérification | API, dans `backend/` | Pages, dans `frontend/` |
| --- | --- | --- |
| Tests | `kora test`, depuis la racine | `pnpm test` |
| Typage | `uv run pyright` | `pnpm typecheck` |
| Règles de code | `uv run ruff check .` | `pnpm lint` |
| Mise en forme | `uv run ruff format .` | `pnpm format` |

Si uv ou pnpm est inconnu dans votre terminal, écrivez `kora uv` et `kora pnpm`.

`kora module add` crée un module complet : il demande son nom et ses champs, puis écrit son contrat, sa table, son API, ses droits, sa page, ses tests et sa documentation, dans `docs/modules/`. `kora module champ` lui ajoute un champ ensuite, sans réécrire votre code.

Après avoir modifié un contrat, ou retiré un module, `kora gen` refait les types des deux côtés et la liste des modules. `kora gen --verifier` dit seulement s'il faut le lancer.

`kora test --navigateur` suit les parcours de chaque module dans un vrai navigateur, sur une base jetable.

Un autre parcours, celui des pages de départ, se lance pendant que l'application tourne, avec l'adresse qu'elle affiche : `KORA_URL=http://127.0.0.1:8080 pnpm e2e`. La première fois, `pnpm exec playwright install chromium` installe le navigateur. Le parcours d'un compte ne se joue que si `KORA_LIEN` donne le lien affiché par `kora dev`, car ce lien ne sert qu'une fois ; ajoutez alors `KORA_DEV=1`. Celui d'une panne de la base se joue à part, sur une application installée : son début, dans `e2e/secours.spec.ts`, dit quelles commandes lui donner.

`kora doctor` contrôle en quelques secondes le poste, le projet et sa sécurité, quand quelque chose ne marche pas. Il ne lance pas les tests.

`kora ai sync` remet les fichiers des assistants IA qui manquent, comme `AGENTS.md` ou `.mcp.json`, sans rien remplacer. `kora ai init --pour gemini` relie aussi Gemini.
