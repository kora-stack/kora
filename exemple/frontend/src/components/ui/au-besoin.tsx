// Ce composant surveille l'écran : il s'exécute dans le navigateur.
"use client";

import { type ComponentType, useEffect, useRef, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";

/** Distance de l'écran, en pixels, à laquelle un morceau est demandé : il est prêt en arrivant. */
const AVANCE = 200;

/**
 * Sort un gros morceau de la page : carte, graphique, lecteur de PDF.
 *
 * Son code n'est téléchargé que lorsqu'il approche de l'écran. Le reste de la page s'affiche
 * donc sans l'attendre, et qui ne descend pas jusque-là ne le télécharge jamais. Sa place est
 * réservée, et une coupure de réseau laisse un bouton « Réessayer ». La cause de l'échec est
 * dans la console du navigateur, et dans le terminal de « kora dev ».
 *
 * À appeler une fois, en haut du fichier, et jamais dans un composant : il recommencerait à
 * chaque affichage. Le menu, le titre et les boutons d'une page ne passent pas par ici.
 *
 * @param charger - Importe le fichier du morceau, et rend le morceau.
 * @param reglages - Ce que montre le cadre en attendant.
 * @param reglages.nom - Nom du morceau, écrit dans le cadre.
 * @param reglages.hauteur - La hauteur gardée, en pixels. Donner au moins celle du morceau :
 * plus grand, il pousse ce qui le suit en arrivant.
 * @returns Le composant à placer dans la page. Il prend les mêmes propriétés que le morceau.
 * @example
 * ```tsx
 * const Carte = auBesoin(() => import("./carte").then((fichier) => fichier.Carte), {
 *   nom: "La carte des quais",
 *   hauteur: 320,
 * });
 * // puis, dans la page :
 * <Carte ville="Abidjan" />
 * ```
 */
export function auBesoin<P extends object>(
  charger: () => Promise<ComponentType<P>>,
  { nom, hauteur }: { nom: string; hauteur: number },
): ComponentType<P> {
  // Gardé d'un affichage à l'autre : le morceau ne se télécharge qu'une fois.
  let pret: ComponentType<P> | undefined;

  /**
   * Cadre qui attend le morceau, puis le montre.
   *
   * @param props - Propriétés du morceau.
   * @returns Le cadre.
   */
  return function AuBesoin(props: P) {
    const [Morceau, setMorceau] = useState(() => pret);
    // Un test sans vrai navigateur ne surveille pas l'écran : le morceau vient alors tout de suite.
    const [proche, setProche] = useState(() => typeof IntersectionObserver === "undefined");
    const [echecs, setEchecs] = useState(0);
    // Changer ce nombre relance le chargement.
    const [essai, setEssai] = useState(0);
    const cadre = useRef<HTMLDivElement>(null);
    const absent = Morceau === undefined;
    const enPanne = echecs > essai;

    useEffect(() => {
      if (!absent || proche || !cadre.current) return;
      const surveillance = new IntersectionObserver(
        (vus) => {
          if (vus.some((vu) => vu.isIntersecting)) setProche(true);
        },
        { rootMargin: `${String(AVANCE)}px` },
      );
      surveillance.observe(cadre.current);
      return () => {
        surveillance.disconnect();
      };
    }, [absent, proche]);

    useEffect(() => {
      if (!proche) return;
      let quitte = false;
      charger().then(
        (morceau) => {
          pret = morceau;
          if (!quitte) setMorceau(() => morceau);
        },
        (erreur: unknown) => {
          // Le réseau, ou une faute dans le code du morceau : l'écran ne peut pas le savoir.
          console.error(`${nom} : chargement impossible.`, erreur);
          if (!quitte) setEchecs(essai + 1);
        },
      );
      return () => {
        quitte = true;
      };
    }, [proche, essai]);

    return (
      <div
        ref={cadre}
        role="group"
        aria-label={nom}
        tabIndex={-1}
        className="rounded-md outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
        style={{ minHeight: hauteur }}
      >
        {Morceau && <Morceau {...props} />}
        {absent && !enPanne && (
          <p role="status" className="text-sm text-muted-foreground">
            {nom} : chargement…
          </p>
        )}
        {absent && enPanne && (
          <div className="flex flex-col items-start gap-2">
            <Alerte genre="erreur">
              {/* Après une mise à jour de l'application, l'ancien morceau n'existe plus. */}
              {nom} : chargement impossible.{" "}
              {echecs === 1 ? "Vérifiez la connexion." : "Rechargez la page."}
            </Alerte>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setEssai(essai + 1);
                // Le bouton disparaît : le curseur reste sur le cadre.
                cadre.current?.focus({ preventScroll: true });
              }}
            >
              Réessayer
            </Button>
          </div>
        )}
      </div>
    );
  };
}
