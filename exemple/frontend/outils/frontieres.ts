/**
 * Règle ESLint qui garde les modules séparés : un module peut ainsi être changé, ou
 * retiré, sans casser les autres. « pnpm lint » l'applique.
 */
import { dirname, join, relative, resolve, sep } from "node:path";

import type { Rule } from "eslint";

const SOURCES = join(import.meta.dirname, "..", "src");
const REGISTRES = ["registre", "registre-aide"];

/**
 * Nomme le module auquel un fichier appartient.
 *
 * @param chemin - Chemin complet du fichier, avec ou sans son extension.
 * @returns Le nom du dossier du module, « registre » ou « registre-aide » pour une liste des modules,
 * un texte vide pour le dossier des modules lui-même, ou undefined hors de src/modules/.
 */
function moduleDe(chemin: string): string | undefined {
  const [dossier, nom = ""] = relative(SOURCES, chemin).split(sep);
  return dossier === "modules" ? nom.replace(/\.tsx?$/, "") : undefined;
}

/**
 * Refuse un import qui passe une frontière : d'un module vers un autre, ou du socle vers un
 * module. Le socle peut lire les listes des modules, et les pages de src/app/ montrent celles
 * d'un module.
 */
export const frontieres: Rule.RuleModule = {
  meta: {
    type: "problem",
    messages: {
      voisin: "Un module n'emploie pas les pages d'un autre : demandez ses données à l'API.",
      socle: "Le socle n'emploie aucun module : c'est un module qui emploie le socle.",
    },
    schema: [],
  },
  create(contexte) {
    const ici = moduleDe(contexte.filename);
    const [dossier] = relative(SOURCES, contexte.filename).split(sep);
    if (REGISTRES.includes(ici ?? "") || dossier === "app") return {};

    /**
     * Contrôle un import, quelle que soit la façon de l'écrire.
     *
     * @param noeud - L'import, dont « source » porte le chemin s'il y en a un.
     */
    function controler(noeud: Rule.Node) {
      const source = "source" in noeud ? noeud.source : undefined;
      if (source?.type !== "Literal" || typeof source.value !== "string") return;
      const chemin = source.value;
      // « @/ » désigne src/, comme dans tsconfig.json. Le reste est un paquet.
      let vise: string;
      if (chemin.startsWith("@/")) vise = join(SOURCES, chemin.slice(2));
      else if (chemin.startsWith(".")) vise = resolve(dirname(contexte.filename), chemin);
      else return;
      const la = moduleDe(vise);
      if (la === undefined || la === ici) return;
      if (ici !== undefined) contexte.report({ node: noeud, messageId: "voisin" });
      else if (!REGISTRES.includes(la)) contexte.report({ node: noeud, messageId: "socle" });
    }

    return {
      ImportDeclaration: controler,
      ImportExpression: controler,
      ExportAllDeclaration: controler,
      ExportNamedDeclaration: controler,
      // « import("…").Forme », propre à TypeScript.
      TSImportType: controler,
    };
  },
};
