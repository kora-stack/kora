/**
 * Ce que la page d'accueil montre d'un module : combien d'éléments, les derniers, et de quoi en
 * ajouter un.
 *
 * Chaque dossier de src/modules/ en donne une, sous le nom `TUILE`, dans son fichier tuile.ts.
 * `kora gen` les réunit dans src/modules/registre.ts. Sans ce fichier, la tuile du module n'a que
 * son titre.
 *
 * @typeParam Element - Ce que la liste du module contient, d'après le contrat.
 * @example
 * ```ts
 * export const TUILE: TuileDuModule<contrat.Facture> = {
 *   adresse: MENU.adresse,
 *   api: "/api/factures",
 *   nommer: (facture) => `${facture.numero}, ${facture.noms.client}`,
 *   vide: "Aucune facture.",
 *   ajouter: { texte: "Ajouter une facture", droit: "factures.ajouter" },
 * };
 * ```
 */
export interface TuileDuModule<Element> {
  /** Chemin de la page du module, comme dans son menu.ts. */
  adresse: string;
  /**
   * Route de sa liste, qui prend `nombre`, et rend `total` et `elements`, le dernier ajouté d'abord.
   * Elle ne compte que ce que la personne a le droit de voir.
   */
  api: string;
  /** Écrit un élément sur une ligne, comme on le lit. */
  nommer: (element: Element) => string;
  /** Ce que dit la tuile quand il n'y a rien. */
  vide: string;
  /**
   * Bouton qui ouvre la page avec une saisie prête, et le droit qu'il demande. Absent si l'on
   * n'ajoute rien à la main.
   */
  ajouter?: { texte: string; droit: string };
}

/** Mot de l'adresse qui demande d'ouvrir la saisie d'un nouvel élément : `/factures/?ajouter`. */
export const AJOUTER = "ajouter";
