import "./globals.css";

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { SessionPartagee } from "@/components/session-partagee";
import { NOM_PROJET } from "@/projet";

// Titre de l'onglet. Une page peut donner le sien de la même façon.
export const metadata: Metadata = {
  title: NOM_PROJET,
};

// La page va jusqu'aux bords d'un iPhone. Le corps, plus bas, laisse la place de l'encoche.
export const viewport: Viewport = { viewportFit: "cover" };

/**
 * Cadre commun à toutes les pages : langue, couleurs et police.
 *
 * Next.js l'applique lui-même. C'est ici que vont un menu ou un pied de page
 * présents partout.
 *
 * @param props - Propriétés données par Next.js.
 * @param props.children - La page à afficher.
 * @returns Le document HTML entier.
 */
export default function Cadre({ children }: { children: ReactNode }) {
  return (
    <html lang="fr">
      <body className="min-h-dvh bg-background pt-[env(safe-area-inset-top)] pr-[env(safe-area-inset-right)] pl-[env(safe-area-inset-left)] font-sans text-foreground antialiased">
        <SessionPartagee>{children}</SessionPartagee>
      </body>
    </html>
  );
}
