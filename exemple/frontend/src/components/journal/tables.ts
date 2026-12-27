/** Mots du journal pour les comptes, les rôles et les équipes. Ceux des modules viennent de leur dossier. */
import type { TableDuJournal } from "@/lib/journal";
import { nommerLaPortee } from "@/lib/portees";
import { JOURNAUX } from "@/modules/registre";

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
  // Pas une table : ce que fait « kora-wrapper », sur le serveur, hors de l'application.
  { table: "serveur", titre: "Serveur", auteur: "L'administrateur du serveur", champs: {} },
];
