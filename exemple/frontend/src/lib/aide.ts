import type { EntreeDeMenu } from "@/lib/menu";

/**
 * Ce que la page « Aide » dit d'une page de l'application, à qui peut l'ouvrir.
 *
 * Chaque dossier de src/modules/ en donne une, sous le nom `AIDE`, dans son fichier aide.ts.
 * `kora gen` les réunit dans src/modules/registre-aide.ts. Sans ce fichier, la page « Aide » ne parle pas
 * du module.
 *
 * Écrivez-la pour la personne qui s'en sert, pas pour un développeur.
 *
 * @example
 * ```ts
 * export const AIDE: AideDuModule = {
 *   ...MENU,
 *   resume: "Les factures envoyées aux familles.",
 *   gestes: [{ dit: "Ajouter une facture", droit: "factures.ajouter" }],
 *   champs: [{ nom: "Montant", dit: "La somme à payer, en francs CFA." }],
 *   aSavoir: ["Une facture réglée ne se change plus."],
 * };
 * ```
 */
export interface AideDuModule extends EntreeDeMenu {
  /** À quoi sert la page, en une phrase. */
  resume: string;
  /** Ce qu'on y fait. Chaque geste n'est montré qu'à qui a son droit. */
  gestes: readonly { dit: string; droit: string }[];
  /** Ce qu'il faut mettre dans chaque champ. Un champ réservé n'est montré qu'à qui a son droit. */
  champs?: readonly { nom: string; dit: string; droit?: string }[];
  /** Règles à connaître, que l'écran ne dit pas. */
  aSavoir?: readonly string[];
}

/**
 * Donne le nom d'une page dans l'adresse de l'aide : `/aide/#factures`.
 *
 * @param adresse - Chemin de la page, comme « /factures/ ». Une page rangée dessous, comme sa
 *   corbeille, a le même nom qu'elle.
 * @returns Son nom, sans barre ; vide pour l'accueil.
 */
export function ancreDe(adresse: string): string {
  return adresse.split("/")[1] ?? "";
}
