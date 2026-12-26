/** Nombres de lignes que la personne peut choisir. */
export const NOMBRES = [20, 50, 100] as const;

/** Nombre de lignes au départ, et celui que l'API donne sans demande : PAR_PAGE, dans listes.py. */
export const HABITUEL = 50;

/** Plus grand numéro de page que l'API accepte. */
const DERNIERE = 1_000_000;

/** Endroit où se trouve la personne dans une liste. */
export interface Place {
  /** Numéro de la page, à partir de 1. */
  page: number;
  /** Nombre de lignes par page. */
  nombre: number;
}

/**
 * Nomme les deux valeurs d'une liste dans l'adresse.
 *
 * @param nom - Nom de la liste, s'il y en a plusieurs sur la page.
 * @returns Le nom de la page, puis celui du nombre de lignes.
 */
const noms = (nom?: string) => {
  const debut = nom ? `${nom}-` : "";
  return [`${debut}page`, `${debut}lignes`] as const;
};

/**
 * Lit un numéro de page écrit par une personne.
 *
 * @param texte - Ce qu'elle a écrit, dans l'adresse ou dans un champ.
 * @returns Le numéro, ou rien si ce n'en est pas un.
 */
export function lireLaPage(texte: string): number | undefined {
  // « 2 000 », comme la liste l'écrit elle-même.
  const propre = texte.replace(/\s/g, "");
  if (!/^\d+$/.test(propre) || Number(propre) < 1) return undefined;
  return Math.min(Number(propre), DERNIERE);
}

/**
 * Lit dans l'adresse où se trouve la personne dans une liste.
 *
 * @param recherche - Partie « ?… » de l'adresse, comme `location.search`.
 * @param nom - Nom de la liste, s'il y en a plusieurs sur la page.
 * @returns La place. Ce qui manque ou ne convient pas prend sa valeur de départ.
 * @example
 * ```ts
 * lirePlace("?page=40&lignes=100"); // { page: 40, nombre: 100 }
 * ```
 */
export function lirePlace(recherche: string, nom?: string): Place {
  const valeurs = new URLSearchParams(recherche);
  const [page, lignes] = noms(nom);
  return {
    page: lireLaPage(valeurs.get(page) ?? "") ?? 1,
    nombre: NOMBRES.find((nombre) => String(nombre) === valeurs.get(lignes)) ?? HABITUEL,
  };
}

/**
 * Écrit dans l'adresse où se trouve la personne : la recharger ou y revenir mène au même endroit.
 *
 * L'historique ne grandit pas : « Retour » quitte la liste, au lieu d'en remonter les pages une à
 * une. Les autres valeurs de l'adresse restent.
 *
 * @param place - La place. Une valeur de départ n'est pas écrite.
 * @param nom - Nom de la liste, s'il y en a plusieurs sur la page.
 */
export function ecrirePlace(place: Place, nom?: string) {
  const valeurs = new URLSearchParams(location.search);
  const [page, lignes] = noms(nom);
  if (place.page > 1) valeurs.set(page, String(place.page));
  else valeurs.delete(page);
  if (place.nombre === HABITUEL) valeurs.delete(lignes);
  else valeurs.set(lignes, String(place.nombre));
  const suite = valeurs.toString();
  history.replaceState(null, "", location.pathname + (suite && `?${suite}`) + location.hash);
}
