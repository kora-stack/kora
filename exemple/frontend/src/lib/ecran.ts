/** Ce que la page sait de l'écran où elle est ouverte. */
import { useSyncExternalStore } from "react";

/** Écran d'un téléphone tenu debout : la largeur « sm » de Tailwind. */
const TELEPHONE = "(width < 40rem)";

/**
 * Pose une question sur l'écran, écrite comme dans une feuille de style.
 *
 * @param question - La question, comme « (width < 40rem) ».
 * @returns Vrai si l'écran y répond oui. Faux dans un test, où il n'y a pas d'écran.
 */
export function convient(question: string): boolean {
  return "matchMedia" in window && window.matchMedia(question).matches;
}

/**
 * Suit la largeur de l'écran, pour React.
 *
 * @param ecoute - Appelée quand l'écran devient étroit, ou cesse de l'être.
 * @returns De quoi arrêter.
 */
function suivre(ecoute: () => void) {
  if (!("matchMedia" in window)) return () => undefined;
  const ecran = window.matchMedia(TELEPHONE);
  ecran.addEventListener("change", ecoute);
  return () => {
    ecran.removeEventListener("change", ecoute);
  };
}

/**
 * Dit si la page est ouverte sur un écran étroit, comme celui d'un téléphone.
 *
 * @returns Vrai sous 640 points de large.
 * @example
 * ```tsx
 * return useTelephone() ? <MenuDuBas … /> : <Liens … />;
 * ```
 */
export function useTelephone(): boolean {
  return useSyncExternalStore(
    suivre,
    () => convient(TELEPHONE),
    () => false,
  );
}
