import type { Metadata } from "next";

import { AvertissementHttp } from "@/components/avertissement-http";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { Circuits } from "@/components/validation/circuits";

export const metadata: Metadata = { title: "Circuits" };

/**
 * Page où l'on règle qui valide, à l'adresse « /validation/circuits/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageCircuits() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Circuits de validation</h1>
      <Connecte>
        <BarreDuCompte />
        <Preuve>
          <AvertissementHttp />
          <Circuits />
        </Preuve>
      </Connecte>
    </main>
  );
}
