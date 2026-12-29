import type { AideDuModule } from "@/lib/aide";
import type { EntreeDeMenu } from "@/lib/menu";
import {
  APPLICATION,
  DONNEES_PERSONNELLES,
  EQUIPES,
  JOURNAL,
  ROLES,
  TRAVAUX,
  UTILISATEURS,
  VALIDATION,
} from "@/lib/navigation";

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
    titre: "Pas de connexion",
    dit: "Si cette page s'affiche, votre appareil ne joint plus le serveur. Ce qui est enregistré ne risque rien, et la page revient seule avec le réseau.",
  },
  {
    titre: "Mode secours",
    dit: "Si un bandeau dit que la base est arrêtée, vous pouvez encore lire certaines pages, mais rien enregistrer. Tout revient seul.",
  },
];

/** Ce que chacun fait dans « Mon compte ». */
export const MON_COMPTE: readonly string[] = [
  "Changer votre mot de passe.",
  "Ajouter une clé d'accès : vous entrez ensuite avec votre empreinte, votre visage ou votre téléphone, sans rien taper.",
  "Activer la double authentification : à chaque connexion, votre téléphone donne un code. Gardez les codes de secours : chacun remplace une fois le téléphone.",
  "Installer l'application sur votre téléphone ou votre ordinateur, si la page le propose : elle s'ouvre alors par son icône.",
  "Voir où votre compte est ouvert, et déconnecter un appareil perdu.",
];

/**
 * Donne l'aide des pages « À valider » et « Circuits ».
 *
 * @param modules - Les modules de l'application.
 * @param peut - Dit si la personne a un droit.
 * @returns L'aide, ou rien si aucun module que la personne peut ouvrir ne suit un circuit.
 */
export function aideDeLaValidation(
  modules: readonly EntreeDeMenu[],
  peut: (droit: string) => boolean,
): AideDuModule[] {
  const suivis = modules.filter(({ circuit, droit }) => circuit && peut(droit));
  const droit = suivis[0]?.droit;
  if (droit === undefined) return [];
  const regler = suivis.find(({ circuit }) => circuit && peut(circuit.regler))?.circuit?.regler;
  return [
    {
      adresse: VALIDATION,
      titre: "À valider",
      droit,
      resume: `Ce qui attend votre accord : ${suivis.map(({ titre }) => titre).join(", ")}.`,
      gestes: [
        {
          dit: "Ouvrir une demande, puis la valider, la renvoyer pour correction ou la refuser",
          droit,
        },
        ...(regler
          ? [{ dit: "Régler qui valide, et l'essayer, dans la page « Circuits »", droit: regler }]
          : []),
      ],
      aSavoir: [
        "Ce qui est envoyé, puis validé ou refusé, ne se modifie plus. Renvoyé, repris ou rouvert, il redevient modifiable.",
        "Vous pouvez reprendre votre demande tant que personne n'a décidé.",
        "Vous vous absentez ? Choisissez dans « Mon compte » qui valide à votre place.",
        "Renvoyer et refuser demandent d'écrire pourquoi.",
      ],
    },
  ];
}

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
    aSavoir: [
      "Un lien ne sert qu'une fois, et n'est montré qu'une fois.",
      "Si l'application envoie des e-mails, le lien part aussi par e-mail, et chacun peut en demander un avec « Mot de passe oublié ? ».",
    ],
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
  {
    adresse: DONNEES_PERSONNELLES,
    titre: "Données personnelles",
    droit: "donnees-personnelles.chercher",
    resume: "Tout ce que l'application sait d'une personne, quand elle le demande.",
    gestes: [
      {
        dit: "Chercher une personne dans tous les modules, corbeille comprise",
        droit: "donnees-personnelles.chercher",
      },
      {
        dit: "Télécharger ses fiches et ses fichiers, pour les lui remettre",
        droit: "donnees-personnelles.chercher",
      },
      {
        dit: "Effacer ses fiches cochées, pour toujours",
        droit: "donnees-personnelles.effacer",
      },
    ],
    aSavoir: [
      "Deux personnes portent parfois le même nom : vérifiez chaque fiche avant de la cocher.",
      "Effacer vide le nom, le téléphone et les fichiers de la personne. Le reste, comme un montant, ne change pas.",
    ],
  },
  {
    adresse: TRAVAUX,
    titre: "Travaux",
    droit: "travaux.suivre",
    resume: "Ce que l'application fait seule, en arrière-plan : un rappel, un bilan chaque matin.",
    gestes: [
      { dit: "Voir ce qui n'a pas pu se faire, et pourquoi", droit: "travaux.suivre" },
      { dit: "Relancer un travail, ou y renoncer", droit: "travaux.suivre" },
    ],
    aSavoir: [
      "Un travail qui échoue recommence seul plusieurs fois avant d'attendre votre décision.",
      "Un travail en retard de plus d'un jour attend votre accord : un vieux rappel gênerait.",
    ],
  },
  {
    adresse: APPLICATION,
    titre: "Application",
    droit: "installable.regler",
    resume: "L'icône de l'application sur les téléphones et les ordinateurs où elle est installée.",
    gestes: [
      { dit: "Mettre l'icône de votre maison, comme votre logo", droit: "installable.regler" },
      { dit: "Revenir à celle fournie avec l'application", droit: "installable.regler" },
    ],
    aSavoir: [
      "Un appareil où l'application est déjà installée garde souvent l'ancienne icône : retirez-la, puis installez-la de nouveau.",
    ],
  },
];
