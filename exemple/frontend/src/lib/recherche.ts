/**
 * Mots cherchés dans une page, et adresse d'un élément trouvé.
 *
 * Dans les données, c'est PostgreSQL qui cherche : voir backend/app/base/recherche.py.
 */

/** Mot de l'adresse qui ne montre qu'un élément d'une liste : `/clients/?voir=<identifiant>`. */
export const VOIR = "voir";

/** Forme d'un identifiant. Rien d'autre ne part vers l'API : l'adresse d'une page s'écrit à la main. */
const IDENTIFIANT = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/**
 * Retire les accents et les majuscules d'un texte.
 *
 * @param texte - Le texte.
 * @returns Le même, prêt à être comparé.
 */
function sansAccent(texte: string): string {
  return texte
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replaceAll("œ", "oe")
    .replaceAll("æ", "ae")
    .replaceAll("’", "'");
}

/**
 * Dit si un titre contient tous les mots cherchés, dans n'importe quel ordre.
 *
 * @param titre - Le titre, comme « Équipes ».
 * @param recherche - Ce que la personne a tapé. Vide : tout convient.
 * @returns Vrai s'il les contient.
 * @example
 * ```ts
 * contient("Équipes", "equi"); // true
 * ```
 */
export function contient(titre: string, recherche: string): boolean {
  const propre = sansAccent(titre);
  return sansAccent(recherche)
    .split(/\s+/)
    .every((mot) => propre.includes(mot));
}

/**
 * Donne l'adresse qui ne montre qu'un élément d'une liste.
 *
 * Elle ne contient que l'identifiant : un nom resterait dans l'historique du navigateur.
 *
 * @param page - Page de la liste, comme « /clients/ ».
 * @param id - Identifiant de l'élément.
 * @returns L'adresse.
 */
export function adresseDe(page: string, id: string): string {
  return `${page}?${VOIR}=${id}`;
}

/**
 * Lit dans l'adresse l'élément à montrer seul.
 *
 * @param recherche - Partie « ?… » de l'adresse, comme `location.search`.
 * @returns Son identifiant, ou rien s'il n'y en a pas de valable.
 */
export function lireVoir(recherche: string): string | undefined {
  const id = new URLSearchParams(recherche).get(VOIR) ?? "";
  return IDENTIFIANT.test(id) ? id : undefined;
}
