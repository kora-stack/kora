# Journal des changements

Tout ce qui change dans Kora Stack pour celui qui s'en sert, du plus récent au plus ancien. Pour l'essentiel, avec des exemples, lisez la page « Nouveautés » du manuel : `kora docs nouveautes`.

Le format s'appuie sur [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/). Pendant les versions d'essai, chaque changement est publié dès qu'il est prêt : les titres ci-dessous sont donc des étapes, et non des numéros de version.

## Alpha.3, en préparation

### Ajouté

- `kora-wrapper https` protège une application servie sur le réseau d'un bureau, sans nom de domaine sur internet. Il demande le nom que taperont les appareils, redémarre le service, contrôle que l'application répond, puis donne l'adresse à ouvrir une fois sur chacun et l'empreinte à y comparer. `--domaine` et `--oui` évitent les questions, `--refaire` remplace l'autorité. Si l'application ne répond pas en HTTPS, les réglages d'avant reviennent.
- Avec `certificat.source` à `interne`, le port HTTP montre une page qui prépare l'ordinateur ou le téléphone : les gestes pour Windows, Mac, iPhone, Android et Linux, et un contrôle. Un appareil prêt arrive directement dans l'application.
- La sauvegarde garde l'autorité du bureau, et la restauration la remet si le serveur n'en a pas : les appareils d'un serveur remplacé restent prêts. Une version plus ancienne de Kora ne relit pas une sauvegarde qui en contient une.
- Le socle d'une application sait recevoir, ranger et rendre des fichiers (`app/fichiers`, migration `0010`) : type lu dans le contenu, un dossier par client, position retirée des photos, limites par fichier, par personne et par client. Aucun module ne s'en sert encore : le champ `fichier` viendra ensuite.
- Chaque fichier reçu passe par l'antivirus du serveur avant d'être gardé : ClamAV sous Linux, celui de Windows sous Windows. S'il ne répond pas, ne reconnaît pas un faux virus, n'a pas lu le fichier en entier ou n'est pas réglé pour le dire, celui-ci est refusé : ClamAV demande quatre lignes de réglage, que donne le manuel. `fichiers.antivirus` à `systeme` s'en remet à celui qui surveille déjà le serveur, comme Kaspersky ; `aucun` permet de s'en passer, et `fichiers.clamav` donne une autre porte. `kora-wrapper doctor` dit s'il marche, et `status` rappelle qu'on s'en passe.
- La sauvegarde de nuit copie aussi les fichiers joints, une seule fois chacun, chiffrés, dans le dossier `fichiers` à côté des sauvegardes et dans le second dossier. `sauvegarde restaurer` remet ceux qui manquent, et `kora-wrapper sauvegarde fichiers` le fait à tout moment ; `--relire` remplace aussi les fichiers abîmés. Les photos ne prennent jamais la place des prochaines sauvegardes de la base. L'essai de la semaine contrôle les copies, ici et dans le second dossier, et `doctor` signale un fichier qui n'en a pas. Une version plus ancienne de Kora ne relit pas une sauvegarde qui cite des fichiers joints.
- `fichiers.place_par_client` règle la place des fichiers joints de chaque client, et `kora-wrapper tenant place dupont 50 Go` celle d'un seul, sans redémarrer. Sans argument, cette commande montre ce que chacun prend. `status` et `doctor` préviennent à partir de 80 %. La migration `0011` du socle garde la limite de chaque client.
- Un champ de module peut recevoir des fichiers : `--champ "Facture scannée:fichier"`, avec `kora module add` ou `kora module champ`. Plusieurs par champ, dans l'ordre, et réservés à un droit avec `:reserve`. Le module créé a ses routes, sa page, ses tests et sa documentation.
- Le socle des pages a de quoi joindre des fichiers : `ChampFichiers` les choisit, les photographie, montre leur envoi et le reprend après une coupure ; `montrerFichiers` les ouvre depuis une liste. Une photo HEIC devient un JPEG si le navigateur sait la lire. Un formulaire refuse de s'enregistrer tant qu'un envoi n'est pas fini, et un brouillon garde les fichiers déjà partis.
- `droit("…", ou="…")` accepte l'un de deux droits, et `avec="…"` demande les deux. `reserver_les_fichiers` réserve les fichiers d'un champ à un droit : PostgreSQL refuse les autres, et le journal ne donne pas leur nom.
- L'application sait ranger ses fichiers dans un stockage S3 à part, comme SeaweedFS ou Garage (`KORA_STOCKAGE`, `KORA_STOCKAGE_CLE`, `KORA_STOCKAGE_SECRET`, `KORA_STOCKAGE_REGION`). Ces variables servent sous `kora dev` ; sur un serveur, `kora-wrapper stockage` s'en charge.
- `kora-wrapper stockage regler` range les fichiers joints d'une application installée dans un stockage S3 déjà lancé. Il est contrôlé d'abord, et refusé s'il s'ouvre sans clé, si ses services internes sont ouverts au réseau, si sa clé ouvre autre chose, s'il se joint en clair ou si sa version a une faille critique connue. Les fichiers sont copiés pendant que l'application sert, et l'ancien rangement revient si elle ne repart pas. `kora-wrapper stockage` montre où ils sont et refait les contrôles ; `stockage disque` les ramène. La sauvegarde les copie comme avant, et `doctor` a deux contrôles de plus.
- `kora-wrapper stockage installer` installe SeaweedFS 4.59 pour une application, sous Linux (x86-64), et y range ses fichiers joints. L'archive vient de l'éditeur, ou de `--fichier` sans Internet, et sa somme SHA-256 est contrôlée avant de l'ouvrir. Il a son service, son compte et ses ports, n'écoute que sur le serveur, et chiffre ses fichiers. Relancée, la commande finit une installation coupée, le remet en marche ou le met à jour. Si son disque n'est pas monté, rien ne s'écrit à sa place ; s'il est perdu, `--disque-neuf` repart d'un dossier vide. `stockage retirer` l'efface, `doctor` le surveille, et `apt purge` l'efface avec l'application.
- `kora-wrapper stockage installer --logiciel garage` installe Garage 2.6.0 à la place de SeaweedFS. Il prend environ 40 Mo de mémoire au lieu de 300, mais écrit les fichiers en clair : la commande le dit avant d'installer.
- Le socle sait faire suivre un circuit de validation à un élément : étapes selon un montant ou un choix, règle sur sa propre saisie, versions du circuit. PostgreSQL verrouille l'élément envoyé ou validé, et garde chaque décision (migration `0012`).
- L'API des circuits de validation, sous `/api/validation` : régler un circuit et l'essayer, voir ce qui attend sa décision, envoyer, valider, renvoyer, refuser, reprendre et rouvrir. Un module la reçoit avec `Module(circuit=…)`, et l'application refuse de démarrer si sa table n'est pas verrouillée dans PostgreSQL. Les autres modules peuvent réagir à `Geste.VALIDE`, `REFUSE`, `RENVOYE` et `ROUVERT`. La migration `0013` garde rapide la liste de ce qui attend.
- Les pages « À valider » et « Circuits », montrées dès qu'un module suit un circuit : ce qui attend sa décision, avec son nombre dans le menu, le réglage des étapes et son essai, les versions d'avant. `FenetreDeValidation` et `lire_les_etats` montrent où en est chaque élément dans la liste d'un module, et le journal d'audit raconte les envois et les décisions.
- `kora module add --circuit Montant` crée un module dont chaque élément se fait valider avant de compter, selon une somme ou une liste de choix. La liste montre où en est chacun, l'élément envoyé et ses fichiers joints sont verrouillés dans PostgreSQL, et le module a ses droits « régler le circuit » et « rouvrir », ses tests et sa documentation. Sans options, la commande pose la question. L'outil `module_creer` des assistants IA reçoit aussi `circuit`.
- `kora module circuit depenses --selon Montant` fait suivre un circuit à un module déjà créé, sans réécrire votre code : ce qui ne se place pas est montré. Les éléments déjà enregistrés sont en préparation.
- Pendant une absence, une autre personne valide à la place de quelqu'un, dans « Mon compte », ou dans « Circuits » pour une autre personne. Elle ne reçoit aucun autre droit, et ne valide ni ce que la personne absente a saisi, ni deux étapes d'une même demande. La décision et le journal gardent les deux noms (migration `0014`).
- Une étape d'un circuit peut exiger un document, choisi parmi les champs de fichiers du module, comme un devis. Il est demandé à l'envoi, et la fenêtre « Validation » dit ce qui manque. Dans un module écrit à la main, `Circuit` reçoit `documents` et `fichiers`. Si vous avez déjà créé un module avec `--circuit`, ses tests demandent deux lignes de plus : `"document": None` dans l'étape de `backend/tests/modules/<nom>/fabrique.py`, et `manquants: []` à côté de `peut_envoyer` dans le test de sa page.
- L'application prévient quand une étape d'un circuit n'a plus personne pour décider, ou quand une personne y resterait seule devant sa propre saisie : dans « Circuits », et dans « Utilisateurs », « Rôles » et « Équipes » après chaque changement. « Circuits » montre aussi les demandes déjà bloquées.
- Un champ qui parle d'une personne se coche : `--champ "Téléphone:texte:personnel"`, avec `kora module add` ou `kora module champ`. Le journal d'audit dit alors qu'il a changé, sans garder sa valeur, ni le nom des fichiers d'un champ coché. Si le nom de l'élément est coché, la page « Journal » le lit dans la fiche. Un champ peut maintenant porter plusieurs marques, dans n'importe quel ordre. Dans une migration, `personnels` de `tenir_le_journal` et `cacher_au_journal` font de même (migration `0015`).
- `kora verifier` et `kora doctor` préviennent quand un champ comme « Téléphone » ou « Date de naissance » n'est pas coché. `"personnel": false`, dans `module.json`, dit que ce n'est pas un oubli.
- La page « Données personnelles » cherche une personne dans les champs cochés de tous les modules, corbeille comprise, et réunit ses fiches et ses fichiers dans un dossier à lui remettre : `donnees.html` à lire, `donnees.json` pour un autre logiciel. Elle demande le droit `donnees-personnelles.chercher`, la double authentification et le mot de passe ; le journal garde qui a téléchargé, et combien de fiches. Elle dit ce qui manque : un champ réservé, ou un module qui n'a pas répondu.
- La page « Données personnelles » efface aussi une personne, sans retour : ses champs cochés sont vidés, ou deviennent « Effacé », et leurs fichiers sont supprimés. Le reste de la fiche ne change pas, même validé par un circuit. Il faut le droit `donnees-personnelles.effacer`, la double authentification et le mot de passe (migration `0016`).
- Une personne effacée ne revient pas avec une restauration : l'application l'efface de nouveau avant d'ouvrir. La liste des fiches effacées, sans aucun nom, est dans chaque sauvegarde. Une sauvegarde faite par cette version ne se restaure pas avec une version plus ancienne.
- `kora-wrapper admin` ouvre une page d'administration sur le serveur, le temps de s'en servir : l'état avec les corrections à faire, les sauvegardes et « Sauvegarder maintenant », les journaux avec un filtre, les clients avec leurs comptes et leur place. Son lien ne sert qu'une fois, elle ne répond que sur le serveur, et se ferme après 15 minutes sans rien faire. Une sauvegarde faite dans la page est écrite au journal d'audit.
- La page d'administration change les réglages du serveur : adresse, certificat, antivirus, place des fichiers et mises à jour de la base. Elle montre ce qui va changer, redémarre l'application, et remet les réglages d'avant si elle ne répond plus ou si sa nouvelle adresse ne s'ouvre pas. Un réglage qui affaiblit le serveur se coche, et chaque changement est écrit au journal d'audit.
- `kora-wrapper sauvegarde faire --nom "avant l'import"` crée un point de retour : une sauvegarde que Kora n'efface jamais seul. La page d'administration en crée aussi. `sauvegarde restaurer --depuis` accepte son nom, `sauvegarde lister` le montre, et `sauvegarde effacer` l'efface, du second dossier aussi.
- `kora-wrapper tenant restaurer dupont` remet un seul client comme il était dans une sauvegarde ou à un point de retour. Les autres clients ne changent pas, et l'application continue de les servir ; celui-là est fermé le temps de sauvegarder toute la base, puis de remettre ses données. La commande finit par celle qui revient en arrière. Un compte désactivé depuis le reste, une personne effacée ne revient pas, et le journal d'audit garde tout. Il faut une application livrée avec cette version de Kora.
- `kora-wrapper doctor` et la page d'administration disent quand l'adresse de l'application ne s'ouvre pas, faute d'un certificat valable pour son domaine. Avant, un domaine réglé suffisait à passer pour juste.
- Le serveur note chaque minute si l'application et sa base répondent, et garde 90 jours. La page d'administration en montre les 30 derniers, avec les dernières pannes, leur durée et leur cause.
- Une application fait des travaux en arrière-plan, sans rien installer de plus : chaque nuit, à une date, ou tout de suite sans faire attendre la page. Un module les déclare avec `Travail`, dans `app.travaux.travail`, et les donne par `Module(travaux=…)`. La file est dans PostgreSQL (migration `0018`) : une coupure défait le travail en cours, et il recommence. Une erreur est réessayée six fois.
- La page « Travaux » montre ce qui attend, ce qui se fait et ce qui a échoué, avec la raison, et permet de relancer ou d'abandonner. Elle demande le droit `travaux.suivre`, que seul l'administrateur a au départ, et ne montre jamais les données d'un travail.
- `application.fuseau` règle l'heure du lieu, `Africa/Abidjan` au départ, dans `kora-wrapper config set` et la page d'administration. Les travaux à heure fixe la suivent, et `horloge.aujourd_hui()` donne le jour de ce lieu.
- Le socle des pages a `telecharger`, de `@/lib/api`, pour enregistrer un fichier que l'API prépare.
- `kora module lignes reservations --nom Billets --element "un billet" --champ "Place:texte"` donne des lignes aux éléments d'un module, sans réécrire votre code : les billets d'une réservation, les médicaments d'une ordonnance. Elles se saisissent dans la fenêtre de l'élément et s'enregistrent avec lui, en une fois. Droits, corbeille, journal d'audit, circuit de validation, données personnelles, exemples de `kora demo` et tests les prennent en compte. Une ligne peut désigner un autre module. Pas encore : des fichiers, ni un champ réservé.
- Des lignes dont le seul champ est un lien font un « plusieurs à plusieurs », comme les artistes d'une pièce : `kora module lignes pieces --nom Distribution --element "un interprète" --champ "Artiste:lien=artistes"`. Le même ne se choisit pas deux fois, la page et PostgreSQL le refusent, et elles s'affichent sans cadre. `--repetable` le permet, pour les villes d'un voyage. À la main : `une_fois` dans `creer_les_lignes` et `enregistrer_les_lignes`, `compact` dans `<ChampLignes>`.
- `kora module champ reservations --dans billets --champ "Rangée:texte:facultatif"` ajoute un champ aux lignes d'un module. Sans `--dans`, la commande demande où va le champ si le module a des lignes ; avec `--oui` ou `--non-interactif`, il va dans l'élément.
- `kora schema appliquer` crée les modules d'un projet d'après `schema.dbml`, son modèle de données en DBML, le langage de dbdiagram.io : une table fait un module, une relation un lien, « delete: cascade » des lignes, `<>` un plusieurs à plusieurs, un `Enum` une liste de choix, un `TableGroup` une rubrique du menu. La commande montre ce qui manque au projet et demande avant de créer ; `--montrer` s'arrête là, `--oui` ne demande rien. Une colonne ajoutée plus tard n'ajoute que son champ. Ce qui est retiré, renommé ou change de type est signalé, jamais appliqué.
- `kora schema` dessine `schema.dbml` dans le navigateur, et le refait à chaque enregistrement : une boîte par module avec ses champs et ses lignes, ses liens, ce qui n'est pas encore créé, et chaque faute avec sa ligne. Sans ce fichier, la page montre les modules du projet. `--sans-navigateur` donne seulement l'adresse ; dans un tube, tout s'écrit en texte.
- `kora schema ecrire` fait `schema.dbml` d'après les modules du projet.
- Le nom d'un champ dans le code peut différer de son libellé : `naissance` pour « Date de naissance ». `module.json` passe alors à la version 4, qu'un `kora` plus ancien refuse de lire.
- `kora module rubrique films salles --nom Programme` range des modules sous un même nom dans le menu, et `--aucune` les en sort. `kora module add` accepte `--rubrique`. Une personne ne voit que les rubriques où elle peut ouvrir une page. Dans un module écrit à la main : `rubrique`, dans `menu.ts`.
- Le socle a de quoi écrire des lignes à la main : `creer_les_lignes`, `enregistrer_les_lignes` et `lire_les_lignes` dans `app.base.lignes`, `<ChampLignes>` dans `@/components/lignes`.
- Les tests d'attaque piègent aussi chaque champ d'une liste, comme la place du premier billet.
- `suivre_un_circuit` peut être rappelée dans une autre migration, pour changer les colonnes qui restent libres après l'accord, comme une date de paiement.
- Le journal d'audit nomme « L'administrateur du serveur » pour ce qui est réglé depuis le serveur.
- Les tests de l'application (attaques, contrats, charge) savent envoyer un vrai fichier. Un champ le demande avec `x-fichiers` dans son contrat.
- Manuel : la page « Se servir des outils de Kora dans son code » donne chaque outil à employer dans ses propres pages et routes, et trois exemples à copier.

### Changé

- `kora new` propose toujours FastAPI + Next.js, la stack qu'il sait générer, y compris pour un projet de gestion. Il ne s'arrête plus sur une stack à venir, et `--non-interactif` n'exige plus `--stack`. Ce que Go + Svelte aurait apporté de plus est dit, et gardé dans `docs/adr/0001-choix-de-la-stack.md`. Laravel + Next.js, qui n'a jamais pu être généré, n'est plus dans la liste.
- L'autorité de la source `interne` ne vaut plus que pour le nom de l'application, et sa clé principale n'est jamais écrite : un serveur volé ne peut pas se faire passer pour un autre site. Une installation qui se sert déjà de celle de Caddy la garde, jusqu'à `kora-wrapper https --refaire`.

### Corrigé

- `kora test` ne dit plus une liste lente parce que le poste était occupé un instant : elle est mesurée une seconde fois avant d'être nommée.
- Un module nommé « Membres », « Circuits » ou « Versions » passe les contrôles du projet : ses opérations portaient le même nom que celles du socle.
- Une somme démesurée, comme `1e1000000`, reçoit « Ce nombre est trop grand » au lieu d'une erreur 500, dans tous les modules.
- Ouvrir un fichier ne retient plus de connexion à la base pendant qu'il s'envoie : dix personnes sur une connexion lente ne privent plus les autres pages.
- Fermer le choix d'un fichier sans rien prendre ne ferme plus la fenêtre (`Fenetre`) qui le contient.
- Avec `kora dev`, une demande de plus de 10 Mo arrive entière à l'API. Next.js la coupait.
- `pnpm typecheck`, et donc `kora verifier`, n'échoue plus après `kora dev` à cause de fichiers que Next.js écrit dans `.next/dev`. Dans un projet déjà créé, `kora upgrade` apporte `frontend/tsconfig.verifier.json` ; ajoutez ensuite `--project tsconfig.verifier.json` à la fin du script `typecheck` de `frontend/package.json`.
- Sous Windows, `kora test` n'échoue plus à cause de Defender : il bloquait le faux virus que sept tests du socle posaient sur le disque.
- Sous Windows, les commandes de Kora qui lancent PostgreSQL effacent du dossier temporaire les fichiers de sortie des jours d'avant.
- Sous Windows, `kora mcp` pouvait donner deux fois le même numéro d'avancement à un assistant IA, qui ignorait alors le second message.

## Alpha.2, en préparation

### Ajouté

- `kora apprendre` donne six exercices courts dans un projet d'exercice, et vérifie le vrai résultat : un module, un champ, un champ réservé, une règle du métier, un test qui la surveille, une réparation. `indice`, `recommencer`, `passer` et `fin` se tapent à chaque exercice, et l'avancement est gardé dans le dossier `kora-apprendre`. Ni Docker ni PostgreSQL ne sont demandés. `--lecons` montre l'avancement ; `--verifier` contrôle l'exercice en cours sans question, avec le code 1 s'il n'est pas fini.
- `kora ai init --pour gemini` relie Gemini CLI au projet : `GEMINI.md`, qui importe `AGENTS.md`, et `.gemini/settings.json`, avec les outils de Kora et le contrôle des gestes dangereux. `--pour codex` écrit `.codex/config.toml`, avec les outils. `kora ai sync` remet les fichiers qui manquent aux assistants que l'équipe emploie, sans rien remplacer, et dit quelle ligne ajouter à un fichier qui ne mène pas aux règles. `kora doctor` signale un fichier absent, et `--fix` l'écrit.
- `kora ai garde` arrête Claude Code avant une commande qui détruit ce qui ne se retrouve pas : effacer hors du projet, écraser un travail sans commit, forcer un envoi git ou envoyer sur `main`, vider une base, sauter les contrôles, changer un fichier de Kora. Le refus dit quoi faire à la place. `--essayer "<commande>"` donne sa réponse sans rien lancer, et `--powershell` la lit comme PowerShell. Une panne se voit et ne bloque rien ; un `kora` trop ancien, lui, bloque chaque geste jusqu'à `kora update`. Un nouveau projet l'a dans `.claude/settings.json` ; un autre le reçoit par `kora upgrade`.
- `kora griot interroge` pose les questions à trancher avant d'écrire du code : données, droits, clients, dates, argent, cas limites, scénarios. Les réponses vont dans `docs/specs/<nom>.md`, qui montre en premier ce qui reste à décider, et les mots du métier dans `docs/glossaire.md`. Aucune spec n'est remplacée. `--questions` les liste, en JSON avec `--json` ; un assistant IA a les outils `griot_questions` et `spec_ecrire`.
- `kora mcp` donne à un assistant IA les outils de Kora, par le protocole MCP et sans ouvrir de port : chercher et lire le manuel, lire la carte, créer un module, ajouter un champ, refaire les fichiers générés, contrôler le projet. Chacun lance la commande `kora` du même travail. Livrer, effacer, restaurer et mettre à jour le socle n'y sont pas. Un nouveau projet a le fichier `.mcp.json` qui le branche ; `kora ai init` l'ajoute à un projet déjà créé, sans jamais remplacer le vôtre.
- `kora docs search <mots>` cherche dans le manuel de la version installée, sans internet, et montre les parties de pages qui répondent. Une question entière convient. `--json` donne la même réponse à un programme ou à une IA ; le code de sortie est 1 si rien ne convient. `kora docs modules#ajouter-un-champ` montre une partie seule.
- La page « Aide », en haut de chaque page, dit à quoi sert chaque page que la personne peut ouvrir, ce qu'elle a le droit d'y faire et ce que chaque champ attend. Depuis la page d'un module, elle s'ouvre à la partie de ce module. `kora module add` écrit celle du module dans `aide.ts`, d'après ses champs, et `kora module champ` la complète ; l'équipe y met ses mots. Un projet déjà créé reçoit la page par `kora upgrade`, et un module déjà créé y entre avec son `aide.ts`.
- Ctrl+K, ou le bouton « Chercher » en haut de chaque page, mène à une page ou à un élément de n'importe quel module en quelques lettres, sans tenir compte des accents. Chacun ne trouve que ce que ses droits lui montrent. Un module en panne est nommé, et ne prive pas des autres. Un nouveau module y est d'office si son premier champ est un `texte` non réservé. Un module déjà créé y entre avec `chercher`, dans son `depot.py`, et `recherche=` dans son `__init__.py`. Une page qui emploie `Liste` montre un seul élément si son adresse porte `?voir=` et son identifiant.
- `kora demo` ajoute à chaque module quarante exemples inventés, d'après les noms de ses champs, par son API et avec ses règles. `--module factures` n'en remplit qu'un, `--nombre` dit combien, et `--effacer` les retire sans toucher au reste. Relancée, elle ajoute seulement ceux qui manquent. Elle ne remplit que la base de développement, sur le poste. Un projet déjà créé la reçoit par `kora upgrade`.
- L'accueil d'un projet neuf montre une tuile par module que la personne peut ouvrir : combien d'éléments, les trois derniers, et « Ajouter », qui ouvre la saisie. Chaque module décrit la sienne dans `tuile.ts` ; `<Tuiles seulement={["factures"]} />` choisit lesquelles montrer. Une tuile ne se charge qu'à l'approche de l'écran, et sa panne ne touche pas les autres. Dans un projet déjà créé, `kora upgrade` les place, sauf si l'accueil a été réécrit : le manuel dit alors comment les y mettre, ou s'en passer.
- La recherche ne tient plus compte des accents ni des majuscules : « therese » trouve « Thérèse », et « kone awa » trouve « Awa Koné ». Un nouveau module, les pages « Utilisateurs », « Équipes » et « Journal » le font d'office. PostgreSQL garde lui-même le texte à chercher, dans la colonne `kora_recherche`. Un module déjà créé garde sa recherche : dans une migration, `chercher_dans`, puis `contient` dans sa requête, lui donnent la nouvelle.
- `kora carte` ouvre un dessin de l'application dans le navigateur : ses modules et ce qu'ils se demandent, ses tables et leurs liens, le chemin d'une demande de la page à la table avec ce qui est fermé à un rôle, une recherche, et la fiche de chaque boîte. Recharger la page refait la carte. Elle n'est servie que sur cette machine, se lit au clavier, et a une vue en texte. `--texte` écrit la carte dans le terminal ; `--sans-navigateur` donne seulement l'adresse.
- `kora carte --texte` montre comment l'application est faite : pour chaque module, à qui il demande, qui lui demande, ce qu'il écoute, ses tables et ses pages. `--module factures` donne ses routes, ses droits, ses champs ; `--json` donne tout, avec le fichier et la ligne de chaque route et de chaque table. Ce qui est à corriger vient en premier : un module qui entre dans un autre sans passer par `public.py`, une page qui appelle une route absente, une route sans accès et, si `kora dev` tourne, une table qui ne sépare pas les clients. Un projet déjà créé la reçoit par `kora upgrade`.
- Un champ réservé à un droit : `kora module add` et `kora module champ` acceptent `--champ "Marge:argent:reserve"`. Sans ce droit, le champ n'est pas dans la page, l'API le rend vide, le journal dit qu'il a changé sans donner sa valeur, et PostgreSQL refuse qu'on le remplisse. Corriger le reste ne l'efface pas : la page n'envoie que ce qu'elle montre, et un champ réservé absent de la saisie garde sa valeur. Dans le contrat, c'est `x-droit` ; dans une migration, `reserver`.
- Un nouveau module sépare le droit d'ajouter, `factures.ajouter`, de celui de modifier. Un module déjà créé garde le sien.
- Un rôle dit pour quels éléments vaut chaque droit : tous, ceux de l'équipe, ou seulement ceux que la personne a ajoutés. PostgreSQL l'applique lui-même à toute requête. La page « Équipes » dit qui travaille avec qui ; elle demande le droit sensible `equipes.gerer`, que seul l'administrateur a au départ. Un nouveau module suit ces règles sans rien coder. Un module déjà créé garde « tous les éléments » : `limiter`, dans une migration, et `portee=True`, sur ses droits, lui donnent le choix. Dans l'API : `/api/equipes`, `limites` dans les rôles et la session, `portee` dans `GET /api/droits`, et `a_qui` dans le suivi d'un élément.
- Avant d'enregistrer un rôle, l'application dit qui perdrait quel droit, en comptant ses autres rôles. Chaque version d'un rôle est gardée, avec son auteur et sa date : « Versions », page « Rôles », montre ce que chacune a changé et permet d'y revenir. Si deux personnes changent le même rôle, la seconde est prévenue. Dans l'API : `POST /api/roles/{cle}/apercu`, `GET /api/roles/{cle}/versions`, et `version`, facultatif, dans `PUT /api/roles/{cle}`.
- Une personne peut avoir plusieurs rôles, et leurs droits s'ajoutent. La page « Utilisateurs » les montre en cases à cocher, le journal garde chaque rôle donné ou retiré, et `kora-wrapper compte inviter` accepte plusieurs `--role`. Si deux personnes changent les rôles du même compte, la seconde est prévenue, et rien ne se perd. Dans un projet déjà créé, `kora upgrade` puis la migration gardent à chacun le rôle qu'il avait.
- `kora upgrade` donne à un projet le socle de ce kora : connexion, droits, listes, migrations de la base. Un fichier intact est remplacé, un fichier changé garde les changements de l'équipe. Si la même ligne a changé des deux côtés, rien n'est écrit : `--garder <fichier>` garde la sienne, `--partiel` écrit le reste. `--voir` montre sans écrire. Tout doit être dans git avant. Les bibliothèques de Kora (`pyproject.toml`, `package.json`) montent aussi, celles que l'équipe a ajoutées gardent leur version, et le tout est installé. `kora doctor` avertit quand le socle d'un projet est plus ancien que celui de ce kora.
- Dans une liste, on va à une page en tapant son numéro, et on choisit 20, 50 ou 100 lignes. L'adresse retient les deux : recharger ou revenir en arrière mène au même endroit. L'API prend `nombre`, de 1 à 100. Un nouveau module et la page « Utilisateurs », qui s'arrêtait aux 100 premières personnes, le font d'office.
- Dans un projet neuf, `<Photo>` ne demande une image qu'à l'approche de l'écran, et `auBesoin` fait de même pour le code d'une carte, d'un graphique ou d'un PDF. Leur place est réservée, et une coupure de réseau laisse le texte de la photo, ou un bouton « Réessayer ». La page « Règles : listes et chargement » (`kora docs regles-chargement`) en donne les bons et les mauvais exemples.
- Un nouveau module tient un journal d'audit : qui a changé quoi, quand, avant et après. PostgreSQL l'écrit dans la même transaction que le changement. Les comptes, les rôles et leurs droits y sont aussi, sans aucun secret. L'application ne peut ni le changer ni l'effacer, et chaque ligne dépend de la précédente : une retouche faite dans la base se voit. Un test du projet refuse une table qui ne laisse pas de trace.
- La page « Journal » montre le journal d'audit avec les mots de l'application : « Montant : 50 000, puis 75 000 ». Elle se filtre par personne, module, geste et dates, et « Histoire », à côté de chaque élément, montre ce qui lui est arrivé. Le droit `journal.lire` y donne accès ; il exige la double authentification, et seul l'administrateur l'a au départ. Les connexions, les déconnexions, les liens d'accès et la double authentification y sont notés. `await noter(session, "Envoyée par courriel", ligne)` ajoute un fait. Un projet créé avant la reçoit par `kora upgrade`.
- `kora audit`, et `kora-wrapper audit` sur le serveur, montrent le journal d'audit dans le terminal : `--module factures`, `--personne awa@exemple.ci`, `--depuis 2026-12-01`. `audit verifier` dit si quelqu'un a changé, effacé ou ajouté une ligne directement dans la base, nomme la première et sort avec le code 1. Il affiche un repère à noter ailleurs : redonné plus tard avec `--repere`, il montre aussi une fin de journal effacée. Une application installée doit être livrée à nouveau pour l'avoir ; un projet créé avant passe d'abord par `kora upgrade`.
- `kora module champ factures --champ "Remise:argent" --valeur 0` ajoute un champ à un module qui existe : colonne, API, page, tests et documentation. Le code changé par l'équipe est gardé. Si elle a changé la même ligne, ou déplacé le bloc où le champ va, rien n'est écrit et la commande montre quoi ajouter ; `--partiel` écrit le reste.
- Un nouveau module annonce ce qui lui arrive : ajouté, modifié, supprimé, remis. Un autre s'y abonne en une ligne, et agit dans la même transaction : s'il refuse, rien n'est enregistré.
- Un champ peut désigner un élément d'un autre module : `kora module add … --champ "Client:lien=clients"`. La page y cherche par les premières lettres, la liste montre le nom, et PostgreSQL refuse l'élément d'un autre client de l'application. Un élément supprimé garde son nom là où il est désigné.
- Un nouveau module dit qui a ajouté chaque élément, qui l'a modifié en dernier, et quand. PostgreSQL l'écrit lui-même, sans qu'une requête de l'application puisse l'oublier. Un projet créé avant l'alpha.2 passe par `kora upgrade` avant de recevoir un nouveau module.
- Un élément supprimé dans un nouveau module va dans une corbeille. Pendant 30 jours, qui a le droit de supprimer peut le remettre, tel qu'il était. PostgreSQL le cache lui-même à toute requête.
- `kora module add` connaît deux types de champ de plus : `choix`, une valeur dans une liste (`--champ "Statut:choix=Brouillon,Réglée"`), et `texte-long`, un texte de plusieurs lignes.
- Chaque module garde sa description dans `backend/app/modules/<nom>/module.json`.
- `kora doctor` nomme une migration sans numéro.

### Changé

- La CI d'un projet lance quatre tests de l'API à la fois, chacun avec sa base, comme `kora test` : un projet qui grandit n'atteint plus sa limite de quinze minutes. Un projet déjà créé la reçoit par `kora upgrade`.
- Les rôles d'une personne sont une liste, partout. Dans l'API : `roles` remplace `role` et `nom_du_role` dans `GET /api/utilisateurs`, `role` dans `GET /api/session` et dans l'invitation, et `PUT /api/utilisateurs/{id}/roles` remplace `…/role`. Dans le code d'un module : `compte.roles` remplace `cle_du_role(compte)`, et `droits.permet` prend cette liste. Un module fait par `kora module add` n'emploie rien de cela.
- `GET /api/utilisateurs` va par pages, comme les autres listes : sa réponse contient `total`, `pages` et `elements`, qui remplace `utilisateurs`. Un projet déjà créé garde l'ancienne jusqu'à `kora upgrade`.

### Corrigé

- Un champ de type choix nommé « Menu », « Journal » ou « Champs » donnait un module qui ne compile pas. `kora module add` et `kora module champ` le refusent maintenant tout de suite, et proposent un autre libellé.
- `kora upgrade` ne disait pas qu'un module porte le nom d'une page que Kora ajoute, si cette page n'a pas de contrat : il proposait d'effacer celle du module. Il demande maintenant de renommer le module.
- `kora test` mesure de nouveau chaque liste avec 10 000 éléments. Depuis que les droits peuvent se limiter aux éléments d'une personne, il ne trouvait plus de quoi remplir les listes des modules, et l'écrivait seulement sous « Listes non mesurées ». Un projet déjà créé reçoit la correction par `kora upgrade`.
- Page « Installer Kora » et README public : les commandes pour Linux s'arrêtent à la première erreur, et disent de ne pas prendre « Source code », que GitHub ajoute à chaque version. Celles du README téléchargent aussi les fichiers.
- `kora-wrapper compte inviter --role ""` est refusé. Il donnait le rôle d'administrateur : un script dont la variable était vide pouvait donc en créer un sans le vouloir.
- Ctrl+C arrête `kora module champ` pendant la question « Écrire le reste ? ». Il fallait y répondre.
- Dans un projet créé avec la page « Journal », `kora test` pouvait échouer selon l'ordre des tests : l'un d'eux laissait une fausse fonction dans la base d'essai. L'application, elle, n'avait rien.
- Dans un champ qui désigne un élément, comme le client d'une facture, la ligne choisie avec les flèches se voit. Elle n'était marquée que pour les lecteurs d'écran. Un projet déjà créé reçoit la correction par `kora upgrade`.
- Dans un champ qui désigne un élément, comme le client d'une facture, un clic à l'instant où la liste paraît ne la ferme plus.
- Après l'ajout du premier élément, la page ne dit plus « Aucun… » le temps de relire la liste.
- Sous Windows, dans un projet neuf, `kora test --navigateur` ne reste plus figé après un parcours.
- Une fiche garde son auteur et ses dates même si une requête de l'application se fait passer pour une migration. Dans un projet déjà créé, la correction arrive avec le prochain module ajouté. L'application refuse aussi un compte qui peut créer des tables temporaires ; celui que Kora prépare ne le peut pas.

## Alpha.1, en préparation

### Ajouté

- Dans un projet neuf, `kora test` remplit la liste de chaque module avec 10 000 éléments, l'ouvre pour cinq personnes à la fois, et nomme celles qui répondent en plus d'une seconde, font trop de requêtes, lisent trop de lignes ou refusent des demandes. `kora verifier` en fait un avertissement.
- `kora test --navigateur` suit des parcours dans un vrai navigateur, avec Playwright pour Python. `kora module add` en écrit un par module. `kora verifier`, `kora build` et la CI d'un projet neuf les suivent aussi.
- Dans un projet neuf, `kora test` attaque toutes les routes, celles de vos modules comprises : sans session, sans droit, depuis un autre site, avec des valeurs piégées.
- Dans un projet neuf, chaque réponse reçue par un test est comparée au contrat.
- `kora module add` écrit aussi des scénarios en français, dans `scenarios.feature` : ce que le module promet, avec les mots du métier. `kora test` vérifie chaque phrase.
- `kora verifier` lance tous les contrôles d'un projet, compile ses pages et lance tous ses tests, puis dit quoi corriger, avec le fichier et la ligne. `--rapide` s'arrête avant la compilation et les tests, `--fix` corrige avec votre accord, `--json` sert à un assistant IA.
- `kora doctor` et `kora verifier` disent quel fichier de Kora a été modifié dans un projet, et `--fix` remet l'original avec votre accord. `kora new` écrit la liste de ces fichiers dans `kora-socle.json`.
- `kora build --sans-verifier` livre sans contrôler le projet, pour une urgence.
- `kora test --ouvriers` choisit combien de tests se lancent à la fois.
- `kora update` remplace `kora` par sa dernière version, après accord. `--voir` dit s'il y a du nouveau, `--retour` remet la version d'avant.
- Chaque nuit à 2 heures, le serveur sauvegarde l'application seul, sous Linux et Windows. Restent celles de 7 jours, 4 semaines et 12 mois ; une ancienne n'est effacée qu'après une nouvelle réussie.
- Une mise à jour qui change la base la sauvegarde d'abord, et est refusée si cela échoue. `kora-wrapper base migrer --sans-sauvegarde` s'en passe.
- Une sauvegarde ou une restauration s'arrête avant de remplir le disque.
- Une fois par semaine, le serveur remet la dernière sauvegarde dans une base à part et la contrôle, pour prouver qu'elle est bonne. `kora-wrapper sauvegarde essayer` le fait tout de suite.
- `kora-wrapper doctor` contrôle les sauvegardes : âge, planification, essai, clé gardée ailleurs, second dossier.
- `kora-wrapper sauvegarde journal` montre une ligne par sauvegarde, réussie ou non.
- `kora-wrapper sauvegarde second-dossier` choisit un NAS ou un autre disque, où chaque sauvegarde est aussi copiée.
- `kora-wrapper sauvegarde faire` copie la base, le secret et la configuration dans un fichier chiffré, relu avant d'être gardé.
- `kora-wrapper sauvegarde cle` montre la clé de ces sauvegardes, à garder hors du serveur.
- `kora-wrapper sauvegarde restaurer` remet une sauvegarde en service, sur le même serveur ou sur un neuf, et garde l'ancienne base. `sauvegarde annuler` y revient, `sauvegarde oublier` l'efface, `sauvegarde lister` montre les fichiers.
- Une saisie inachevée revient après une session terminée, une fenêtre de saisie fermée par erreur ou une page rechargée, tant que l'onglet reste ouvert.
- Deux personnes qui modifient la même fiche voient la différence, champ par champ, et choisissent.
- Un envoi répété, par un double clic ou une connexion coupée, ne crée plus de doublon.
- Une application installée qui ne répond plus est relancée en moins d'une minute.
- La CI de Kora mesure le poids des pages et le temps des listes, pour qu'ils ne grandissent pas sans qu'on le voie.

### Modifié

- `kora module add` refuse les noms « Accueil », « Utilisateurs » et « Rôles », déjà pris dans le menu.
- Un nom long passe à la ligne sur un téléphone, dans les listes et sur le bouton « Ajouter », au lieu de déborder.
- `kora module add` refuse un projet créé avant l'alpha.1, au lieu d'y écrire un module qui ne peut pas marcher.
- **`kora build` contrôle le projet et lance ses tests avant de fabriquer un paquet,** et refuse de livrer s'ils échouent ou n'ont pas pu se lancer.
- `kora test` lance plusieurs tests à la fois, chacun avec sa base : deux fois plus vite dans un projet neuf. La page « Tests » du manuel dit comment en profiter dans un projet déjà créé.
- En mode manuel, `kora-wrapper base preparer` ne change plus les tables d'une base déjà remplie : `base migrer` la sauvegarde, puis fait le changement.
- **À faire sur une application déjà installée :** relancer `kora-wrapper base preparer`, qui garde les données, et crée le compte PostgreSQL des sauvegardes et la base de leurs essais.
- **À adapter dans vos modules :** modifier ou supprimer une fiche demande maintenant sa version. L'API refuse la demande sans elle.
- Une requête a 30 secondes au plus, et attend 10 secondes au plus une fiche tenue par un autre. Ensuite, l'application répond qu'elle n'a pas pu finir, au lieu de bloquer tout le monde.
- Les pages sont envoyées compressées.
- Changer de page n'attend plus l'API pour savoir qui est connecté.
- Une liste ne compte ses lignes que si c'est utile.

### Corrigé

- Deux modules dont l'élément porte le même nom, comme « une fiche », ne font plus échouer les tests du projet. Dans un nouveau module, les opérations s'appellent `ajouterDansFactures`, et non plus `ajouterFacture`.
- Ctrl+C pendant `kora test` n'affiche plus une longue erreur de Python.
- Ctrl+C arrête `kora test` même si un test avale le signal.
- Les bases de test ne restent plus sur votre serveur PostgreSQL quand le compte de `DATABASE_URL` n'est pas superutilisateur, ni sur un poste Windows lent.
- `NODE_ENV=production` dans le terminal ne fait plus échouer `kora verifier`.
- `kora playground` : un module ajouté pendant le démarrage a maintenant sa table.
- Sous Windows, `kora-wrapper doctor` signale un dossier de copies de secours illisible, au lieu de le dire vide.

## Canary, décembre 2026

Première version d'essai.

### Ajouté

- `kora org new` et `kora new` créent une organisation, puis une application : API FastAPI, pages Next.js, base PostgreSQL.
- Comptes, double authentification, rôles et droits, avec une copie de secours des droits quand la base est arrêtée.
- Les données de chaque client sont séparées dans la base elle-même.
- `kora module add` crée un module complet : page, API, table, droits et tests.
- `kora gen` refait les types à partir du contrat de l'API.
- `kora dev` lance l'application sur le poste, et `kora test` lance ses tests.
- `kora build` fabrique un `.deb` et un `.exe` signés. Le client n'installe ni Python ni Node.
- `kora-wrapper` installe l'application en service, gère son certificat HTTPS et propose d'installer PostgreSQL s'il manque.
- `kora doctor` contrôle le poste et le projet, et corrige avec votre accord. `kora-wrapper doctor` contrôle une application installée.
- `kora docs` ouvre le manuel sans internet, et `kora playground` lance une application d'essai.
- `kora ai init` donne les règles du projet aux assistants IA.

### Corrigé

- Sous Windows, un service arrêté par `kora-wrapper stop` le reste.
- `kora test` réussit sur un poste Windows lent.
- `kora-wrapper doctor` voit les clients qui ne peuvent pas entrer.
