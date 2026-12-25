/**
 * Page d'un module, telle que la barre de menu la montre.
 *
 * Chaque dossier de src/modules/ en donne une, sous le nom `MENU`, dans son fichier
 * menu.ts. `kora gen` les réunit dans src/modules/registre.ts.
 *
 * @example
 * ```ts
 * export const MENU: EntreeDeMenu = {
 *   adresse: "/factures/",
 *   titre: "Factures",
 *   droit: "factures.lire",
 * };
 * ```
 */
export interface EntreeDeMenu {
  /** Chemin de la page, entre deux barres. */
  adresse: string;
  /** Texte du lien. */
  titre: string;
  /** Droit sans lequel le lien n'est pas montré. */
  droit: string;
}
