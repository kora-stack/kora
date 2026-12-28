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
  /**
   * Le circuit de validation que suit ce module, avec le droit de le régler. Il ajoute « À valider »
   * au menu, et « Circuits » pour qui a ce droit.
   */
  circuit?: { regler: string };
  /**
   * Nom du groupe où ranger le lien, comme « Billetterie ». Les modules du même nom y sont ensemble.
   * Absent : le lien est seul, avant les groupes.
   */
  rubrique?: string;
}

/** Pages réunies sous un même nom dans la barre de menu. */
export interface Rubrique {
  /** Son nom, vide pour les pages qui n'en ont pas. */
  titre: string;
  /** Ses pages. */
  pages: EntreeDeMenu[];
}

/**
 * Range des pages par rubrique : d'abord celles qui n'en ont pas, puis les rubriques, par ordre
 * alphabétique. Dans chacune, les pages gardent l'ordre où elles sont données.
 *
 * @param entrees - Les pages à ranger.
 * @returns Les rubriques qui ont au moins une page.
 * @example
 * ```ts
 * ranger(MODULES.filter(({ droit }) => peut(droit)));
 * // [{ titre: "", pages: [clients] }, { titre: "Billetterie", pages: [reservations] }]
 * ```
 */
export function ranger(entrees: readonly EntreeDeMenu[]): Rubrique[] {
  const noms = new Set(entrees.map(({ rubrique }) => rubrique ?? ""));
  // Un texte vide passe avant tous les autres.
  return [...noms]
    .sort((a, b) => a.localeCompare(b, "fr"))
    .map((titre) => ({
      titre,
      pages: entrees.filter(({ rubrique }) => (rubrique ?? "") === titre),
    }));
}
