<!-- version : 0.1.0-canary.20261231.811 -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-complet-fond-sombre.svg">
    <img src="brand/logo-complet.svg" alt="Kora Stack : le griot joue d'une kora en forme de K" width="420">
  </picture>
</p>

# Kora Stack

Kora Stack crée une application web complète, la teste, puis la livre en un seul fichier à installer : un `.deb` pour Linux, un `.exe` pour Windows Server. Votre client n'a rien d'autre à installer, sauf PostgreSQL, que l'installation lui propose.

L'application créée réunit une API FastAPI, des pages Next.js et une base PostgreSQL où les données de chaque client sont séparées. Les comptes, les rôles et les droits sont déjà là.

> **Version d'essai.** Cette version, dite « canary », sert à découvrir Kora Stack. Elle peut contenir des défauts et changer sans prévenir. Elle est fournie sans garantie, et nous déconseillons de l'utiliser en production.

## Ce que Kora Stack fait à votre place

Certaines tâches sont toujours remises à plus tard : le rapport, la documentation, les tests. Kora Stack s'en charge, dès cette version d'essai.

### Un rapport avec chaque version

Une école demande une preuve avant d'accepter la version 1.4.0 de son application. Une commande l'écrit :

```bash
kora report --version 1.4.0
```

<img src="brand/rapport.png" alt="Le haut d'un rapport : « Cette version peut être livrée. Des avertissements restent à lire. », 4327 tests réussis, 15 scénarios du métier tenus sur 15, 98 % du code de l'API parcouru." width="720">

- **Votre client peut le lire :** ce qui change, ce que l'application promet, en phrases françaises, et les tests qui le montrent.
- **Il ne cache rien.** Un test échoue ? Il écrit que la version n'est pas prête. Un contrôle n'a pas pu se faire ? Il le dit aussi.
- **Il peut se faire tout seul.** Sur GitHub, posez l'étiquette de la version : le rapport est joint au résultat.

### Une documentation qui naît avec le code

- **Pour votre équipe :** chaque module créé arrive avec sa page, qui dit quel fichier changer pour quoi. Ajoutez un champ avec `kora module champ`, et elle le reçoit aussi.
- **Pour vos utilisateurs :** l'application a déjà sa page « Aide », qui explique chaque module et chaque champ.
- **Pour qui reprend le projet :** `kora carte` dessine les modules, les droits et les tables, à partir du code du moment.

Ce que vous changez à la main dans le code, vous l'écrivez encore vous-même.

### Et le reste

| La corvée | Ce que fait Kora Stack |
| --- | --- |
| Écrire les premiers tests | Chaque module créé arrive avec les siens |
| Comprendre une panne chez un client | L'écran donne une référence. Elle mène au fichier et à la ligne |
| Surveiller les failles après la livraison | Chaque lundi, dans votre dépôt GitHub privé, une fiche dit quoi corriger, avec la commande |
| Sauvegarder | Chaque nuit, dans un fichier chiffré, que le serveur essaie de remettre une fois par semaine |
| Savoir qui valide quoi | Un garage fait accepter une grosse réparation par la comptable : quelques lignes dans un fichier |
| Guider un assistant de code | Le projet arrive avec ses règles, et `kora mcp` lui donne les outils de Kora Stack |

## Comment Kora Stack est vérifié

Une version n'est publiée que si **tous ses tests réussissent**. Celle-ci en a **5 091** :

| Partie | Tests |
| --- | --- |
| La commande `kora`, et l'installation chez le client | 2 775 |
| Le serveur des applications créées | 1 752 |
| Les pages des applications créées | 564 |

Votre application reçoit ses propres tests avec chaque module que vous ajoutez, et `kora test` les lance tous.

Voici ce que ces tests vérifient, entre autres :

- **Chaque client ne voit que ses données.** PostgreSQL les sépare lui-même, et l'application refuse de démarrer si cette séparation n'est pas en place.
- **Rien n'est ouvert par oubli.** Chaque adresse de l'API dit qui peut s'en servir ; s'il en manque une, l'application ne démarre pas.
- **L'application est attaquée exprès.** Les tests essaient d'entrer sans compte, avec une session inventée, sans le droit demandé, ou avec des valeurs piégées.
- **Le journal garde la trace de chaque changement.** Une ligne retouchée à la main dans la base se voit.
- **Pas de mot de passe d'usine.** L'application refuse de démarrer avec un secret facile à deviner.

Avant chaque publication, une vraie application est aussi créée, ouverte dans un navigateur, livrée en `.deb` et installée sur un Linux vide. Sous Windows Server, les essais se font à la main, et pas à chaque publication.

Ces tests réduisent les risques, sans les supprimer. Aucune société extérieure n'a encore contrôlé la sécurité de Kora Stack.

## Télécharger

Version `0.1.0-canary.20261231.811`, pour les machines Intel et AMD 64 bits :

| Système | Fichier |
| --- | --- |
| Linux | [kora-0.1.0-canary.20261231.811-linux-amd64.tar.gz](https://github.com/kora-stack/kora/releases/download/v0.1.0-canary.20261231.811/kora-0.1.0-canary.20261231.811-linux-amd64.tar.gz) |
| Windows | [kora-0.1.0-canary.20261231.811-windows-amd64.zip](https://github.com/kora-stack/kora/releases/download/v0.1.0-canary.20261231.811/kora-0.1.0-canary.20261231.811-windows-amd64.zip) |
| Sommes de contrôle | [SHA256SUMS](https://github.com/kora-stack/kora/releases/download/v0.1.0-canary.20261231.811/SHA256SUMS) |

Dans la page d'une version, ne prenez pas « Source code », que GitHub ajoute : ce fichier ne contient pas le programme.

Ce qui change est dans le [journal des changements](CHANGELOG.md). Les versions précédentes sont dans [Releases](https://github.com/kora-stack/kora/releases).

## Installer sous Linux

Ces commandes téléchargent les deux fichiers, les contrôlent et installent `kora` dans votre dossier personnel. Elles s'arrêtent à la première erreur :

```bash
curl -fLO https://github.com/kora-stack/kora/releases/download/v0.1.0-canary.20261231.811/kora-0.1.0-canary.20261231.811-linux-amd64.tar.gz &&
curl -fL -o SHA256SUMS https://github.com/kora-stack/kora/releases/download/v0.1.0-canary.20261231.811/SHA256SUMS &&
sha256sum --check --ignore-missing SHA256SUMS &&
mkdir -p ~/.local/share &&
tar -xzf kora-0.1.0-canary.20261231.811-linux-amd64.tar.gz -C ~/.local/share &&
export PATH="$HOME/.local/share/kora:$PATH" &&
kora version
```

`sha256sum` doit répondre « Réussi » ou « OK ». Pour garder `kora` dans vos prochains terminaux, ajoutez la ligne `export`, sans `&&`, à la fin de `~/.bashrc`. Ensuite, `kora update` installe les nouvelles versions.

## Installer sous Windows

Dans PowerShell, depuis le dossier où vous avez téléchargé l'archive et `SHA256SUMS` :

```powershell
Get-FileHash kora-0.1.0-canary.20261231.811-windows-amd64.zip
Get-Content SHA256SUMS
Expand-Archive kora-0.1.0-canary.20261231.811-windows-amd64.zip "$env:LocalAppData\Programs"
$ancien = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$env:LocalAppData\Programs\kora;$ancien", "User")
```

La somme affichée par la première commande doit être celle du fichier `.zip` dans `SHA256SUMS`, sans tenir compte des majuscules. Ouvrez ensuite un nouveau terminal : `kora version` doit répondre.

Si Windows affiche « éditeur inconnu », c'est que ces programmes n'ont pas de certificat de signature payant. Contrôlez la somme. Si elle est juste, le fichier est bien celui que nous avons publié. Ne désactivez aucune protection de Windows.

## Commencer

Il faut aussi [git](https://git-scm.com/downloads), et [Docker](https://docs.docker.com/get-started/get-docker/) ou [PostgreSQL](https://www.postgresql.org/download/) 16 au moins. S'il manque Node.js, pnpm ou uv, Kora Stack propose de les télécharger.

```bash
kora playground
```

Cette commande lance une application d'essai, puis l'efface quand vous l'arrêtez. Ensuite, `kora docs` ouvre le manuel dans votre navigateur, sans connexion à Internet.

Gardez les fichiers du dossier `kora` ensemble : `kora build` s'en sert pour fabriquer vos paquets.

## Lire le code d'une application

Le dossier [exemple](exemple) contient une application telle que `kora new` la crée. Vous pouvez lire son code avant d'installer quoi que ce soit : l'API dans [exemple/backend](exemple/backend), les pages dans [exemple/frontend](exemple/frontend).

Pour créer la vôtre, ne copiez pas ce dossier : lancez `kora new`, qui y met votre nom et vos réponses.

## Aide

- Un défaut ou une question : [ouvrez une « issue »](https://github.com/kora-stack/kora/issues/new/choose).
- Une faille de sécurité : ne l'écrivez pas dans une « issue ». Suivez [SECURITY.md](SECURITY.md).

## Licence

L'outil est gratuit, et le code de vos applications est à vous.

| Quoi | Licence | Ce que vous pouvez faire |
| --- | --- | --- |
| L'application que vous créez avec `kora` | La vôtre | Tout : la modifier, la vendre, la livrer à vos clients, sans nous citer |
| Le dossier [exemple](exemple) | [MIT](exemple/LICENCE) | Le lire, le copier, le modifier, le vendre, en gardant sa licence |
| Les programmes `kora` et `kora-wrapper` | [Licence d'essai](LICENCE) | Les utiliser gratuitement et livrer `kora-wrapper` avec vos applications, mais pas les modifier ni les revendre |

Le nom, le logo et le griot de Kora Stack restent réservés, même dans l'exemple. Les éléments d'autres auteurs gardent leur licence ; celles des composants de `kora` sont dans chaque archive.

Le code source de `kora` et de `kora-wrapper` n'est pas dans ce dépôt.
