import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * Réunit des classes Tailwind en une seule chaîne.
 *
 * Quand deux classes se contredisent, la dernière l'emporte. Un composant peut
 * ainsi laisser son appelant modifier son aspect.
 *
 * @param classes - Classes, listes de classes ou conditions ; ce qui est faux est
 * ignoré.
 * @returns La valeur à donner à `className`.
 * @example
 * ```ts
 * cn("px-2 text-sm", actif && "font-bold", "px-4"); // "text-sm font-bold px-4"
 * ```
 */
export function cn(...classes: ClassValue[]) {
  return twMerge(clsx(classes));
}
