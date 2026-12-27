import type { Metadata } from "next";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte, Reserve } from "@/components/connecte";
import { DonneesPersonnelles } from "@/components/donnees-personnelles/donnees-personnelles";

export const metadata: Metadata = { title: "Données personnelles" };

/**
 * Page où l'on trouve ce que l'application sait d'une personne, à l'adresse
 * « /donnees-personnelles/ ».
 *
 * @returns Le contenu de la page.
 */
export default function PageDonneesPersonnelles() {
  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-4 py-12">
      <h1 className="text-2xl font-semibold tracking-tight">Données personnelles</h1>
      <Connecte>
        <BarreDuCompte />
        <Reserve droit="donnees-personnelles.chercher">
          <DonneesPersonnelles />
        </Reserve>
      </Connecte>
    </main>
  );
}
