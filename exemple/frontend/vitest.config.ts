import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

const SEUILS = { lines: 70, branches: 70, functions: 70, statements: 70 };

// Chaque module a son propre seuil : sans cela, un module sans test passerait, noyé dans
// le reste.
const MODULES = readdirSync(new URL("src/modules", import.meta.url), { withFileTypes: true })
  .filter((entree) => entree.isDirectory())
  .map((dossier) => [`src/modules/${dossier.name}/**`, SEUILS] as const);

export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("src", import.meta.url)) } },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    // Les 5 secondes de Vitest ne suffisent pas à une longue liste sur un poste occupé : le test échouerait sans rien de cassé.
    testTimeout: 20_000,
    coverage: {
      include: ["src/**"],
      // Pages et cadre se vérifient dans un vrai navigateur (e2e/).
      exclude: ["src/app/**", "src/contrats/**"],
      thresholds: { ...SEUILS, ...Object.fromEntries(MODULES) },
    },
  },
});
