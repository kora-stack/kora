import type { Metadata } from "next";

import { AvertissementHttp } from "@/components/avertissement-http";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Utilisateurs } from "@/components/utilisateurs/utilisateurs";

export const metadata: Metadata = { title: "Utilisateurs" };

/**
 * Page où l'on gère les utilisateurs, à l'adresse « /utilisateurs/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageUtilisateurs() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Utilisateurs</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="comptes.gerer">
          <Preuve>
            <AvertissementHttp />
            <Utilisateurs />
          </Preuve>
        </Reserve>
      </Connecte>
    </main>
  );
}
