/** Mots du journal pour les comptes et les rôles. Ceux des modules viennent de leur dossier. */
import type { TableDuJournal } from "@/lib/journal";
import { JOURNAUX } from "@/modules/registre";

/** Les tables que la page « Journal » sait lire : celles des modules d'abord. */
export const TABLES: TableDuJournal[] = [
  ...JOURNAUX,
  {
    table: "comptes",
    titre: "Utilisateurs",
    champs: {
      nom: ["Nom", "texte"],
      email: ["Adresse e-mail", "texte"],
      role: ["Rôle", { administrateur: "Administrateur", membre: "Membre", lecteur: "Lecteur" }],
      role_id: ["Rôle", "lien"],
      actif: ["Compte actif", "oui-non"],
      mot_de_passe: ["Mot de passe", "texte"],
      secret_du_code: ["Double authentification", "texte"],
    },
  },
  { table: "roles", titre: "Rôles", champs: { nom: ["Nom", "texte"], cree_le: null } },
  // Le nom du droit et celui du rôle sont déjà dans la phrase.
  { table: "droits_des_roles", titre: "Rôles", champs: { role_id: null, droit: null } },
];
