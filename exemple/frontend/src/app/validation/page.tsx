import type { Metadata } from "next";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";
import { AValider } from "@/components/validation/a-valider";

export const metadata: Metadata = { title: "À valider" };

/**
 * Page de tout ce qui attend la décision de la personne, à l'adresse « /validation/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageAValider() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">À valider</h1>
      <Connecte>
        <BarreDuCompte />
        <AValider />
      </Connecte>
    </main>
  );
}
