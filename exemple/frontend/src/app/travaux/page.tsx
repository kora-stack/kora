import type { Metadata } from "next";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte, Reserve } from "@/components/connecte";
import { Travaux } from "@/components/travaux/travaux";

export const metadata: Metadata = { title: "Travaux" };

/**
 * Page où l'on suit ce qui se fait en arrière-plan, à l'adresse « /travaux/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageTravaux() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Travaux</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="travaux.suivre">
          <Travaux />
        </Reserve>
      </Connecte>
    </main>
  );
}
