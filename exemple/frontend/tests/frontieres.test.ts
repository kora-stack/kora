// @vitest-environment node
import { join } from "node:path";

import { ESLint, Linter } from "eslint";
import typescript from "typescript-eslint";
import { describe, expect, it } from "vitest";

import { frontieres } from "../outils/frontieres";

const RACINE = join(import.meta.dirname, "..");

/**
 * Contrôle une ligne de code, comme si elle était écrite dans un fichier du projet.
 *
 * @param fichier - Chemin du fichier, depuis src/.
 * @param ligne - La ligne.
 * @returns Ce que la règle refuse.
 */
function defauts(fichier: string, ligne: string) {
  const reglages = {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { parser: typescript.parser },
    plugins: { kora: { rules: { frontieres } } },
    rules: { "kora/frontieres": "error" },
  } satisfies Linter.Config;
  return new Linter({ cwd: RACINE })
    .verify(ligne, reglages, { filename: join(RACINE, "src", fichier) })
    .map(({ message }) => message);
}

describe("frontières entre modules", () => {
  it.each([
    ["modules/ventes/page.tsx", 'import { a } from "@/modules/stocks/outil";'],
    ["modules/ventes/page.tsx", 'import { a } from "../stocks/outil";'],
    ["modules/ventes/page.tsx", 'import { a } from "./../stocks/outil";'],
    ["modules/ventes/page.tsx", 'import { a } from "@/modules/ventes/../stocks/outil";'],
    ["modules/ventes/page.tsx", 'import { a } from "@/modules/stocks";'],
    ["modules/ventes/page.tsx", 'import { a } from "@/modules/ventes_en_gros/outil";'],
    ["modules/ventes/page.tsx", 'import { MODULES } from "@/modules/registre";'],
    ["modules/ventes/page.tsx", 'import { AIDES } from "@/modules/registre-aide";'],
    ["modules/ventes/page.tsx", 'import type { A } from "@/modules/stocks/outil";'],
    ["modules/ventes/page.tsx", 'type A = import("@/modules/stocks/outil").A;'],
    ["modules/ventes/page.tsx", 'export * from "@/modules/stocks/outil";'],
    ["modules/ventes/page.tsx", 'export { a } from "@/modules/stocks/outil";'],
    ["modules/ventes/page.tsx", 'const a = import("@/modules/stocks/outil");'],
    ["modules/ventes/champs/date.tsx", 'import { a } from "../../stocks/outil";'],
  ])("refuse, dans %s : %s", (fichier, ligne) => {
    expect(defauts(fichier, ligne)).toEqual([expect.stringContaining("demandez ses données")]);
  });

  it.each([
    ["lib/api.ts", 'const a = import("@/modules/stocks/outil");'],
    ["components/barre.tsx", 'import { a } from "../modules/stocks/outil";'],
    ["hooks/ventes.ts", 'import { a } from "@/modules/ventes/outil";'],
  ])("refuse, dans %s, du socle : %s", (fichier, ligne) => {
    expect(defauts(fichier, ligne)).toEqual([expect.stringContaining("Le socle n'emploie")]);
  });

  it.each([
    ["modules/ventes/champs/date.tsx", 'import { a } from "../outil";'],
    ["modules/ventes/page.tsx", 'import { a } from "@/modules/ventes";'],
    ["modules/ventes/page.tsx", 'import { a } from "@/lib/api"; import b from "react";'],
    ["modules/registre.ts", 'import { MENU as ventes } from "@/modules/ventes/menu";'],
    ["components/barre.tsx", 'import { MODULES } from "@/modules/registre";'],
    ["modules/registre-aide.ts", 'import { AIDE as ventes } from "@/modules/ventes/aide";'],
    ["components/aide.tsx", 'import { AIDES } from "@/modules/registre-aide";'],
    ["app/ventes/page.tsx", 'import { Ventes } from "@/modules/ventes/page";'],
  ])("accepte, dans %s : %s", (fichier, ligne) => {
    expect(defauts(fichier, ligne)).toEqual([]);
  });

  // Charge toute la configuration d'ESLint, TypeScript compris : plusieurs secondes sur
  // une machine occupée.
  it("« pnpm lint » applique la règle à toutes les pages", { timeout: 60_000 }, async () => {
    const eslint = new ESLint({ cwd: RACINE });
    for (const fichier of ["src/modules/ventes/page.tsx", "src/hooks/ventes.ts"]) {
      const reglages = await eslint.calculateConfigForFile(join(RACINE, fichier));
      expect(reglages?.rules?.["kora/frontieres"]).toEqual([2]);
    }
  });
});
