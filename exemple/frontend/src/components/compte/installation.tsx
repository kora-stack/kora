"use client";

import { usePersonne } from "@/components/connecte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { installer, type Possibilite, useInstallation } from "@/lib/installation";

/** Ce qui se fait à la main, selon l'appareil. */
const GESTES: Partial<Record<Possibilite, readonly string[]>> = {
  iphone: [
    "Touchez « Partager », le carré d'où sort une flèche. Il est parfois rangé derrière « … ».",
    "Choisissez « Sur l'écran d'accueil ». Faites défiler si vous ne le voyez pas.",
    "Touchez « Ajouter ».",
  ],
  mac: [
    "Ouvrez le menu « Fichier ».",
    "Choisissez « Ajouter au Dock ».",
    "Cliquez sur « Ajouter ».",
  ],
};

/** Ce que la carte dit quand il n'y a ni bouton ni geste. */
const PHRASES: Partial<Record<Possibilite, string>> = {
  installee: "L'application est installée sur cet appareil.",
  http: "L'installation demande une page chiffrée (HTTPS). Parlez-en à votre administrateur.",
  menu: "Déjà installée ? Ouvrez-la par son icône. Sinon, cherchez « Installer » dans le menu de votre navigateur.",
  autre:
    "Ce navigateur n'a pas de bouton pour cela. Cherchez « Installer » dans son menu, ou ouvrez cette page dans Chrome ou Edge.",
};

/**
 * Carte pour poser l'application sur l'appareil, avec son icône et sa propre fenêtre.
 *
 * @returns La carte, ou rien si le développeur a éteint la fonction (INSTALLABLE, dans
 * backend/app/projet.py).
 */
export function Installation() {
  const { telephone } = usePersonne();
  const possible = useInstallation();
  if (!telephone.installable || !possible) return null;
  const gestes = GESTES[possible];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Installer l&apos;application</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {possible !== "installee" && (
          <p>
            Elle aura son icône et sa propre fenêtre. Vos fiches ne sont pas copiées sur
            l&apos;appareil.
          </p>
        )}
        {gestes && (
          <ol className="flex list-decimal flex-col gap-1 pl-5">
            {gestes.map((geste) => (
              <li key={geste}>{geste}</li>
            ))}
          </ol>
        )}
        {possible === "bouton" && (
          <div>
            <Button variant="outline" onClick={() => void installer()}>
              Installer l&apos;application
            </Button>
          </div>
        )}
        <p role="status" className="empty:hidden">
          {PHRASES[possible]}
        </p>
      </CardContent>
    </Card>
  );
}
