import { execSync } from "node:child_process";

import { expect, type Page, test } from "@playwright/test";

// PostgreSQL s'arrête pour de vrai pendant qu'une personne travaille, puis revient. Ces
// commandes disent comment, là où l'application tourne : dans un conteneur, sur un autre
// serveur… KORA_LIEN donne le lien d'un compte sans droit sensible, comme un membre.
const LIEN = process.env.KORA_LIEN ?? "";
const ARRETER = process.env.KORA_ARRETER_BASE ?? "";
const RELANCER = process.env.KORA_RELANCER_BASE ?? "";
/** Facultative : relance l'application pendant la panne. */
const REDEMARRER = process.env.KORA_REDEMARRER_APPLICATION;
const MOT_DE_PASSE = "quatre girafes boivent du bissap";
/** Le bandeau demande toutes les 15 secondes si la base est revenue. */
const RETOUR = { timeout: 45_000 };

/**
 * Cherche le bandeau de la panne.
 *
 * @param page - La page.
 * @returns Le bandeau, présent ou non.
 */
function bandeau(page: Page) {
  return page.getByRole("alert").filter({ hasText: "Votre session reste ouverte" });
}

test("la base s'arrête, on reste connecté, puis tout reprend", async ({ browser, page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto(LIEN);
  await page.getByLabel("Votre nom").fill("Mariam Diallo");
  const email = await page.getByLabel("Adresse e-mail").inputValue();
  await page.getByLabel("Nouveau mot de passe").fill(MOT_DE_PASSE);
  await page.getByRole("button", { name: "Enregistrer et se connecter" }).click();
  await expect(page.getByRole("link", { name: "Mariam Diallo" })).toBeVisible();

  // La même personne, dans un autre navigateur : elle s'y déconnectera pendant la panne.
  const autre = await browser.newContext();
  const ailleurs = await autre.newPage();
  await ailleurs.goto("/connexion/");
  await expect(ailleurs.getByRole("button", { name: "Se connecter" })).toBeEnabled();
  await ailleurs.getByLabel("Adresse e-mail").fill(email);
  await ailleurs.getByLabel("Mot de passe", { exact: true }).fill(MOT_DE_PASSE);
  await ailleurs.getByRole("button", { name: "Se connecter" }).click();
  await expect(ailleurs.getByRole("link", { name: "Mariam Diallo" })).toBeVisible();

  await page.goto("/compte/");
  const activer = page.getByRole("button", { name: "Activer" });
  await expect(activer).toBeVisible();
  // La copie suit une connexion dans la seconde.
  await page.waitForTimeout(3_000);

  execSync(ARRETER, { stdio: "inherit" });
  try {
    // Rien n'annonce la panne à la page : le premier geste refusé la montre.
    await activer.click();
    await expect(bandeau(page)).toBeVisible();
    await expect(activer).toBeHidden();
    const depasse = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(depasse).toBe(0);

    if (REDEMARRER) {
      execSync(REDEMARRER, { stdio: "inherit" });
      await expect
        .poll(
          () =>
            page.evaluate(() =>
              fetch("/api/session").then(
                (reponse) => reponse.status,
                () => 0,
              ),
            ),
          { timeout: 60_000 },
        )
        .toBe(200);
    }
    await page.goto("/");
    await expect(page.getByRole("link", { name: "Mariam Diallo" })).toBeVisible();
    await expect(bandeau(page)).toBeVisible();

    await ailleurs.goto("/");
    await ailleurs.getByRole("button", { name: "Se déconnecter" }).click();
    await expect(ailleurs).toHaveURL(/\/connexion\/$/);
    await expect(ailleurs.getByText("dès son retour")).toBeVisible();
    await page.goto("/compte/");
    await expect(page.getByText("reviendra avec la base de données")).toBeVisible();
  } finally {
    execSync(RELANCER, { stdio: "inherit" });
  }

  // Sans recharger la page.
  await expect(bandeau(page)).toHaveCount(0, RETOUR);
  await activer.click();
  await expect(page.getByRole("img", { name: "Image à scanner avec le téléphone" })).toBeVisible();
  await expect(ailleurs.getByText("dès son retour")).toHaveCount(0, RETOUR);
  // La déconnexion faite sans la base tient toujours.
  await ailleurs.goto("/compte/");
  await expect(ailleurs).toHaveURL(/\/connexion\//);
  await autre.close();
});
