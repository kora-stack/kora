/** Mots du journal pour les comptes, les rôles et les équipes. Ceux des modules viennent de leur dossier. */
import type { TableDuJournal } from "@/lib/journal";
import { nommerLaPortee } from "@/lib/portees";
import { ETATS } from "@/lib/validation";
import { JOURNAUX } from "@/modules/registre";

/** Nom de chaque module, par table : un circuit ne connaît que la table de ce qu'il valide. */
const MODULES_SUIVIS = Object.fromEntries(JOURNAUX.map(({ table, titre }) => [table, titre]));

const ROLES = { administrateur: "Administrateur", membre: "Membre", lecteur: "Lecteur" };

/** Les tables que la page « Journal » sait lire : celles des modules d'abord. */
export const TABLES: TableDuJournal[] = [
  ...JOURNAUX,
  {
    table: "comptes",
    titre: "Utilisateurs",
    champs: {
      nom: ["Nom", "texte"],
      email: ["Adresse e-mail", "texte"],
      // Un compte n'avait qu'un rôle avant la migration 0006.
      role: ["Rôle", ROLES],
      role_id: ["Rôle", "lien"],
      actif: ["Compte actif", "oui-non"],
      mot_de_passe: ["Mot de passe", "texte"],
      secret_du_code: ["Double authentification", "texte"],
    },
  },
  // Le nom du rôle et celui de la personne sont déjà dans la phrase.
  {
    table: "roles_des_comptes",
    titre: "Utilisateurs",
    nom: "cle",
    phrases: {
      ajoute: "a donné le rôle {nom} à {fiche}",
      supprime: "a retiré le rôle {nom} à {fiche}",
    },
    champs: {
      cle: ["Rôle", ROLES],
      role: ["Rôle", ROLES],
      role_id: ["Rôle", "lien"],
      compte_id: null,
    },
  },
  { table: "roles", titre: "Rôles", champs: { nom: ["Nom", "texte"], cree_le: null } },
  // Le nom du droit et celui du rôle sont déjà dans la phrase.
  {
    table: "droits_des_roles",
    titre: "Rôles",
    champs: {
      role_id: null,
      droit: null,
      portee: [
        "Pour",
        {
          siennes: nommerLaPortee("siennes"),
          equipe: nommerLaPortee("equipe"),
          toutes: nommerLaPortee("toutes"),
        },
      ],
    },
  },
  {
    table: "fichiers_joints",
    titre: "Fichiers",
    champs: {
      nom: ["Nom", "texte"],
      taille: ["Taille en octets", "entier"],
      champ: null,
      genre: null,
      empreinte: null,
    },
  },
  { table: "equipes", titre: "Équipes", champs: { nom: ["Nom", "texte"] } },
  {
    table: "membres_des_equipes",
    titre: "Équipes",
    nom: "equipe_id",
    phrases: {
      ajoute: "a mis {fiche} dans l'équipe {nom}",
      supprime: "a retiré {fiche} de l'équipe {nom}",
    },
    champs: { equipe_id: null, compte_id: null },
  },
  {
    table: "circuits_de_validation",
    titre: "Circuits",
    nom: "module",
    phrases: { ajoute: "a réglé qui valide {nom}" },
    // Les règles se lisent dans « Versions », sur la page « Circuits ».
    champs: { module: ["Module", MODULES_SUIVIS], numero: ["Version", "entier"], regles: null },
  },
  {
    table: "demandes_de_validation",
    titre: "À valider",
    phrases: {
      ajoute: "a envoyé {nom} pour validation",
      modifie: "a fait avancer la demande de {nom}",
    },
    champs: {
      etat: ["État", ETATS],
      etape: ["Étape", "entier"],
      valeur: ["Montant ou choix", "argent-ou-texte"],
      montant: ["Montant", "argent"],
      module: null,
      nom: null,
      element_id: null,
    },
  },
  {
    table: "decisions_de_validation",
    titre: "À valider",
    phrases: { ajoute: "a donné sa réponse pour {nom}" },
    champs: {
      geste: [
        "Réponse",
        {
          valide: "Validé",
          renvoie: "Renvoyé pour correction",
          refuse: "Refusé",
          reprend: "Repris",
          rouvre: "Rouvert",
        },
      ],
      etape: ["Étape", "entier"],
      motif: ["Motif", "texte"],
      nom: null,
      element_id: null,
      a_la_place_de: ["À la place de", "lien"],
      // Des identifiants : « kora audit » les montre.
      candidats: null,
    },
  },
  {
    table: "remplacements",
    titre: "Circuits",
    nom: "remplacant_id",
    phrases: {
      ajoute: "a choisi {nom} pour remplacer {fiche}",
      supprime: "a arrêté le remplacement de {fiche} par {nom}",
    },
    champs: {
      absent_id: null,
      remplacant_id: null,
      du: ["Du", "moment"],
      jusqu_a: ["Jusqu'à", "moment"],
    },
  },
  // Pas une table : ce que fait « kora-wrapper », sur le serveur, hors de l'application.
  { table: "serveur", titre: "Serveur", auteur: "L'administrateur du serveur", champs: {} },
];
