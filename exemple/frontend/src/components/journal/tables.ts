/** Mots du journal pour les comptes et les rôles. Ceux des modules viennent de leur dossier. */
import type { TableDuJournal } from "@/lib/journal";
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
  { table: "droits_des_roles", titre: "Rôles", champs: { role_id: null, droit: null } },
];
