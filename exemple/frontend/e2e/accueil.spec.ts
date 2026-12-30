import { expect, type Page, test } from "@playwright/test";

import type { SessionCourante } from "../src/contrats/comptes";
import type { LireEtatResponse } from "../src/contrats/systeme";
import { NOM_PROJET } from "../src/projet";

/**
 * Donne la ligne qui dit si l'API marche.
 *
 * @param page - Page d'accueil.
 * @returns La ligne, sans l'attente de la session, qui est aussi un état : une annonce
 *   invisible, puis le griot. Prise dans
 *   « main » : pendant qu'il compile, Next.js pose son propre témoin à côté.
 */
function etatDeLApi(page: Page) {
  return page
    .getByRole("main")
    .getByRole("status")
    .and(page.locator(":not(.sr-only)"))
    .filter({ hasNot: page.locator("svg.kg") });
}

// Ces parcours ne parlent pas de comptes : l'API est crue sur parole quand on lui
// demande qui est connecté. La vraie connexion est dans connexion.spec.ts.
test.beforeEach(async ({ page }) => {
  const session: SessionCourante = {
    manque: "rien",
    secours: false,
    compte: {
      id: "019b6e00-0000-7000-8000-000000000001",
      email: "essai@essai.test",
      nom: "Personne d'essai",
      roles: ["Membre"],
      droits: [],
      limites: [],
      double_active: false,
      double_obligatoire: false,
      codes_restants: 0,
    },
  };
  await page.route("**/api/session", (route) => route.fulfill({ json: session }));
});

test("la page d'accueil montre des données venues de l'API", async ({ page }) => {
  // Une page peut sembler juste et avoir levé une erreur : on les relève toutes.
  const erreurs: string[] = [];
  page.on("pageerror", (erreur) => erreurs.push(erreur.message));
  // Ce que la politique de sécurité bloque ne s'écrit que dans la console.
  page.on("console", (ligne) => {
    if (ligne.type() === "error") erreurs.push(ligne.text());
  });

  await page.goto("/");

  await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOM_PROJET);
  await expect(etatDeLApi(page)).toHaveText("En marche");
  await expect(page.getByText(/Heure du serveur/)).toBeVisible();
  // « kora dev » lance la base : elle est prête. Une application installée sans
  // base réglée la dirait indisponible.
  await expect(page.getByText(/^Base de données : /)).toHaveText(
    process.env["KORA_SANS_BASE"] ? /indisponible/ : /prête$/,
  );
  expect(erreurs).toEqual([]);
});

test("sans compte, un projet neuf accueille qui le développe", async ({ page }) => {
  const erreurs: string[] = [];
  page.on("pageerror", (erreur) => erreurs.push(erreur.message));
  page.on("console", (ligne) => {
    if (ligne.type() === "error") erreurs.push(ligne.text());
  });
  const personne: SessionCourante = { manque: "connexion", compte: null, secours: false };
  await page.route("**/api/session", (route) => route.fulfill({ json: personne }));
  await page.goto("/");

  // Une application livrée ne montre jamais cette page.
  if (process.env["KORA_DEV"] !== "1") {
    await expect(page).toHaveURL(/\/connexion\/$/);
    return;
  }
  await expect(page.getByRole("heading", { level: 1, name: "Kora Stack" })).toBeVisible();
  const rack = page.getByRole("region", { name: "État de l'application" });
  await expect(rack.getByText(NOM_PROJET)).toBeVisible();
  await expect(rack.locator('[data-voyant="marche"]')).toHaveCount(3);
  // Rien ne dépasse, même sur un téléphone étroit et avec le texte le plus long.
  const etat: LireEtatResponse = {
    etat: "pret",
    base: "indisponible",
    heure: "2026-12-24T10:00:00Z",
  };
  await page.route("**/api/etat", (route) => route.fulfill({ json: etat }));
  await expect(rack.getByText("ne répond pas")).toBeVisible({ timeout: 10_000 });
  await page.setViewportSize({ width: 320, height: 640 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  expect(erreurs).toEqual([]);

  await page.getByRole("link", { name: "Se connecter" }).click();
  await expect(page).toHaveURL(/\/connexion\/$/);
});

test("une panne de l'API se voit, et « Réessayer » suffit à repartir", async ({ page }) => {
  // L'API est rendue injoignable pour ce navigateur seulement.
  await page.route("**/api/etat", (route) => route.abort());
  await page.goto("/");
  await expect(etatDeLApi(page)).toHaveText("Ne répond pas");

  await page.unroute("**/api/etat");
  await page.getByRole("button", { name: "Réessayer" }).click();

  await expect(etatDeLApi(page)).toHaveText("En marche");
});

test("une adresse inconnue mène à la page 404", async ({ page }) => {
  const reponse = await page.goto("/inconnue");

  expect(reponse?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Page introuvable");
  await page.getByRole("link", { name: "Retour à l'accueil" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOM_PROJET);
});

test("le griot joue pendant l'attente, et reste immobile si on le demande", async ({ page }) => {
  // La réponse n'arrive que quand le test le décide.
  const { promise, resolve } = Promise.withResolvers<undefined>();
  await page.route("**/api/session", async (route) => {
    await promise;
    await route.fallback();
  });
  await page.goto("/");

  const griot = page.locator("svg.kg");
  await expect(griot).toBeVisible();
  await expect(griot.locator(".kg-anime").first()).toBeVisible();
  await expect(griot.locator(".kg-fixe").first()).toBeHidden();
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(griot.locator(".kg-anime").first()).toBeHidden();
  await expect(griot.locator(".kg-fixe").first()).toBeVisible();

  resolve(undefined);
  await expect(page.getByText("Personne d'essai")).toBeVisible();
  await expect(griot).toHaveCount(0);
});

test("changer de page ne fait pas attendre, même si l'API tarde", async ({ page }) => {
  const compte = {
    id: "019b6e00-0000-7000-8000-000000000001",
    email: "essai@essai.test",
    nom: "Personne d'essai",
    roles: ["Administrateur"],
    droits: ["comptes.gerer"],
    limites: [],
    double_active: true,
    double_obligatoire: false,
    codes_restants: 8,
  };
  const session: SessionCourante = { manque: "rien", secours: false, compte };
  await page.route("**/api/session", (route) => route.fulfill({ json: session }));
  await page.route("**/api/utilisateurs**", (route) =>
    route.fulfill({ json: { total: 0, pages: 0, elements: [] } }),
  );
  await page.route("**/api/utilisateurs/roles", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/validation/blocages", (route) =>
    route.fulfill({ json: { etapes: [], demandes: [], nombre: 0 } }),
  );
  await page.goto("/");
  const lien = page.getByRole("link", { name: "Utilisateurs" });
  await expect(lien).toBeVisible();

  // À partir d'ici, la question « qui est connecté ? » reste sans réponse.
  let relue = 0;
  await page.route("**/api/session", () => {
    relue++;
  });
  await lien.click();

  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Utilisateurs");
  await expect(page.getByText("Personne d'essai")).toBeVisible();
  await expect.poll(() => relue).toBeGreaterThan(0);
  await expect(page.locator("svg.kg")).toHaveCount(0);
  await expect(page.getByText("Chargement…")).toHaveCount(0);
});

test("l'onglet et l'écran d'accueil d'un téléphone ont leur icône", async ({ page }) => {
  await page.goto("/");

  for (const genre of ["icon", "apple-touch-icon"]) {
    const adresse = await page.locator(`link[rel="${genre}"]`).getAttribute("href");
    // Demandée par la page : le nom d'un client peut n'être connu que du navigateur.
    const [code, nature] = await page.evaluate(async (chemin) => {
      const reponse = await fetch(chemin);
      return [reponse.status, reponse.headers.get("content-type")] as const;
    }, adresse ?? "");
    expect(code).toBe(200);
    expect(nature).toMatch(/^image\//);
  }
});

test("aucun fichier ne vient d'un autre serveur", async ({ page, baseURL }) => {
  // L'application doit marcher sur un réseau sans accès à Internet.
  const origine = new URL(baseURL ?? "").origin;
  const ailleurs: string[] = [];
  page.on("request", (requete) => {
    const url = new URL(requete.url());
    if (url.protocol.startsWith("http") && url.origin !== origine) ailleurs.push(requete.url());
  });

  await page.goto("/");
  await expect(etatDeLApi(page)).toHaveText("En marche");

  expect(ailleurs).toEqual([]);
});

test("un script glissé dans la page ne s'exécute pas", async ({ page }) => {
  await page.goto("/");

  const execute = await page.evaluate(() => {
    const script = document.createElement("script");
    script.textContent = "window.name = 'execute'";
    document.body.append(script);
    return window.name === "execute";
  });

  // « kora dev » laisse passer les scripts de Next.js, donc aussi celui-ci.
  expect(execute).toBe(process.env["KORA_DEV"] === "1");
});
