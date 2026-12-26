"use client";

import type { DroitPerdu } from "@/contrats/roles";

/** Ce qu'il reste d'un droit réduit : pour une personne, puis pour plusieurs. */
const RESTES: Record<DroitPerdu["reste"], readonly [string, string]> = {
  rien: ["", ""],
  siennes: [" que pour ses propres éléments", " que pour leurs propres éléments"],
  equipe: [" que pour les éléments de son équipe", " que pour les éléments de leur équipe"],
};

/**
 * Dit qui perdrait un droit, en une phrase.
 *
 * @param perte - Le droit perdu.
 * @returns Par exemple « Awa, Koffi et 3 autres personnes ne pourront plus. », ou « Awa ne le
 *   pourra plus que pour les éléments de son équipe. »
 */
export function dire({ noms, nombre, moi, administrateurs_seuls, reste }: DroitPerdu): string {
  const plusieurs = nombre > 1;
  const autres = nombre - noms.length;
  const suite =
    autres > 0 &&
    `${String(autres)} autre${autres > 1 ? "s" : ""} personne${autres > 1 ? "s" : ""}`;
  const liste = new Intl.ListFormat("fr").format([...noms, ...(suite ? [suite] : [])]);
  return [
    `${liste} ne ${reste === "rien" ? "" : "le "}${plusieurs ? "pourront" : "pourra"} plus${RESTES[reste][plusieurs ? 1 : 0]}.`,
    moi && "Vous en faites partie.",
    administrateurs_seuls && "Seuls les administrateurs le pourront encore.",
  ]
    .filter(Boolean)
    .join(" ");
}

/**
 * Liste de ce que des personnes ne pourront plus faire si un rôle change.
 *
 * @param props - Propriétés du composant.
 * @param props.pertes - Les droits perdus, au moins un.
 * @returns La liste.
 */
export function Pertes({ pertes }: { pertes: DroitPerdu[] }) {
  return (
    <ul className="flex flex-col gap-3">
      {pertes.map((perte) => (
        <li key={`${perte.phrase} ${perte.reste}`} className="wrap-anywhere">
          <span className="font-medium">{perte.phrase}</span>
          <br />
          {dire(perte)}
        </li>
      ))}
    </ul>
  );
}
