/**
 * Lignes d'un élément, comme les billets d'une réservation : ce qu'un formulaire en garde, et
 * comment une liste les montre.
 */

/** Noms montrés dans une liste, au plus. Au-delà, un nombre suffit. */
const MONTREES = 5;

/**
 * Écrit dans un champ de formulaire quelles lignes il contient. Leurs valeurs ont chacune leur
 * champ : « billets.0.place ».
 *
 * @param ids - Leurs identifiants, dans l'ordre. Vide pour une ligne neuve.
 * @returns Le texte. Vide s'il n'y en a pas.
 */
export function ecrireLignes(ids: readonly string[]): string {
  return ids.length === 0 ? "" : JSON.stringify(ids);
}

/**
 * Relit ce que {@link ecrireLignes} a écrit.
 *
 * @param texte - Le texte.
 * @returns Les identifiants, dans l'ordre.
 */
export function lireLignes(texte: string): string[] {
  return texte === "" ? [] : (JSON.parse(texte) as string[]);
}

/**
 * Résume des lignes dans une liste d'éléments.
 *
 * @param noms - Ce qui nomme chacune, dans l'ordre.
 * @returns Par exemple « A12, A13 », ou `null` s'il n'y en a pas.
 * @example
 * ```ts
 * resumerLignes(reservation.billets.map((billet) => billet.place));
 * ```
 */
export function resumerLignes(noms: readonly string[]): string | null {
  if (noms.length === 0) return null;
  const montres = noms.slice(0, MONTREES).join(", ");
  const reste = noms.length - MONTREES;
  return reste > 0 ? `${montres} et ${String(reste)} de plus` : montres;
}
