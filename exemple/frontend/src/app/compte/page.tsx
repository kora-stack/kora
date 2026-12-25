import type { Metadata } from "next";

import { MonCompte } from "@/components/compte/mon-compte";
import { Connecte } from "@/components/connecte";

export const metadata: Metadata = { title: "Mon compte" };

/**
 * Page où chacun gère son compte, à l'adresse « /compte/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageCompte() {
  return (
    <main className="mx-auto flex max-w-xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight wrap-break-word">Mon compte</h1>
      <Connecte>
        <MonCompte />
      </Connecte>
    </main>
  );
}
