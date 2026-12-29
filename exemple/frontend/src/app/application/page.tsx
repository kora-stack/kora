import type { Metadata } from "next";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte, Reserve } from "@/components/connecte";
import { Application } from "@/components/application";

export const metadata: Metadata = { title: "Application" };

/**
 * Page où l'on choisit l'icône de l'application installée, à l'adresse « /application/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageApplication() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Application</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="installable.regler">
          <Application />
        </Reserve>
      </Connecte>
    </main>
  );
}
