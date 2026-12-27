import type { AideDuModule } from "@/lib/aide";
import { EQUIPES, JOURNAL, ROLES, UTILISATEURS } from "@/lib/navigation";

/** Ce qui ne dépend pas d'une page. `recherche` marque ce qui demande d'en avoir une à ouvrir. */
export const PARTOUT: readonly { titre: string; dit: string; recherche?: true }[] = [
  {
    titre: "Trouver vite",
    recherche: true,
    dit: "Le bouton « Chercher », ou les touches Ctrl et K, mène à une page ou à une fiche de n'importe quel endroit. Les accents et les majuscules ne comptent pas.",
  },
  {
    titre: "Ne rien perdre",
    dit: "La saisie d'une fiche est gardée si vous quittez la page : rouvrez la même fiche, elle revient. « Annuler », « Se déconnecter » ou fermer l'onglet l'oublient.",
  },
  {
    titre: "À deux sur la même fiche",
    dit: "Si quelqu'un a changé une fiche pendant votre saisie, vous voyez les deux valeurs et vous choisissez.",
  },
  {
    titre: "Revenir sur une suppression",
    dit: "Une fiche supprimée va dans la corbeille de sa page. Qui a le droit de supprimer peut l'y reprendre, jusqu'à la date écrite à côté.",
  },
  {
    titre: "Mode secours",
    dit: "Si un bandeau dit que la base est arrêtée, vous pouvez encore lire certaines pages, mais rien enregistrer. Tout revient seul.",
  },
];

/** Ce que chacun fait dans « Mon compte ». */
export const MON_COMPTE: readonly string[] = [
  "Changer votre mot de passe.",
  "Activer la double authentification : à chaque connexion, votre téléphone donne un code. Gardez les codes de secours : chacun remplace une fois le téléphone.",
  "Voir où votre compte est ouvert, et déconnecter un appareil perdu.",
];

/** Les pages de Kora, dans l'ordre du menu. */
export const PAGES_DE_KORA: readonly AideDuModule[] = [
  {
    adresse: UTILISATEURS,
    titre: "Utilisateurs",
    droit: "comptes.gerer",
    resume: "Les personnes qui peuvent se connecter.",
    gestes: [
      { dit: "Inviter une personne, et lui envoyer son lien", droit: "comptes.gerer" },
      {
        dit: "Lui donner un ou plusieurs rôles, dont les droits s'ajoutent",
        droit: "comptes.gerer",
      },
      { dit: "Lui refaire un lien si elle a oublié son mot de passe", droit: "comptes.gerer" },
      {
        dit: "Désactiver son compte quand elle s'en va : ce qu'elle a fait reste",
        droit: "comptes.gerer",
      },
    ],
    aSavoir: ["Un lien ne sert qu'une fois, et n'est montré qu'une fois."],
  },
  {
    adresse: ROLES,
    titre: "Rôles",
    droit: "roles.gerer",
    resume: "Ce que chaque sorte de personne a le droit de faire.",
    gestes: [
      { dit: "Créer un rôle, comme « Comptable », et cocher ses droits", droit: "roles.gerer" },
      {
        dit: "Limiter un droit à ses propres fiches, ou à celles de l'équipe",
        droit: "roles.gerer",
      },
      { dit: "Revenir à une version d'avant", droit: "roles.gerer" },
    ],
    aSavoir: ["Avant d'enregistrer, la page dit qui perd quoi."],
  },
  {
    adresse: EQUIPES,
    titre: "Équipes",
    droit: "equipes.gerer",
    resume: "Qui travaille avec qui. Un droit limité à l'équipe s'appuie dessus.",
    gestes: [{ dit: "Créer une équipe, et choisir ses membres", droit: "equipes.gerer" }],
  },
  {
    adresse: JOURNAL,
    titre: "Journal",
    droit: "journal.lire",
    resume: "Qui a fait quoi, et quand. Rien ne s'y efface.",
    gestes: [
      { dit: "Filtrer par personne, par module ou par date", droit: "journal.lire" },
      { dit: "Voir la valeur d'avant et celle d'après", droit: "journal.lire" },
    ],
  },
];
