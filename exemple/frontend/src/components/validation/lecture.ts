import { useCallback, useEffect, useState } from "react";

import { ErreurApi, lire } from "@/lib/api";

/**
 * Lit une adresse de l'API à l'ouverture d'une fenêtre, et la relit quand on le demande.
 *
 * @typeParam Reponse - Forme de la réponse, d'après le contrat.
 * @param adresse - L'adresse.
 * @returns `lue`, la réponse, absente tant qu'elle n'est pas là ; `panne`, la raison du dernier
 * échec ; `relire`, qui redemande et garde à l'écran ce qui y est.
 */
// eslint-disable-next-line @typescript-eslint/no-unnecessary-type-parameters -- le type vient du contrat, comme pour « lire »
export function useLecture<Reponse>(adresse: string) {
  const [lue, setLue] = useState<Reponse>();
  const [panne, setPanne] = useState<string>();

  const relire = useCallback(
    (abandon?: AbortSignal) =>
      lire<Reponse>(adresse, abandon).then(
        (reponse) => {
          if (abandon?.aborted) return;
          setPanne(undefined);
          setLue(reponse);
        },
        (refus: unknown) => {
          if (abandon?.aborted) return;
          if (!(refus instanceof ErreurApi)) throw refus;
          setPanne(refus.message);
        },
      ),
    [adresse],
  );
  useEffect(() => {
    const controle = new AbortController();
    void relire(controle.signal);
    return () => {
      controle.abort();
    };
  }, [relire]);

  return { lue, panne, relire: () => relire() };
}
