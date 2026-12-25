import type { Metadata } from "next";

import { AvertissementHttp } from "@/components/avertissement-http";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Roles } from "@/components/roles/roles";

export const metadata: Metadata = { title: "Rôles" };

/**
 * Page où l'on gère les rôles, à l'adresse « /roles/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageRoles() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Rôles</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="roles.gerer">
          <Preuve>
            <AvertissementHttp />
            <Roles />
          </Preuve>
        </Reserve>
      </Connecte>
    </main>
  );
}
