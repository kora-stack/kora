import next from "@next/eslint-plugin-next";
import prettier from "eslint-config-prettier";
import jsdoc from "eslint-plugin-jsdoc";
import hooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import typescript from "typescript-eslint";

import { frontieres } from "./outils/frontieres.ts";

// Règles de relecture du code, appliquées par « pnpm lint » : les erreurs que
// TypeScript laisse passer, les règles de React et de Next, et une documentation
// sur chaque fonction. La mise en forme, elle, revient à Prettier.
export default defineConfig(
  // Fichiers produits par un outil : ils ne se relisent pas.
  globalIgnores([".next/", "out/", "coverage/", "next-env.d.ts", "src/contrats/"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      // Les plus strictes, qui s'appuient sur les types.
      typescript.configs.strictTypeChecked,
      hooks.configs.flat["recommended-latest"],
      next.configs["core-web-vitals"],
      // En dernier : coupe les règles qui contrediraient Prettier.
      prettier,
    ],
    languageOptions: { parserOptions: { projectService: true } },
  },
  {
    // Toute fonction est documentée au format TSDoc : ce qu'elle fait, ses
    // paramètres et ce qu'elle rend. Les types sont dans le code, pas ici.
    files: ["**/*.{ts,tsx}"],
    extends: [jsdoc.configs["flat/recommended-tsdoc-error"]],
    rules: {
      "jsdoc/require-jsdoc": [
        "error",
        {
          publicOnly: false,
          require: { ClassDeclaration: true, FunctionDeclaration: true, MethodDefinition: true },
        },
      ],
      // Une ligne vide entre la description et les rubriques, comme dans TSDoc.
      "jsdoc/tag-lines": ["error", "never", { startLines: 1 }],
      "jsdoc/require-param": ["error", { checkDestructured: false }],
      "jsdoc/check-param-names": ["error", { checkDestructured: false }],
    },
  },
  {
    // Les modules restent séparés, et le socle n'en emploie aucun.
    files: ["src/**/*.{ts,tsx}"],
    plugins: { kora: { rules: { frontieres } } },
    rules: { "kora/frontieres": "error" },
  },
);
