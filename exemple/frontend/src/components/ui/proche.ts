// Cette fonction surveille l'écran : elle s'exécute dans le navigateur.
"use client";

import { type RefObject, useEffect, useState } from "react";

/** Distance de l'écran, en pixels, à laquelle un élément est dit proche : il est prêt en arrivant. */
const AVANCE = 200;

/**
 * Dit si un élément de la page approche de l'écran.
 *
 * Pour ne demander à l'API ou au serveur que ce que la personne va voir. Une fois vrai, il le
 * reste : ce qui a été montré ne disparaît pas.
 *
 * @param element - L'élément, par sa `ref`.
 * @returns Vrai dès qu'il est à l'écran, ou à moins de 200 pixels.
 * @example
 * ```tsx
 * const cadre = useRef<HTMLDivElement>(null);
 * const proche = useProche(cadre);
 * return <div ref={cadre}>{proche && <Historique />}</div>;
 * ```
 */
export function useProche(element: RefObject<Element | null>): boolean {
  // Un test sans vrai navigateur ne surveille pas l'écran : tout y est proche.
  const [proche, setProche] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (proche || !element.current) return;
    const surveillance = new IntersectionObserver(
      (vus) => {
        if (vus.some((vu) => vu.isIntersecting)) setProche(true);
      },
      { rootMargin: `${String(AVANCE)}px` },
    );
    surveillance.observe(element.current);
    return () => {
      surveillance.disconnect();
    };
  }, [proche, element]);
  return proche;
}
