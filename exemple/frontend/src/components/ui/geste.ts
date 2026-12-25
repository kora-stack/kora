import { useRef, useState } from "react";

import { ErreurApi } from "@/lib/api";

/**
 * Suit un geste fait par un bouton : son erreur à montrer, et un seul à la fois.
 *
 * Un formulaire n'en a pas besoin : `Formulaire` le fait déjà.
 *
 * @returns `faire`, qui lance un geste, sauf si un autre est en route ; `erreur`, le
 * message du dernier échec ; `occupe`, vrai pendant un geste, à donner à « aria-disabled ».
 * « disabled » ferait perdre sa place à qui navigue au clavier.
 */
export function useGeste() {
  const enCours = useRef(false);
  const [erreur, setErreur] = useState<string>();
  const [occupe, setOccupe] = useState(false);

  /**
   * Lance un geste et retient son erreur.
   *
   * @param geste - La demande à faire.
   */
  async function lancer(geste: () => Promise<void>) {
    if (enCours.current) return;
    enCours.current = true;
    setErreur(undefined);
    setOccupe(true);
    try {
      await geste();
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setErreur(refus.message);
    } finally {
      enCours.current = false;
      setOccupe(false);
    }
  }

  return { faire: (geste: () => Promise<void>) => void lancer(geste), erreur, occupe };
}
