// @vitest-environment node
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { PHASE_PRODUCTION_BUILD } from "next/constants";
import ts from "typescript";
import { afterEach, beforeEach, expect, test } from "vitest";

import configurer from "../next.config";

let projet: string;

beforeEach(() => {
  projet = mkdtempSync(path.join(tmpdir(), "compilation-"));
});

afterEach(() => {
  rmSync(projet, { recursive: true, force: true });
});

/**
 * Dit quels fichiers la compilation des pages contrôle, dans un projet où « kora dev » tourne.
 *
 * Le projet est faux, mais ses réglages sont les vrais, et c'est TypeScript qui les lit.
 *
 * @param fichiers - Les fichiers du projet, depuis le dossier des pages.
 * @returns Ceux que TypeScript contrôle, dans l'ordre alphabétique.
 */
function controles(fichiers: string[]): string[] {
  for (const reglage of ["tsconfig.json", "tsconfig.verifier.json"]) {
    writeFileSync(path.join(projet, reglage), readFileSync(reglage));
  }
  for (const fichier of fichiers) {
    mkdirSync(path.dirname(path.join(projet, fichier)), { recursive: true });
    writeFileSync(path.join(projet, fichier), "export {};\n");
  }
  // Sans réglage, Next.js prend tsconfig.json.
  const choisi = configurer(PHASE_PRODUCTION_BUILD).typescript?.tsconfigPath ?? "tsconfig.json";
  const { config } = ts.readConfigFile(path.join(projet, choisi), (nom) =>
    ts.sys.readFile(nom),
  ) as { config: unknown };
  const lu = ts.parseJsonConfigFileContent(config, ts.sys, projet, undefined, choisi);
  return lu.fileNames.map((nom) => path.relative(projet, nom).replaceAll("\\", "/")).sort();
}

// « kora dev » garde dans .next/dev des types que les règles du projet refusent. Tant qu'il tourne,
// Next.js ne les efface pas : « kora test --navigateur » échouait dans l'autre terminal.
test("la compilation des pages laisse de côté les types de kora dev", () => {
  expect(
    controles([
      ".next/dev/types/validator.ts",
      ".next/types/validator.ts",
      "src/app/page.tsx",
      "tests/page.test.tsx",
    ]),
  ).toEqual([".next/types/validator.ts", "src/app/page.tsx", "tests/page.test.tsx"]);
});
