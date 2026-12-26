import type { Metadata } from "next";

import { AvertissementHttp } from "@/components/avertissement-http";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Equipes } from "@/components/equipes/equipes";

export const metadata: Metadata = { title: "Équipes" };

/**
 * Page où l'on compose les équipes, à l'adresse « /equipes/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageEquipes() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Équipes</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="equipes.gerer">
          <Preuve>
            <AvertissementHttp />
            <Equipes />
          </Preuve>
        </Reserve>
      </Connecte>
    </main>
  );
}
