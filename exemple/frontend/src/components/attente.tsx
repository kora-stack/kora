"use client";

import { lazy, Suspense, useEffect, useState } from "react";

/** Attente, en millisecondes, avant de montrer le griot. */
export const DELAI_DU_GRIOT = 500;

/**
 * Annonce l'attente aux lecteurs d'écran, sans rien montrer.
 *
 * @returns L'annonce.
 */
function Annonce() {
  return (
    <span role="status" className="sr-only">
      Chargement…
    </span>
  );
}

// Son dessin pèse autant que tout le code d'une page. Écrit dans chaque page, il
// allongerait l'attente qu'il accompagne : il n'est téléchargé que s'il sert.
const Griot = lazy(() =>
  import("@/components/kora/GriotChargeur").then(
    ({ GriotChargeur }) => ({ default: () => <GriotChargeur taille={160} /> }),
    // Sans réseau, mieux vaut une attente sans dessin qu'une page en erreur.
    () => ({ default: Annonce }),
  ),
);

/**
 * Fait patienter pendant une demande à l'API : rien ne se voit d'abord, puis le griot joue
 * si l'attente dure.
 *
 * @returns L'attente, toujours annoncée aux lecteurs d'écran.
 * @example
 * ```tsx
 * if (!factures) return <Attente />;
 * ```
 */
export function Attente() {
  const [longue, setLongue] = useState(false);
  useEffect(() => {
    const minuterie = setTimeout(() => {
      setLongue(true);
    }, DELAI_DU_GRIOT);
    return () => {
      clearTimeout(minuterie);
    };
  }, []);
  if (!longue) return <Annonce />;
  return (
    <Suspense fallback={<Annonce />}>
      <Griot />
    </Suspense>
  );
}
