/**
 * Texte qui suit une forme, comme une plaque : « AA-000-AA ».
 *
 * Dans une forme, « A » est une lettre et « 0 » un chiffre. Le reste s'écrit tel quel : « CI-0000 »
 * commence toujours par « CI ». L'API a la même règle, dans « backend/app/formes.py » : changez les
 * deux ensemble.
 */

/**
 * Ce qui sépare les groupes, et ce qu'un copier-coller laisse sans que rien le montre. Une personne
 * l'oublie, ou écrit un autre tiret : il ne compte pas.
 */
const SEPARATEURS =
  /[ \t\u00a0\u00ad\u2009\u200b-\u200f\u2010-\u2015\u202a-\u202f\u2060\u2212\ufeff./_#-]/gu;

/**
 * Dit si un signe va à une place d'une forme.
 *
 * @param place - La place : « A », « 0 », ou un signe écrit tel quel.
 * @param signe - Le signe saisi, en majuscule.
 * @returns Vrai s'il y va.
 */
function admet(place: string, signe: string): boolean {
  if (place === "A") return /^[A-Z]$/.test(signe);
  if (place === "0") return /^[0-9]$/.test(signe);
  return place === signe;
}

/**
 * Écrit un texte comme sa forme le demande.
 *
 * Seuls les lettres et les chiffres comptent, dans l'ordre : deux écritures d'une même plaque
 * donnent la même valeur. Une lettre va de A à Z, sans accent.
 *
 * @param texte - Ce qui a été saisi.
 * @param forme - La forme, comme « AA-000-AA ».
 * @returns Le texte en majuscules, avec les séparateurs de la forme, ou `null` s'il ne la suit pas.
 * @example
 * ```ts
 * lireUneForme("ab 123 cd", "AA-000-AA"); // « AB-123-CD »
 * ```
 */
export function lireUneForme(texte: string, forme: string): string | null {
  const nu = texte.replaceAll(SEPARATEURS, "");
  // D'abord l'alphabet : la majuscule de « ß » s'écrit « SS ».
  if (!/^[A-Za-z0-9]+$/.test(nu)) return null;
  const signes = Array.from(nu.toUpperCase());
  const places = Array.from(forme.replaceAll(SEPARATEURS, ""));
  if (signes.length !== places.length) return null;
  if (!signes.every((signe, rang) => admet(places[rang] ?? "", signe))) return null;
  return forme.replaceAll(/[A-Z0-9]/g, () => signes.shift() ?? "");
}

/**
 * Donne une valeur d'une forme, pour montrer à une personne quoi écrire.
 *
 * @param forme - La forme, comme « AA-000-AA ».
 * @returns La valeur, comme « AB-123-CD » : les lettres et les chiffres s'y suivent.
 */
export function exempleDeForme(forme: string): string {
  let lettres = 0;
  let chiffres = 0;
  return forme.replaceAll(/[A0]/g, (place) =>
    place === "A" ? String.fromCharCode(65 + (lettres++ % 26)) : String(++chiffres % 10),
  );
}

/**
 * Dit quoi écrire, quand ce qui a été saisi ne suit pas la forme. L'API a la même phrase.
 *
 * @param forme - La forme, comme « AA-000-AA ».
 * @returns Par exemple « Écrivez-le comme AB-123-CD : 2 lettres, 3 chiffres, 2 lettres. »
 */
export function direLaForme(forme: string): string {
  const groupes = [...forme.matchAll(/A+|0+|[B-Z1-9]+/g)].map(([groupe]) => {
    const nom = { A: "lettre", "0": "chiffre" }[groupe[0] ?? ""];
    if (nom === undefined) return `« ${groupe} »`;
    return `${String(groupe.length)} ${nom}${groupe.length > 1 ? "s" : ""}`;
  });
  return `Écrivez-le comme ${exempleDeForme(forme)} : ${groupes.join(", ")}.`;
}
