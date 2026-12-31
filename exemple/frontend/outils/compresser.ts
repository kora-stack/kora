/**
 * Prépare les pages compilées pour l'envoi, et surveille leur poids.
 *
 *     pnpm build   compile, nomme les fichiers des pages, compresse, et prévient si une page est lourde
 *     pnpm poids   échoue si une page déjà compilée est trop lourde
 *
 * « pnpm build » n'échoue pas pour un poids : une carte ou un graphique peut le valoir, et
 * c'est à la personne de choisir. Pour refuser une page lourde, ajoutez « pnpm poids » à
 * l'intégration continue du projet.
 */
import { join } from "node:path";

import { compresser, controler } from "./compression.ts";
import { nommerLesSegments } from "./segments.ts";

const PAGES = join(import.meta.dirname, "..", "out");
const verifier = process.argv.includes("--verifier");

if (!verifier) {
  try {
    await nommerLesSegments(PAGES);
  } catch (erreur) {
    // Sa phrase suffit : la pile d'appels n'aiderait personne.
    console.error(erreur instanceof Error ? erreur.message : erreur);
    process.exit(1);
  }
  await compresser(PAGES);
}
const avertissement = await controler(PAGES);
if (avertissement) {
  // « kora build » relève cette ligne et la montre : ne changez pas son début.
  console.log(avertissement);
  if (verifier) process.exitCode = 1;
}
