# ADR 0001 : choix de la stack

- Statut : accepté
- Date : 2026-12-25

## Contexte

Exemple est un projet de l'organisation Acme Industrie, construit sur le framework Kora Stack. Un projet Kora Stack utilise une seule stack, retenue à sa création d'après le type de projet et ses critères : charge attendue, temps réel, IA, protection du code source. PostgreSQL, les contrats OpenAPI, les règles de sécurité et le découpage en modules sont les mêmes quelle que soit la stack.

## Décision

La stack du projet est FastAPI + Next.js (`fastapi-next`) : une API en Python avec FastAPI et une interface web en TypeScript avec Next.js.

Raison du choix : Type de projet « IA, données, traitements » : FastAPI + Next.js donne accès à l'écosystème Python pour l'IA et les données.

## Critères sacrifiés

Aucun critère n'a été sacrifié par ce choix.

## Conséquences

- Le typage est strict des deux côtés : pyright en mode strict pour Python, TypeScript en mode strict pour l'interface web.
- Les types Python et TypeScript sont générés depuis les contrats OpenAPI des modules.
- Les pages sont livrées en fichiers statiques, servis par FastAPI : pas de Node.js sur le serveur, et toute logique serveur est dans l'API.
- Changer de stack revient à réécrire le code de l'application : une telle décision se prend par un nouvel ADR, qui remplace celui-ci.
