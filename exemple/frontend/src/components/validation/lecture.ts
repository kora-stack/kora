import { useCallback, useEffect, useRef, useState } from "react";

import { ErreurApi, lire } from "@/lib/api";

/**
 * Lit une adresse de l'API à l'ouverture d'une fenêtre, et la relit quand on le demande.
 *
 * @typeParam Reponse - Forme de la réponse, d'après le contrat.
 * @param adresse - L'adresse.
 * @returns `lue`, la réponse, absente tant qu'elle n'est pas là ; `panne`, la raison du dernier
 * échec ; `relire`, qui redemande, abandonne la demande d'avant et garde à l'écran ce qui y est.
 */
// eslint-disable-next-line @typescript-eslint/no-unnecessary-type-parameters -- le type vient du contrat, comme pour « lire »
export function useLecture<Reponse>(adresse: string) {
  const [lue, setLue] = useState<Reponse>();
  const [panne, setPanne] = useState<string>();

  const enCours = useRef<AbortController>(undefined);

  const relire = useCallback(() => {
    // Une réponse lente à une demande d'avant ne remplace jamais la dernière.
    enCours.current?.abort();
    const controle = new AbortController();
    enCours.current = controle;
    const { signal } = controle;
    return lire<Reponse>(adresse, signal).then(
      (reponse) => {
        if (signal.aborted) return;
        setPanne(undefined);
        setLue(reponse);
      },
      (refus: unknown) => {
        if (signal.aborted) return;
        if (!(refus instanceof ErreurApi)) throw refus;
        setPanne(refus.message);
      },
    );
  }, [adresse]);
  useEffect(() => {
    void relire();
    return () => {
      enCours.current?.abort();
    };
  }, [relire]);

  return { lue, panne, relire };
}
