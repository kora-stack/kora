import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Next.js envoie sinon des statistiques d'usage à son éditeur.
process.env.NEXT_TELEMETRY_DISABLED = "1";

/**
 * Réglages valables en développement comme à la compilation.
 */
const commune: NextConfig = {
  // FastAPI trouve la page /exemple/ dans exemple/index.html.
  trailingSlash: true,
  // Les règles pour les agents de code sont tenues par le projet.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

/**
 * Demande à l'application la politique de sécurité de ses pages.
 *
 * Elle n'est écrite qu'une fois, dans backend/app/securite.py. Avec « kora dev »,
 * elle est la même qu'en production, plus ce que Next.js exige : un service
 * extérieur oublié se voit donc avant la livraison.
 *
 * @param python - Python du projet, donné par « kora dev ».
 * @returns La valeur de l'en-tête « Content-Security-Policy ».
 * @throws Error si SOURCES_EXTERIEURES, dans backend/app/projet.py, est mal remplie.
 */
function politique(python: string): string {
  return execFileSync(python, ["-m", "app.securite"], {
    cwd: fileURLToPath(new URL("../backend", import.meta.url)),
    encoding: "utf8",
  });
}

/**
 * Règle Next.js selon ce qu'on lui demande.
 *
 * Le front est livré en fichiers statiques, que FastAPI sert avec l'API. Les
 * fonctions serveur de Next.js n'existent donc pas : toute logique serveur va
 * dans backend/.
 *
 * - « pnpm build » écrit les pages dans out/ ;
 * - « kora dev » sert les pages et transmet /api/ à FastAPI. Le navigateur ne
 *   voit qu'une adresse, comme en production.
 *
 * @param phase - Ce que fait Next.js, donné par lui : développement, compilation…
 * @returns Les réglages de cette phase.
 * @throws Error si KORA_PORT_API ou KORA_PYTHON manque en développement : Next.js
 * a été lancé sans « kora dev ».
 */
export default function configurer(phase: string): NextConfig {
  // « pnpm build » : des fichiers dans out/, et rien d'autre à installer.
  if (phase !== PHASE_DEVELOPMENT_SERVER) {
    return {
      ...commune,
      output: "export",
      // Tant que « kora dev » tourne dans un autre terminal, il garde dans .next/dev des types que les
      // règles du projet refusent. Ce réglage les laisse de côté, comme « pnpm typecheck ». Les ôter
      // de tsconfig.json ne servirait à rien : Next.js les y remet.
      typescript: { tsconfigPath: "tsconfig.verifier.json" },
    };
  }

  // « kora dev » : Next.js sert les pages, et transmet /api/ à FastAPI. Le
  // navigateur ne voit qu'une adresse, comme en production.
  const port = process.env.KORA_PORT_API;
  const python = process.env.KORA_PYTHON;
  if (!port || !python) {
    throw new Error("KORA_PORT_API et KORA_PYTHON ne sont pas réglés : lancez « kora dev ».");
  }
  const securite = politique(python);
  return {
    ...commune,
    // Sans cela, Next.js renverrait /api/etat vers /api/etat/.
    skipTrailingSlashRedirect: true,
    // Ici, le bouton de Next.js ne couvre rien de cliquable. En bas, il cacherait un menu du
    // téléphone ; en haut à droite, « Se connecter » sur la page de bienvenue.
    devIndicators: { position: "top-left" },
    // Next.js coupe sinon à 10 Mo un fichier envoyé, sans le dire à la page. La limite de chaque
    // champ est dans l'API.
    experimental: { ...commune.experimental, proxyClientMaxBodySize: "1gb" },
    // Une erreur dans la page s'affiche aussi dans le terminal.
    logging: { browserToTerminal: "error" },
    // Les réponses de /api/ portent déjà les leurs.
    headers: () =>
      Promise.resolve([
        {
          source: "/((?!api/).*)",
          headers: [
            { key: "Content-Security-Policy", value: securite },
            { key: "Referrer-Policy", value: "no-referrer" },
            { key: "X-Content-Type-Options", value: "nosniff" },
          ],
        },
      ]),
    rewrites: () =>
      Promise.resolve([
        { source: "/api/:chemin*", destination: `http://127.0.0.1:${port}/api/:chemin*` },
      ]),
  };
}
