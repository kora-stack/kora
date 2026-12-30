# Exemple : sécurité

Ce document fixe les règles de sécurité du projet. Elles s'imposent à tout ce qui s'écrit, et la revue de code les vérifie. L'application de départ sépare les clients dans sa base, demande une connexion et n'ouvre à chacun que ce que son rôle permet.

## Secrets et configuration

- Aucun secret dans le code ni dans le dépôt. La configuration vit hors du code.
- `.env.example` liste les variables que vous pouvez régler, sans aucune valeur. Les fichiers `.env` sont écartés du dépôt par `.gitignore`.
- L'application refuse de démarrer avec un secret par défaut.

## Isolation des clients

Exemple est multi-tenant. Isolation retenue : RLS sur base partagée (`rls`).

- Une seule base partagée ; chaque table porte une colonne `tenant_id`.
- Chaque table a ses règles RLS avec FORCE : elles s'appliquent aussi au propriétaire de la table.
- L'application se connecte avec un rôle applicatif sans privilège : ni superutilisateur, ni attribut `BYPASSRLS`, qui contourneraient ces règles.
- `tenant_id` est présent partout, et aucune requête ne s'écrit sans filtre de tenant.
- L'application refuse de démarrer si l'isolation n'est pas en place.
- Les fichiers, les canaux temps réel et les politiques de droits sont rangés ou préfixés par tenant.
- Chaque module teste qu'un client ne voit jamais les données, les fichiers ni les canaux temps réel d'un autre.

Résolution du client : Sous-domaine (`sous-domaine`) : chaque client a son sous-domaine, lu par le serveur frontal Caddy, puis l'application applique les règles RLS de ce client. Le sous-domaine désigne le client, il ne donne aucun droit : les droits viennent de l'utilisateur authentifié et des politiques de ce client.

Client par défaut : `defaut`.

La décision est détaillée dans [adr/0002-multi-tenant.md](adr/0002-multi-tenant.md).

## Comptes et connexion

- Un compte appartient à un seul client. Personne ne crée le sien : on entre par un lien, qui sert une fois, pendant 24 heures.
- Mot de passe de 12 caractères au moins, refusé s'il est courant ou trop proche de l'adresse e-mail. Seule son empreinte est gardée (Argon2id).
- Double authentification par un code du téléphone, avec dix codes de secours. Un rôle qui contient un droit sensible, comme celui d'administrateur, ne permet rien sans elle ; les autres personnes l'activent si elles le veulent. Sous `kora dev`, elle n'est pas exigée.
- Une clé d'accès (WebAuthn, `backend/app/comptes/cles.py`) remplace le mot de passe et le code, à la connexion comme pour un geste sensible. L'appareil doit avoir vérifié la personne, par une empreinte, un visage ou un code. La base n'a que la moitié publique de la clé, qui ne vaut que pour le nom du serveur où elle a été créée. Un défi dure cinq minutes, et une même réponse ne connecte qu'une fois. Activer la double authentification retire les clés déjà créées, qu'un mot de passe volé suffisait à ajouter. Une clé ne dispense pas un rôle sensible d'activer la double authentification.
- Les essais ratés font attendre de plus en plus longtemps, jusqu'à 15 minutes. Après 100 échecs de suite, le compte est bloqué jusqu'à un nouveau lien. La réponse ne dit jamais si le compte existe.
- « Mot de passe oublié ? » envoie un lien par e-mail, si une boîte d'envoi et un domaine sont réglés. La réponse est la même pour une adresse sans compte, et trois liens par heure et dix par jour partent au plus. L'ancien mot de passe sert jusqu'à l'emploi du lien, la double authentification reste demandée, et un compte bloqué ne se rouvre qu'à ce moment. La messagerie d'une personne sans double authentification ouvre donc son compte : exigez-la pour les rôles qui comptent.
- Une demande de plus de 1 Mio est refusée. Seuls un fichier joint (20 Mio au plus) et un fichier Excel à importer (5 Mio) dépassent cette limite.
- La session est dans un cookie que les scripts de la page ne peuvent pas lire. Chacun voit ses sessions ouvertes sur `/compte/` et peut les fermer. Changer de mot de passe ferme les autres, et éteint les liens qui n'ont pas servi. Les clés d'accès restent : chacun les voit et les retire sur la même page.
- Une demande venue d'un autre site est refusée (CSRF), et la politique de sécurité des pages (CSP) refuse tout script qui ne vient pas de l'application.
- Toute route dit qui peut s'en servir : `droit("…")`, `connecte()` ou `publique()`. L'application refuse de démarrer s'il en manque une.

Sans domaine, donc en HTTP, un mot de passe passe en clair sur le réseau : la page de connexion le dit. Donnez un domaine à toute installation réelle.

## Droits

- Trois rôles sont fournis : administrateur (tout), membre et lecteur. Chaque client crée les siens sur `/roles/`, et ils ne valent que chez lui. Une personne en a un ou plusieurs : leurs droits s'ajoutent.
- Chaque module déclare ses droits, que les rôles réunissent. Casbin décide, à chaque demande, avec des règles qui portent le client.
- Un rôle peut limiter un droit aux éléments que la personne a ajoutés, ou à ceux de son équipe. PostgreSQL l'applique à toute requête, et ne montre rien à une personne dont les limites n'ont pas été dites. Qui est ainsi limité ne peut pas créer un lien d'accès pour un compte déjà utilisé : il verrait les éléments de cette personne. Le journal d'audit, lui, montre tout à qui a `journal.lire`.
- Un champ peut être réservé à un droit, comme une marge. Sans ce droit, l'API le rend vide, le journal d'audit dit qu'il a changé sans donner sa valeur, et PostgreSQL refuse qu'on le remplisse, même avec la bonne valeur. Un total calculé à partir de ce champ n'est pas caché tout seul : il porte aussi `x-droit` dans le contrat.
- La page « Données personnelles » cherche dans tous les modules, sans la limite des rôles, pour qui a `donnees-personnelles.chercher`, un droit sensible. Un champ réservé y reste caché, et elle le nomme. Télécharger redemande le mot de passe s'il date de plus de 15 minutes ; le journal garde qui l'a fait et combien de fiches, jamais de qui.
- Effacer une personne demande `donnees-personnelles.effacer`, sensible aussi. Ses champs personnels sont vidés et leurs fichiers supprimés ; le reste de la fiche ne change pas, même validé. `effacements.jsonl`, dans le dossier de données, retient quelles fiches, sans aucun nom : après une restauration, l'application les efface de nouveau avant d'ouvrir. Ne supprimez pas ce fichier.
- L'icône de l'application installée se change sur `/application/`, avec `installable.regler`. Le fichier reçu n'est ni gardé ni servi : 2 Mo au plus, PNG, JPEG ou WebP reconnus au contenu, dimensions lues avant de décoder, puis image redessinée. Elle passe par l'antivirus si un module reçoit des fichiers. Le nom et l'icône sont publics, comme la page de connexion.
- Un droit retiré ne sert plus dès la demande suivante, même si la personne est connectée.
- Gérer les utilisateurs (`comptes.gerer`), les rôles (`roles.gerer`) et les équipes (`equipes.gerer`, sur `/equipes/`) sont trois droits sensibles. Chaque geste redemande le mot de passe s'il date de plus de 15 minutes, et s'écrit au journal avec son auteur. Avant de changer un rôle, la page nomme ceux qui y perdent un droit : qui gère les rôles voit donc ces noms, même sans gérer les utilisateurs.
- Personne ne donne un droit qu'il n'a pas, ni n'agit sur une personne qui a des droits qu'il n'a pas.
- Il reste toujours un administrateur actif. Personne ne désactive son propre compte.
- Désactiver un compte le déconnecte partout et annule le lien qu'il attendait. Ses données restent.
- Chaque module teste que ses droits autorisent et refusent ce qu'ils doivent.
- Le journal des demandes n'écrit pas ce que les gens cherchent, souvent un nom.

## Panne de la base

Si PostgreSQL s'arrête, l'application continue en lecture seule, d'après une copie de secours qu'elle tient sur le disque du serveur.

- Les personnes déjà connectées le restent, avec leurs droits. Une page dit que la base est arrêtée ; les données, elles, ne s'affichent pas.
- Rien ne s'enregistre et personne ne se connecte. Une seule exception : se déconnecter marche, et tient au retour de la base.
- Tout ce que la copie ne connaît pas est refusé. Un droit retiré juste avant la panne l'est aussi dans la copie, une seconde après ; une minute après s'il l'a été par une commande du serveur.
- Les sessions finissent comme d'habitude, après 8 heures sans activité ou 7 jours. Une copie de plus de 7 jours ne sert plus.
- La copie de chaque client est chiffrée avec une clé tirée de `KORA_SECRET`, et refusée si un seul octet a changé. Elle contient le nom, l'adresse e-mail et les rôles des seules personnes connectées, et l'empreinte de leur session. Ni mot de passe, ni secret de téléphone, ni donnée d'un module.
- La clé est sur le même serveur : la copie ne protège pas d'une personne qui en a déjà pris le contrôle.

Une route qui n'a pas besoin de la base, comme la lecture d'une machine, sert encore pendant la panne : donnez-lui `droit("…")` sans `SessionDuClient`. Avec `SessionDuClient`, elle répond 503 et la page explique pourquoi.

## Socle applicatif

Ces protections font partie du socle Kora Stack, mais ne sont pas encore en place.

- Journal d'audit chaîné de chaque action sensible.
- Analyse antivirus de chaque fichier envoyé, avant son stockage.

## Dépendances

- Fichiers de verrouillage des dépendances obligatoires.
- Aucun paquet avec une CVE critique.
- La CI de chaque PR, et `.github/workflows/failles.yml` chaque lundi, cherchent les failles connues de ce qui est livré avec l'application. Côté API, la moindre faille l'arrête, car pip-audit ne donne pas la gravité. Mettez le paquet à jour : `kora uv lock --project backend --upgrade-package <paquet>`.
- Une faille sans correction, qui ne touche pas le projet, s'accepte en équipe : ajoutez-la, avec la raison, à `.github/failles-acceptees.toml`. Dès qu'une version corrigée existe, la CI s'arrête de nouveau.

## Revue de code

- Toute modification passe par une PR, avec au moins une validation humaine.
- Le relecteur vérifie : sécurité, présence de `tenant_id` et isolation, droits Casbin, typage strict, contrat OpenAPI à jour, tests ajoutés, documentation et CHANGELOG à jour.
- Aucune ligne d'attribution à un outil dans les commits ni dans les PR ; la CI les refuse.

## À compléter

- Modélisation des menaces de chaque module, avant sa première PR.
- Sécurité de l'installation (réseau, accès, sauvegardes) : voir [exploitation.md](exploitation.md).
