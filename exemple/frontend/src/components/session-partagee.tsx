"use client";

import {
  createContext,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
  useContext,
  useState,
} from "react";

import type { SessionCourante } from "@/contrats/comptes";
// Pour son effet : le navigateur propose l'installation une seule fois, dès la première page.
import "@/lib/installation";

/** La dernière session lue, ou undefined avant la première réponse, et de quoi la changer. */
type Memoire = [SessionCourante | undefined, Dispatch<SetStateAction<SessionCourante | undefined>>];

const Contexte = createContext<Memoire | undefined>(undefined);

/**
 * Garde la session d'une page à l'autre : la suivante s'affiche sans attendre l'API.
 *
 * À placer une fois, dans le cadre commun (src/app/layout.tsx), que Next.js ne refait pas
 * quand la page change. Se connecter et se déconnecter rechargent la page entière : rien
 * ne passe donc d'une personne à la suivante.
 *
 * @param props - Propriétés du composant.
 * @param props.children - Toutes les pages.
 * @returns Les pages.
 */
export function SessionPartagee({ children }: { children: ReactNode }) {
  return (
    <Contexte value={useState<SessionCourante>()}>
      {/* Le nom, la couleur et les icônes de l'application installée. L'API les donne : ils changent d'un client à
      l'autre. React met ce lien dans l'en-tête de chaque page compilée. */}
      <link rel="manifest" href="/api/installable/manifeste" />
      {children}
    </Contexte>
  );
}

/**
 * Donne la session gardée par {@link SessionPartagee}.
 *
 * Une page se sert plutôt de `usePersonne` : elle a alors toujours une personne connectée.
 *
 * @returns La session et de quoi la changer, comme `useState`. Hors de SessionPartagee, elle
 * n'appartient qu'au composant.
 */
export function useSessionPartagee(): Memoire {
  const locale = useState<SessionCourante>();
  return useContext(Contexte) ?? locale;
}
