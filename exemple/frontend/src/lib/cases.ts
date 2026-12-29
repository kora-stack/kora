/**
 * Cases où cocher plusieurs choix d'un même champ : comment un formulaire les garde.
 */

/**
 * Donne le nom d'une case de `PlusieursChoix` dans son formulaire. Chacune a le sien : un brouillon
 * et `lireSaisie` retrouvent ainsi lesquelles sont cochées.
 *
 * @param champ - Nom du champ, comme « allergies ».
 * @param code - Le choix, comme « lait ».
 * @returns Par exemple « allergies=lait ».
 */
export function nomDeLaCase(champ: string, code: string): string {
  return `${champ}=${code}`;
}
