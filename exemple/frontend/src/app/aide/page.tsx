import type { Metadata } from "next";

import { Aide } from "@/components/aide";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";

export const metadata: Metadata = { title: "Aide" };

/**
 * Page où l'on apprend à se servir de l'application, à l'adresse « /aide/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageAide() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Aide</h1>
      <Connecte>
        <BarreDuCompte />
        <Aide />
      </Connecte>
    </main>
  );
}
