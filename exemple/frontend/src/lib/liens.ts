/**
 * Noms des éléments désignés par un champ, comme le client d'une facture ou ses fichiers.
 *
 * L'API reçoit un identifiant, et la personne lit un nom. Une saisie qui n'est pas encore
 * enregistrée n'a que l'identifiant : ce fichier se souvient du nom qui était à l'écran.
 */

/** Les noms vus depuis que la page est ouverte, par identifiant. */
const NOMS = new Map<string, string>();

/**
 * Donne le nom sous lequel un formulaire garde le texte d'un lien. Son identifiant est sous le nom
 * du champ.
 *
 * @param champ - Nom du champ dans le contrat.
 * @returns Le nom. Aucun champ d'un contrat ne contient « : ».
 */
export function nomDuLien(champ: string): string {
  return `${champ}:nom`;
}

/**
 * Se souvient du nom d'un élément.
 *
 * @param id - Son identifiant.
 * @param nom - Son nom à l'écran.
 */
export function retenirNom(id: string, nom: string) {
  NOMS.set(id, nom);
}

/**
 * Donne le nom d'un élément désigné.
 *
 * @param id - Son identifiant.
 * @param connu - Son nom, si l'API vient de le donner.
 * @returns Le nom, ou « (inconnu) » s'il n'a jamais été vu.
 * @example
 * ```ts
 * nommerLien(facture.client, facture.noms.client); // « Kouassi »
 * ```
 */
export function nommerLien(id: string, connu?: string | null): string {
  if (connu) retenirNom(id, connu);
  return NOMS.get(id) ?? "(inconnu)";
}

/**
 * Donne les noms des fichiers d'un champ, pour comparer deux saisies.
 *
 * @param ids - Leurs identifiants. `null` ou absent : la personne ne peut pas les voir.
 * @param connus - Les fichiers, si l'API vient de les donner.
 * @returns Les noms, ou « (vide) ».
 * @example
 * ```ts
 * nommerFichiers(facture.scan, facture.joints.scan); // « page 1.pdf, page 2.pdf »
 * ```
 */
export function nommerFichiers(
  ids: readonly string[] | null | undefined,
  connus?: readonly { id: string; nom: string }[] | null,
): string {
  for (const { id, nom } of connus ?? []) retenirNom(id, nom);
  return ids?.map((id) => nommerLien(id)).join(", ") || "(vide)";
}
