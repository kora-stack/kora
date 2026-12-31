/**
 * Noms des fichiers qu'une page demande quand on clique sur un lien. compresser.ts s'en sert,
 * juste après « next build ».
 *
 * Next.js écrit un tel fichier par page, dans son dossier. Le navigateur demande
 * « clients/__next.clients.__PAGE__.txt ». Sous Linux, c'est bien ce nom. Sous Windows,
 * Next.js 16.5.3 écrit « clients\__next.clients\__PAGE__.txt », un dossier et un fichier : son
 * export remplace les « / » par des points, et Windows sépare les dossiers par des « \ »
 * (dist/export/index.js, collectSegmentPaths). Le serveur répond alors « introuvable », et la
 * page reste blanche si le clic arrive pendant son chargement d'avance.
 *
 * Sous Linux, ou le jour où Next.js se corrige, rien n'est changé : seul le contrôle reste.
 */
import { readdir, readFile, rename, rm } from "node:fs/promises";
import { dirname, join, relative, sep } from "node:path";

/** Début du nom des fichiers des pages. Celui du programme, « _next », n'en est pas un. */
const DEBUT = "__next.";
/** Le plan d'une page : Next.js en écrit un à côté du fichier de chaque page. */
const PLAN = "__next._tree.txt";
/** Fin du nom du fichier d'une page. */
const PAGE = "__PAGE__.txt";

/**
 * Donne à chaque fichier le nom que le navigateur demande, puis contrôle qu'aucune page n'en
 * manque. Elle peut être relancée.
 *
 * @param dossier - Dossier que « next build » vient d'écrire.
 * @throws Error si deux fichiers différents visent le même nom, ou si une page n'a pas le sien.
 */
export async function nommerLesSegments(dossier: string): Promise<void> {
  const fichiers = (await readdir(dossier, { recursive: true, withFileTypes: true }))
    .filter((e) => e.isFile())
    .map((e) => relative(dossier, join(e.parentPath, e.name)).split(sep));
  const noms = new Set(fichiers.map((morceaux) => morceaux.join("/")));
  const vides = new Set<string>();
  for (const morceaux of fichiers) {
    const debut = morceaux.findIndex((morceau) => morceau.startsWith(DEBUT));
    // Pas un fichier de page, ou déjà le bon nom.
    if (debut < 0 || debut === morceaux.length - 1) continue;
    const ancien = morceaux.join("/");
    const nouveau = [...morceaux.slice(0, debut), morceaux.slice(debut).join(".")].join("/");
    if (noms.has(nouveau)) {
      const [un, deux] = await Promise.all(
        [ancien, nouveau].map((nom) => readFile(join(dossier, nom))),
      );
      if (!un?.equals(deux ?? Buffer.alloc(0))) {
        throw new Error(
          `${nouveau} existe déjà, avec un autre contenu que ${ancien}. ` +
            "Effacez le dossier « out » du front-end, puis compilez de nouveau.",
        );
      }
    } else {
      await rename(join(dossier, ancien), join(dossier, nouveau));
    }
    noms.delete(ancien);
    noms.add(nouveau);
    vides.add(join(dossier, ...morceaux.slice(0, debut + 1)));
  }
  // Tous leurs fichiers ont été déplacés ci-dessus, ou sont en double.
  await Promise.all([...vides].map((vide) => rm(vide, { recursive: true })));
  controler(noms);
}

/**
 * Contrôle que chaque page a son fichier.
 *
 * @param noms - Chemins des fichiers compilés, avec des « / ».
 * @throws Error si une page n'a pas le sien : un clic y mènerait à une page blanche.
 */
function controler(noms: Set<string>) {
  const servies = new Set(
    [...noms]
      .filter((nom) => nom.endsWith(PAGE) && nom.slice(nom.lastIndexOf("/") + 1).startsWith(DEBUT))
      .map((nom) => dirname(nom)),
  );
  const perdues = [...noms]
    .filter((nom) => nom === PLAN || nom.endsWith(`/${PLAN}`))
    .map((nom) => dirname(nom))
    .filter((page) => !servies.has(page))
    .map((page) => (page === "." ? "/" : `/${page}/`));
  if (perdues.length > 0) {
    throw new Error(
      `Un clic mènerait à une page blanche : il manque le fichier « ${DEBUT}….${PAGE} » de ` +
        `${perdues.sort().join(", ")}. Les pages compilées ne sont pas complètes.`,
    );
  }
}
