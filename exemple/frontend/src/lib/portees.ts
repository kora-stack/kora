/**
 * Portée d'un droit : pour quels éléments il vaut.
 *
 * Un rôle peut donner « Voir les factures » pour toutes, pour celles de l'équipe, ou seulement
 * pour celles que la personne a ajoutées. PostgreSQL applique ces règles ; ici, on les montre.
 */
import type { Limite, Suivi } from "@/contrats/commun";

/** Portée d'un droit. */
export type Portee = Limite["portee"] | "toutes";

/** Les portées, de la plus petite à la plus grande, avec les mots qui les montrent. */
const PORTEES = [
  ["siennes", "Seulement les siens"],
  ["equipe", "Ceux de son équipe"],
  ["toutes", "Tous les éléments"],
] as const satisfies readonly (readonly [Portee, string])[];

const RANGS: readonly Portee[] = PORTEES.map(([portee]) => portee);

/**
 * Donne les mots d'une portée, à montrer après un droit.
 *
 * @param portee - La portée.
 * @returns Par exemple « Ceux de son équipe ».
 */
export function nommerLaPortee(portee: Portee): string {
  return PORTEES[RANGS.indexOf(portee)]?.[1] ?? portee;
}

/**
 * Donne les portées que l'on peut choisir, la plus grande d'abord.
 *
 * @param permise - La plus grande que l'on peut donner : la sienne.
 * @returns La valeur et le texte de chacune, pour une liste déroulante.
 */
export function choixDePortees(permise: Portee): (readonly [Portee, string])[] {
  return PORTEES.slice(0, RANGS.indexOf(permise) + 1).reverse();
}

/**
 * Lit la portée d'un droit dans une liste de limites.
 *
 * @param limites - Les limites d'un rôle ou d'une personne.
 * @param droit - Nom du droit, comme « factures.lire ».
 * @returns Sa portée. « toutes » s'il n'est pas limité.
 */
export function porteeDe(limites: readonly Limite[], droit: string): Portee {
  return limites.find((limite) => limite.droit === droit)?.portee ?? "toutes";
}

/**
 * Garde la plus petite de deux portées.
 *
 * @param une - Une portée.
 * @param autre - Une autre.
 * @returns La plus petite.
 */
export function plusPetite(une: Portee, autre: Portee): Portee {
  return RANGS.indexOf(une) < RANGS.indexOf(autre) ? une : autre;
}

/**
 * Dit si une portée comprend un élément.
 *
 * @param portee - La portée.
 * @param suivi - Le suivi de l'élément, tel que l'API le donne.
 * @returns Vrai si le droit vaut pour cet élément.
 */
export function comprend(portee: Portee, suivi: Pick<Suivi, "a_qui">): boolean {
  if (portee === "toutes") return true;
  return suivi.a_qui === "moi" || (portee === "equipe" && suivi.a_qui === "equipe");
}
