// @vitest-environment node
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { brotliDecompressSync, gunzipSync, gzipSync } from "node:zlib";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { compresser, controler, LIMITE, peser } from "../outils/compression";

/** Texte assez long pour être compressé, et qui se compresse bien. */
const LONG = "bonjour ".repeat(500);
let dossier: string;

/**
 * Écrit un fichier du front d'essai.
 *
 * @param nom - Chemin depuis le dossier.
 * @param contenu - Ce qu'il contient.
 */
async function ecrire(nom: string, contenu: string | Buffer) {
  await mkdir(dirname(join(dossier, nom)), { recursive: true });
  await writeFile(join(dossier, nom), contenu);
}

/**
 * Fabrique un contenu qui ne se compresse pas.
 *
 * @param taille - Nombre d'octets.
 * @returns Toujours le même contenu pour une même taille.
 */
function bruit(taille: number): Buffer {
  let graine = 1;
  return Buffer.from(
    Array.from({ length: taille }, () => {
      graine = (graine * 48271) % 2147483647;
      return graine & 255;
    }),
  );
}

beforeEach(async () => {
  dossier = await mkdtemp(join(tmpdir(), "front-"));
});
afterEach(async () => {
  await rm(dossier, { recursive: true });
});

describe("compresser", () => {
  it("écrit les deux versions d'un fichier texte, qui redonnent l'original", async () => {
    await ecrire("a/index.html", LONG);
    await compresser(dossier);
    expect(gunzipSync(await readFile(join(dossier, "a/index.html.gz"))).toString()).toBe(LONG);
    expect(brotliDecompressSync(await readFile(join(dossier, "a/index.html.br"))).toString()).toBe(
      LONG,
    );
    expect(await readFile(join(dossier, "a/index.html"), "utf8")).toBe(LONG);
  });

  it("laisse un petit fichier, une image, et ce qui ne rétrécit pas", async () => {
    await ecrire("petit.js", "1");
    await ecrire("photo.png", LONG);
    await ecrire("bruit.js", bruit(4000));
    await compresser(dossier);
    expect((await readdir(dossier)).sort()).toEqual(["bruit.js", "petit.js", "photo.png"]);
  });

  it("peut être relancé sans compresser ce qui l'est déjà", async () => {
    await ecrire("a.css", LONG);
    await compresser(dossier);
    await compresser(dossier);
    expect((await readdir(dossier)).sort()).toEqual(["a.css", "a.css.br", "a.css.gz"]);
  });
});

describe("peser", () => {
  it("compte une fois chaque fichier que la page charge, en gzip", async () => {
    const page =
      '<link rel="stylesheet" href="/s.css"/><link rel="icon" href="/i.png?v=1"/>' +
      '<link rel="apple-touch-icon" href="/autre.js"/>' +
      '<script src="/a.js" async=""></script><script src="/a.js"></script>' +
      '<script src="/vieux.js" noModule=""></script><script>1</script>' +
      '<img src="/photo.png"/><img src="data:image/png;base64,AA"/>' +
      '<img loading="lazy" src="/autre.js"/>' +
      '<link rel="canonical" href="/autre.js"/><script src="https://ailleurs.test/b.js"></script>';
    await ecrire("index.html", page);
    await ecrire("s.css", LONG);
    await ecrire("a.js", LONG);
    for (const nom of ["i.png", "photo.png", "vieux.js", "autre.js"]) await ecrire(nom, bruit(100));
    await compresser(dossier);

    const [mesure] = await peser(dossier);

    const texte = gzipSync(LONG, { level: 9 }).length;
    expect(mesure?.page).toBe("/");
    expect(mesure?.octets).toBe(page.length + 2 * texte + 200);
    expect(mesure?.fichiers.map(({ nom }) => nom).sort()).toEqual([
      "/a.js",
      "/i.png",
      "/photo.png",
      "/s.css",
      "index.html",
    ]);
  });

  it("donne la page la plus lourde d'abord", async () => {
    await ecrire("index.html", "<p>");
    await ecrire("ventes/index.html", "<p>Les ventes</p>");
    expect((await peser(dossier)).map(({ page }) => page)).toEqual(["/ventes/", "/"]);
  });
});

describe("controler", () => {
  it("ne dit rien à la limite", async () => {
    await ecrire("index.html", bruit(LIMITE));
    expect(await controler(dossier)).toBeUndefined();
  });

  it("nomme la page trop lourde et ce qui pèse le plus", async () => {
    await ecrire("ventes/index.html", '<script src="/carte.js"></script>');
    await ecrire("carte.js", bruit(LIMITE));
    const message = await controler(dossier);
    expect(message).toContain("la page /ventes/ pèse 201 Ko");
    expect(message).toContain("carte.js (200 Ko)");
    // « kora build » reconnaît l'avertissement à ce début, et n'en lit qu'une ligne.
    expect(message).toMatch(/^Attention : [^\n]+$/);
  });
});
