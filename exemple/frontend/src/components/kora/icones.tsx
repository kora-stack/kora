/** Icônes de la page de bienvenue. Elles viennent de Lucide : voir LICENCE-icones.txt. */
import type { ReactNode } from "react";

/**
 * Cadre commun aux icônes : un trait de la couleur du texte, caché aux lecteurs d'écran.
 *
 * @param props - Propriétés du composant.
 * @param props.children - Le dessin, dans un carré de 24 unités.
 * @returns L'icône.
 */
function Icone({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      {children}
    </svg>
  );
}

/**
 * Fenêtre, pour le front-end.
 *
 * @returns L'icône.
 */
export function Fenetre() {
  return (
    <Icone>
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="M14 4v4M18 4v4M2 8h20" />
    </Icone>
  );
}

/**
 * Processeur, pour l'API.
 *
 * @returns L'icône.
 */
export function Processeur() {
  return (
    <Icone>
      <path d="M12 20v2M12 2v2M17 20v2M17 2v2M2 12h2M2 17h2M2 7h2M20 12h2M20 17h2M20 7h2M7 20v2M7 2v2" />
      <rect x="4" y="4" width="16" height="16" rx="2" />
      <rect x="8" y="8" width="8" height="8" rx="1" />
    </Icone>
  );
}

/**
 * Base de données.
 *
 * @returns L'icône.
 */
export function BaseDeDonnees() {
  return (
    <Icone>
      <ellipse cx="12" cy="5" rx="9" ry="3" />
      <path d="M3 5v14a9 3 0 0 0 18 0V5M3 12a9 3 0 0 0 18 0" />
    </Icone>
  );
}
