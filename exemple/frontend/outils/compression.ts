/**
 * Compression et poids des pages compilées. « pnpm build » et « pnpm poids » s'en servent,
 * par compresser.ts.
 *
 * Les pages sont compressées une fois, à la compilation, et non à chaque visite : leur
 * contenu ne change pas entre deux livraisons. FastAPI envoie ensuite la version que le
 * navigateur accepte (backend/app/compression.py).
 */
import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import { basename, extname, join, relative, sep } from "node:path";
import { promisify } from "node:util";
import { brotliCompress, constants, gzip } from "node:zlib";

/** Octets permis à la première ouverture d'une page, en gzip : 200 Ko. */
export const LIMITE = 200 * 1024;

/** Fichiers de texte. Une image ou une police est déjà compressée. */
const TEXTES = new Set([".css", ".html", ".js", ".json", ".svg", ".txt"]);
/**
 * Valeurs de « rel » qu'un navigateur télécharge en ouvrant la page. « apple-touch-icon » ne
 * l'est que si l'on pose l'application sur l'écran d'accueil d'un téléphone.
 */
const LIENS_CHARGES = new Set(["icon", "modulepreload", "preload", "stylesheet"]);
/** En dessous, l'en-tête de la réponse pèse presque autant que ce que l'on gagnerait. */
const MINIMUM = 1024;

const enGzip = promisify(gzip);
const enBrotli = promisify(brotliCompress);

/** Ce qu'un navigateur télécharge pour ouvrir une page la première fois. */
export interface Mesure {
  /** Adresse de la page, comme « /factures/ ». */
  page: string;
  /** Poids total, en octets. */
  octets: number;
  /** Chaque fichier et son poids, le plus lourd d'abord. */
  fichiers: { nom: string; octets: number }[];
}

/**
 * Liste tous les fichiers d'un dossier, sous-dossiers compris.
 *
 * @param dossier - Le dossier.
 * @returns Leurs chemins complets.
 */
async function lister(dossier: string): Promise<string[]> {
  const entrees = await readdir(dossier, { recursive: true, withFileTypes: true });
  return entrees.filter((e) => e.isFile()).map((e) => join(e.parentPath, e.name));
}

/**
 * Écrit les versions compressées des pages, à côté de chaque fichier : « .br » et « .gz ».
 *
 * L'original reste : il sert à un navigateur qui n'accepte aucune compression. Une version
 * qui ne serait pas plus petite n'est pas écrite.
 *
 * @param dossier - Dossier que « next build » vient d'écrire, donc sans version ancienne.
 */
export async function compresser(dossier: string): Promise<void> {
  const textes = (await lister(dossier)).filter((fichier) => TEXTES.has(extname(fichier)));
  await Promise.all(
    textes.map(async (fichier) => {
      const contenu = await readFile(fichier);
      if (contenu.length < MINIMUM) return;
      const versions = {
        ".br": await enBrotli(contenu, {
          params: {
            [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT,
            [constants.BROTLI_PARAM_SIZE_HINT]: contenu.length,
          },
        }),
        ".gz": await enGzip(contenu, { level: 9 }),
      };
      for (const [fin, compresse] of Object.entries(versions)) {
        if (compresse.length < contenu.length) await writeFile(fichier + fin, compresse);
      }
    }),
  );
}

/**
 * Lit un attribut dans une balise.
 *
 * @param balise - La balise entière, comme « <script src="/a.js"> ».
 * @param nom - Nom de l'attribut.
 * @returns Sa valeur, ou undefined s'il manque.
 */
function attribut(balise: string, nom: string): string | undefined {
  return new RegExp(`\\s${nom}="([^"]*)"`, "i").exec(balise)?.[1];
}

/**
 * Trouve les fichiers de l'application qu'une page charge en s'ouvrant.
 *
 * @param html - La page, telle que Next.js l'a écrite.
 * @returns Leurs adresses, chacune une fois. Une image nommée dans un style, ou chargée plus
 * tard par un script, n'y est pas. Une photo différée non plus : elle attend d'approcher de l'écran.
 */
function charges(html: string): Set<string> {
  const adresses = new Set<string>();
  for (const [balise, nom = ""] of html.matchAll(/<(script|link|img)\s[^>]*>/gi)) {
    // Destiné aux navigateurs anciens : ceux d'aujourd'hui ne le chargent pas.
    if (/\snomodule\b/i.test(balise)) continue;
    if (attribut(balise, "loading")?.toLowerCase() === "lazy") continue;
    const lien = nom.toLowerCase() === "link";
    if (lien && !LIENS_CHARGES.has(attribut(balise, "rel")?.toLowerCase() ?? "")) continue;
    const adresse = attribut(balise, lien ? "href" : "src")?.replace(/[?#].*$/, "");
    if (adresse?.startsWith("/") && !adresse.startsWith("//")) adresses.add(adresse);
  }
  return adresses;
}

/**
 * Pèse la première ouverture de chaque page, en gzip : c'est ce que reçoit tout navigateur,
 * même sans HTTPS.
 *
 * @param dossier - Dossier des pages, déjà passé à {@link compresser}.
 * @returns Une mesure par page, la plus lourde d'abord.
 */
export async function peser(dossier: string): Promise<Mesure[]> {
  const fichiers = new Set(await lister(dossier));
  /**
   * Donne le poids d'un fichier tel qu'il est envoyé.
   *
   * @param chemin - Chemin complet du fichier.
   * @returns Son poids en octets ; 0 s'il manque, car le navigateur ne reçoit alors rien.
   */
  const poids = async (chemin: string) => {
    const envoye = [`${chemin}.gz`, chemin].find((candidat) => fichiers.has(candidat));
    return envoye ? (await stat(envoye)).size : 0;
  };
  const mesures = [...fichiers]
    .filter((fichier) => basename(fichier) === "index.html")
    .map(async (fichier) => {
      const page = `/${relative(dossier, fichier).split(sep).join("/")}`;
      const contenu = [{ nom: basename(fichier), octets: await poids(fichier) }];
      for (const nom of charges(await readFile(fichier, "utf8"))) {
        contenu.push({ nom, octets: await poids(join(dossier, decodeURIComponent(nom))) });
      }
      return {
        page: page.slice(0, -"index.html".length),
        octets: contenu.reduce((somme, { octets }) => somme + octets, 0),
        fichiers: contenu.sort((a, b) => b.octets - a.octets),
      };
    });
  return (await Promise.all(mesures)).sort((a, b) => b.octets - a.octets);
}

/**
 * Écrit un poids pour une personne.
 *
 * @param octets - Le poids.
 * @returns Le poids en Ko, arrondi au-dessus : juste après la limite, il ne la répète pas.
 */
const enKo = (octets: number) => `${Math.ceil(octets / 1024).toString()} Ko`;

/**
 * Compare la page la plus lourde à {@link LIMITE}.
 *
 * @param dossier - Dossier des pages, déjà passé à {@link compresser}.
 * @returns L'avertissement, sur une ligne, ou undefined si toutes les pages sont légères.
 */
export async function controler(dossier: string): Promise<string | undefined> {
  const [lourde] = await peser(dossier);
  if (!lourde || lourde.octets <= LIMITE) return undefined;
  const causes = lourde.fichiers
    .slice(0, 3)
    .map(({ nom, octets }) => `${basename(nom)} (${enKo(octets)})`);
  return (
    `Attention : la page ${lourde.page} pèse ${enKo(lourde.octets)} à la première ouverture, ` +
    `pour ${enKo(LIMITE)} conseillés. Le plus lourd : ${causes.join(", ")}.`
  );
}
