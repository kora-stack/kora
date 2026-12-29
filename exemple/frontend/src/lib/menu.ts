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

/** Menus en bas d'un téléphone, sans compter « Plus » : au-delà, le pouce en touche deux. */
export const MENUS_DU_BAS = 4;

/**
 * Choisit les menus à mettre en bas d'un téléphone.
 *
 * Il part de ce que la personne peut déjà ouvrir : une page choisie par le développeur mais
 * interdite à la personne laisse sa place à la suivante.
 *
 * @param permises - Les pages de la personne, dans l'ordre du menu.
 * @param voulues - Adresses choisies par le développeur (MENUS_DU_TELEPHONE, dans app/projet.py).
 * @param autres - Pages hors du menu que le développeur peut choisir aussi, comme « Mon compte ».
 * @returns Les pages du bas, quatre au plus, et celles que « Plus » doit montrer.
 * @example
 * ```ts
 * choisirLesMenus([accueil, clients, agenda], ["/agenda/"]).bas; // [agenda, accueil, clients]
 * ```
 */
export function choisirLesMenus<Page extends Pick<EntreeDeMenu, "adresse">>(
  permises: readonly Page[],
  voulues: readonly string[],
  autres: readonly Page[] = [],
): { bas: Page[]; plus: Page[] } {
  const connues = [...permises, ...autres];
  const choisies = voulues.flatMap(
    (voulue) => connues.find((page) => page.adresse === voulue) ?? [],
  );
  const bas = [...new Set([...choisies, ...permises])].slice(0, MENUS_DU_BAS);
  return { bas, plus: permises.filter((page) => !bas.includes(page)) };
}

/** Pages réunies sous un même nom dans la barre de menu. */
export interface Rubrique<Page = EntreeDeMenu> {
  /** Son nom, vide pour les pages qui n'en ont pas. */
  titre: string;
  /** Ses pages. */
  pages: Page[];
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
export function ranger<Page extends Pick<EntreeDeMenu, "rubrique">>(
  entrees: readonly Page[],
): Rubrique<Page>[] {
  const noms = new Set(entrees.map(({ rubrique }) => rubrique ?? ""));
  // Un texte vide passe avant tous les autres.
  return [...noms]
    .sort((a, b) => a.localeCompare(b, "fr"))
    .map((titre) => ({
      titre,
      pages: entrees.filter(({ rubrique }) => (rubrique ?? "") === titre),
    }));
}
