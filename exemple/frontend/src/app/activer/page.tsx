import type { Metadata } from "next";

import { Activation } from "@/components/activation";
import { NOM_PROJET } from "@/projet";

export const metadata: Metadata = { title: "Votre compte" };

/**
 * Page d'un lien d'accès, à l'adresse « /activer/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageActiver() {
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight wrap-break-word">{NOM_PROJET}</h1>
      <Activation />
    </main>
  );
}
