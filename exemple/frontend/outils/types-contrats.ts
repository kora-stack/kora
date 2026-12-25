/**
 * Écrit les types TypeScript des contrats de contrats/. Le backend tire les siens
 * des mêmes contrats : les deux côtés ne peuvent pas se contredire. « kora gen » lance
 * les deux outils.
 *
 *     pnpm types            écrit src/contrats/
 *     pnpm types:verifier   échoue s'ils ne sont plus à jour
 */
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { createClient } from "@hey-api/openapi-ts";

const CONTRATS = join(import.meta.dirname, "..", "..", "contrats");
const SORTIE = join(import.meta.dirname, "..", "src", "contrats");
/** Début de chaque fichier de types : ce qui ne le porte pas a été écrit à la main. */
const MARQUE = "// Types issus de contrats/";

/**
 * Fabrique les types de tous les contrats, sans rien écrire dans le projet.
 *
 * @returns Le contenu attendu de chaque fichier de src/contrats/, par nom de
 * fichier.
 * @throws Error si un contrat est mal écrit ; le message de l'outil dit où.
 */
async function fabriquer(): Promise<Map<string, string>> {
  // Écrits à côté d'abord : si l'outil échoue, les types en place sont intacts.
  const travail = await mkdtemp(join(tmpdir(), "types-"));
  try {
    const attendus = new Map<string, string>();
    for (const contrat of (await readdir(CONTRATS)).sort()) {
      if (!contrat.endsWith(".yaml")) continue;
      const nom = contrat.slice(0, -".yaml".length);
      const dossier = join(travail, nom);
      await createClient({
        // Un chemin absolu : l'outil prendrait « a/b » pour une adresse distante.
        input: join(CONTRATS, contrat),
        output: { path: dossier, header: [] },
        // Garde aussi les formes qu'aucune route n'utilise, comme celles de commun.yaml.
        parser: { filters: { orphans: true } },
        // Les noms du contrat, à la lettre : les types Python les gardent aussi. Sans cela,
        // « AccesALUsine » deviendrait « AccesAlUsine » dans les pages seulement.
        plugins: [{ name: "@hey-api/typescript", definitions: { case: "preserve" } }],
        // Sans fichier : une faute dans un contrat n'en laisse pas un dans le projet.
        logs: { level: "silent", file: false },
      });
      const enTete =
        `${MARQUE}${contrat} : modifiez le contrat, pas ce fichier, puis\n` +
        "// lancez « kora gen ».\n";
      attendus.set(
        `${nom}.ts`,
        enTete + sansEnTete(await readFile(join(dossier, "types.gen.ts"), "utf8")),
      );
    }
    return attendus;
  } finally {
    await rm(travail, { recursive: true });
  }
}

/**
 * Retire les commentaires que l'outil écrit en tête d'un fichier.
 *
 * @param contenu - Contenu écrit par l'outil.
 * @returns Le même contenu, à partir de la première ligne de code.
 */
function sansEnTete(contenu: string): string {
  return contenu.replace(/^(\/\/.*\n)*/, "");
}

/**
 * Lit les fichiers de types en place. Un fichier écrit à la main dans src/contrats/ n'en
 * est pas un, et reste où il est.
 *
 * @param attendus - Types que donnent les contrats, par nom de fichier.
 * @returns Le contenu de chaque fichier de src/contrats/, par nom de fichier.
 */
async function lirePresents(attendus: Map<string, string>): Promise<Map<string, string>> {
  const presents = new Map<string, string>();
  for (const entree of await readdir(SORTIE, { withFileTypes: true })) {
    if (!entree.isFile()) continue;
    const contenu = await readFile(join(SORTIE, entree.name), "utf8");
    if (attendus.has(entree.name) || contenu.startsWith(MARQUE)) presents.set(entree.name, contenu);
  }
  return presents;
}

await mkdir(SORTIE, { recursive: true });
const attendus = await fabriquer();
const presents = await lirePresents(attendus);
// Fichiers absents, en trop ou différents de ce qui est attendu.
const ecarts = [...new Set([...attendus.keys(), ...presents.keys()])]
  .filter((nom) => attendus.get(nom) !== presents.get(nom))
  .sort();

if (process.argv.includes("--verifier")) {
  if (ecarts.length > 0) {
    console.error(`Types à régénérer (${ecarts.join(", ")}) : kora gen`);
    process.exitCode = 1;
  }
} else {
  for (const nom of ecarts) {
    const contenu = attendus.get(nom);
    // Attendu nulle part : son contrat n'existe plus.
    if (contenu === undefined) await rm(join(SORTIE, nom));
    else await writeFile(join(SORTIE, nom), contenu);
  }
}
