"use client";

import { useState } from "react";

import { usePersonne } from "@/components/connecte";
import type { Brouillon } from "@/components/ui/formulaire";
import { effacerBrouillon, garderBrouillon, lireBrouillon, type Saisie } from "@/lib/brouillons";

/**
 * Garde ce qui est tapé dans un `Formulaire`, jusqu'à ce que ce soit enregistré.
 *
 * Une session finie, la touche Échap ou un rechargement ne font alors plus rien perdre : le
 * formulaire rouvert retrouve la saisie, et le dit. À appeler sous `Connecte`.
 *
 * @typeParam Element - Ce que la personne modifie, d'après le contrat.
 * @param nom - Nom du brouillon, différent pour chaque formulaire et chaque élément.
 * @param element - L'élément à modifier, tel qu'il vient d'être lu. Absent pour un ajout.
 * @returns `brouillon`, à donner au formulaire ; `depart`, l'élément sur lequel la saisie a
 * commencé, à donner à `useModification` pour qu'un changement fait entre-temps se voie ; et
 * `effacer`, à appeler quand c'est enregistré ou que la personne renonce.
 * @example
 * ```tsx
 * const { brouillon, depart, effacer } = useBrouillon(`factures/${element?.id ?? ""}`, element);
 * ```
 */
export function useBrouillon<Element>(
  nom: string,
  element?: Element,
): { brouillon: Brouillon; depart: Element | undefined; effacer: () => void } {
  const personne = usePersonne().compte.id;
  const [retrouvee, setRetrouvee] = useState<Saisie<Element> | undefined>(() =>
    lireBrouillon<Element>(nom, personne),
  );
  const depart = retrouvee ? retrouvee.element : element;

  /** Efface la saisie gardée. */
  function effacer() {
    effacerBrouillon(nom, personne);
  }

  return {
    brouillon: {
      retrouve: retrouvee,
      garder: (valeurs, cle) => {
        garderBrouillon(nom, { personne, valeurs, cle, element: depart });
      },
      effacer,
      repartir: () => {
        effacer();
        setRetrouvee(undefined);
      },
    },
    depart,
    effacer,
  };
}
