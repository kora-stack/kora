// @vitest-environment node
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, relative, sep } from "node:path";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { nommerLesSegments } from "../outils/segments";

let dossier: string;

/**
 * Écrit des fichiers du front d'essai, chacun avec son propre chemin pour contenu.
 *
 * @param noms - Leurs chemins depuis le dossier, avec des « / ».
 */
async function ecrire(...noms: string[]) {
  for (const nom of noms) {
    await mkdir(dirname(join(dossier, nom)), { recursive: true });
    await writeFile(join(dossier, nom), nom);
  }
}

/**
 * Liste le front d'essai, dossiers compris.
 *
 * @returns Les chemins, avec des « / », dans l'ordre. Un dossier finit par « / ».
 */
async function lister(): Promise<string[]> {
  const entrees = await readdir(dossier, { recursive: true, withFileTypes: true });
  return entrees
    .map((e) => {
      const chemin = relative(dossier, join(e.parentPath, e.name)).split(sep).join("/");
      return e.isDirectory() ? `${chemin}/` : chemin;
    })
    .sort();
}

/** Ce que Next.js 16.5.3 écrit sous Windows, vu sur Windows Server 2025. */
const WINDOWS = [
  "__next._tree.txt",
  "__next.__PAGE__.txt",
  "clients/__next._tree.txt",
  "clients/__next.clients/__PAGE__.txt",
  "clients/index.html",
  "clients/corbeille/__next._tree.txt",
  "clients/corbeille/__next.clients/corbeille/__PAGE__.txt",
];
/** Les mêmes sous Linux : les noms que la page demande. */
const LINUX = [
  "__next._tree.txt",
  "__next.__PAGE__.txt",
  "clients/__next._tree.txt",
  "clients/__next.clients.__PAGE__.txt",
  "clients/index.html",
  "clients/corbeille/__next._tree.txt",
  "clients/corbeille/__next.clients.corbeille.__PAGE__.txt",
];

beforeEach(async () => {
  dossier = await mkdtemp(join(tmpdir(), "front-"));
});
afterEach(async () => {
  await rm(dossier, { recursive: true });
});

describe("nommerLesSegments", () => {
  it("donne aux fichiers compilés sous Windows le nom que la page demande", async () => {
    await ecrire(...LINUX);
    const attendu = await lister();
    await rm(dossier, { recursive: true });
    await ecrire(...WINDOWS);
    await nommerLesSegments(dossier);
    // Les dossiers vidés sont partis aussi.
    expect(await lister()).toEqual(attendu);
    expect(
      await readFile(
        join(dossier, "clients/corbeille/__next.clients.corbeille.__PAGE__.txt"),
        "utf8",
      ),
    ).toBe("clients/corbeille/__next.clients/corbeille/__PAGE__.txt");
  });

  it("nomme aussi une page à paramètre, un groupe de pages et une fenêtre à part", async () => {
    await ecrire(
      "salles/7/__next._tree.txt",
      "salles/7/__next.!KHRoZWF0cmUp/salles/$d$numero/__PAGE__.txt",
      "salles/7/__next.!KHRoZWF0cmUp/@plan/__PAGE__.txt",
    );
    await nommerLesSegments(dossier);
    expect((await readdir(join(dossier, "salles/7"))).sort()).toEqual([
      "__next.!KHRoZWF0cmUp.@plan.__PAGE__.txt",
      "__next.!KHRoZWF0cmUp.salles.$d$numero.__PAGE__.txt",
      "__next._tree.txt",
    ]);
  });

  it("ne change rien à des pages déjà bien nommées, même relancé", async () => {
    await ecrire(...LINUX, "_next/static/chunks/a.js", "clients/__next.clients.__PAGE__.txt.br");
    const avant = await lister();
    await nommerLesSegments(dossier);
    await nommerLesSegments(dossier);
    expect(await lister()).toEqual(avant);
  });

  it("s'arrête si deux fichiers différents visent le même nom, sans rien écraser", async () => {
    await ecrire(...WINDOWS, "clients/__next.clients.__PAGE__.txt");
    await expect(nommerLesSegments(dossier)).rejects.toThrow(
      "clients/__next.clients.__PAGE__.txt existe déjà, avec un autre contenu",
    );
    expect(await readFile(join(dossier, "clients/__next.clients.__PAGE__.txt"), "utf8")).toBe(
      "clients/__next.clients.__PAGE__.txt",
    );
  });

  it("garde un seul de deux fichiers identiques", async () => {
    await ecrire(...WINDOWS);
    const double = join(dossier, "clients/__next.clients.__PAGE__.txt");
    await writeFile(double, "clients/__next.clients/__PAGE__.txt");
    await nommerLesSegments(dossier);
    expect(await readdir(join(dossier, "clients"))).not.toContain("__next.clients");
  });

  it("refuse une page que le navigateur demanderait en vain, et la nomme", async () => {
    await ecrire(...LINUX, "devis/__next._tree.txt", "devis/index.html");
    await expect(nommerLesSegments(dossier)).rejects.toThrow("/devis/");
  });
});
