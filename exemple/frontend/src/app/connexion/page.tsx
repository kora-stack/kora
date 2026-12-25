import type { Metadata } from "next";

import { Connexion } from "@/components/connexion";
import { NOM_PROJET } from "@/projet";

export const metadata: Metadata = { title: "Connexion" };

/**
 * Page de connexion, à l'adresse « /connexion/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageConnexion() {
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight wrap-break-word">{NOM_PROJET}</h1>
      <Connexion />
    </main>
  );
}
