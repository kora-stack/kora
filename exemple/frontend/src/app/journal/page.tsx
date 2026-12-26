import type { Metadata } from "next";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte, Reserve } from "@/components/connecte";
import { Journal } from "@/components/journal/journal";

export const metadata: Metadata = { title: "Journal" };

/**
 * Page où l'on lit qui a fait quoi, à l'adresse « /journal/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageJournal() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Journal</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="journal.lire">
          <Journal />
        </Reserve>
      </Connecte>
    </main>
  );
}
