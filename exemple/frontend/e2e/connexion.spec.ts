import { expect, type Page, test } from "@playwright/test";

import { NOM_PROJET } from "../src/projet";
import { codeDuTelephone, eviterLaBascule } from "./telephone";

// Vie d'un compte, du lien reçu à la reconnexion. KORA_LIEN donne ce lien : celui
// qu'affiche « kora dev » la première fois, ou « kora-wrapper compte inviter ».
const LIEN = process.env.KORA_LIEN ?? "";
/** Administrateur du premier parcours, que les suivants emploient. */
const administrateur = { email: "", secours: "", autreSecours: "" };
const MOT_DE_PASSE = "quatre girafes boivent du bissap";

/**
 * Donne l'e-mail et le mot de passe sur la page de connexion.
 *
 * @param page - La page, déjà à cette adresse.
 * @param email - Adresse du compte.
 */
async function seConnecter(page: Page, email: string) {
  await expect(page.getByRole("button", { name: "Se connecter" })).toBeEnabled();
  await page.getByLabel("Adresse e-mail").fill(email);
  // Au clavier seul, comme le ferait une personne sans souris.
  await page.keyboard.press("Tab");
  await page.keyboard.type(MOT_DE_PASSE);
  await page.keyboard.press("Enter");
}

/**
 * Donne au navigateur un appareil qui garde des clés d'accès, et dont le doigt est toujours bon.
 *
 * @param page - La page. L'appareil disparaît avec elle.
 */
async function poserSonDoigt(page: Page) {
  const navigateur = await page.context().newCDPSession(page);
  await navigateur.send("WebAuthn.enable");
  await navigateur.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });
}

/**
 * Contrôle que rien ne dépasse sur le côté.
 *
 * @param page - La page, avec la largeur à essayer.
 */
async function tientDansLaPage(page: Page) {
  const depasse = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(depasse).toBe(0);
}

/**
 * Donne un droit à un rôle, le lui retire après avoir lu qui le perd, puis revient en arrière.
 *
 * @param page - Une page de l'administrateur.
 * @param role - Nom du rôle, qui n'a encore aucun droit.
 * @param personne - Nom de la seule personne qui l'a.
 */
async function changerSansSurprise(page: Page, role: string, personne: string) {
  const fenetre = page.getByRole("dialog");
  const droit = fenetre.getByRole("checkbox", { name: /Voir les utilisateurs/ });
  const ouvrir = async (bouton: string) => {
    const liste = page.getByRole("list", { name: "Rôles" });
    const bloc = liste.getByRole("listitem").filter({ hasText: role });
    // La liste est relue après chaque geste.
    await expect(bloc).toBeVisible();
    if (!(await bloc.getByRole("button", { name: bouton }).isVisible())) {
      await bloc.getByText(role).click();
    }
    await bloc.getByRole("button", { name: bouton }).click();
  };
  await page.getByRole("link", { name: "Rôles" }).click();
  // Personne n'y perd : la page enregistre sans rien demander.
  await ouvrir("Modifier");
  await droit.check();
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await expect(fenetre).toHaveCount(0);

  await ouvrir("Modifier");
  await droit.uncheck();
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await expect(fenetre).toContainText(`${personne} ne pourra plus.`);
  await tientDansLaPage(page);
  // Renoncer rend la saisie, telle quelle.
  await page.getByRole("button", { name: "Annuler" }).click();
  await expect(droit).not.toBeChecked();
  await page.getByRole("button", { name: "Enregistrer" }).click();
  await page.getByRole("button", { name: "Changer le rôle" }).click();
  await expect(fenetre).toHaveCount(0);

  await ouvrir("Versions");
  await expect(fenetre).toContainText("Version 3, celle d'aujourd'hui");
  await tientDansLaPage(page);
  await page.getByRole("button", { name: "Revenir à la version 2" }).click();
  await expect(fenetre).toHaveCount(0);
  await ouvrir("Modifier");
  await expect(droit).toBeChecked();
  await page.keyboard.press("Escape");
}

// Les autres parcours ont besoin du compte que le premier crée.
test.describe.configure({ mode: "serial" });

test("un lien, un mot de passe, un téléphone, puis une reconnexion", async ({ page }) => {
  // Une attente de 30 secondes est possible, entre deux codes du téléphone.
  test.setTimeout(90_000);
  const erreurs: string[] = [];
  page.on("pageerror", (erreur) => erreurs.push(erreur.message));
  page.on("console", (ligne) => {
    // Chrome écrit aussi une ligne pour chaque refus voulu de l'API.
    const refus = ligne.text().startsWith("Failed to load resource");
    if (ligne.type() === "error" && !refus) erreurs.push(ligne.text());
  });

  // Sans compte, l'accueil mène à la connexion ; « kora dev » montre d'abord la bienvenue.
  await page.goto("/");
  if (process.env.KORA_DEV === "1") {
    await page.getByRole("link", { name: "Se connecter" }).click();
  }
  await expect(page).toHaveURL(/\/connexion\/$/);

  // Le lien : le jeton quitte l'adresse, et ne sert plus après.
  await page.goto(LIEN);
  await expect(page.getByLabel("Adresse e-mail")).toHaveValue(/@/);
  const email = await page.getByLabel("Adresse e-mail").inputValue();
  await expect(page).toHaveURL(/\/activer\/$/);
  await page.getByLabel("Votre nom").fill("Awa Koné");
  await page.getByLabel("Nouveau mot de passe").fill("azerty");
  await page.getByRole("button", { name: "Enregistrer et se connecter" }).click();
  await expect(page.getByLabel("Nouveau mot de passe")).toHaveAccessibleDescription(/12/);
  await page.getByLabel("Nouveau mot de passe").fill(MOT_DE_PASSE);
  await page.getByRole("button", { name: "Montrer le mot de passe" }).click();
  await expect(page.getByLabel("Nouveau mot de passe")).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Enregistrer et se connecter" }).click();

  // « kora dev » n'exige pas la double authentification : on y va soi-même.
  if (process.env.KORA_DEV === "1") {
    await page.getByRole("link", { name: "Awa Koné" }).click();
  }
  await expect(page).toHaveURL(/\/compte\/$/);
  await page.getByRole("button", { name: "Activer" }).click();
  const image = page.getByRole("img", { name: "Image à scanner avec le téléphone" });
  // Une image bloquée par la politique de sécurité aurait une largeur nulle.
  await expect
    .poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth))
    .toBeGreaterThan(100);
  const secret = await page.getByText(/^([A-Z2-7]{4} ?)+$/).innerText();
  await eviterLaBascule(page);
  await page.getByLabel("Code du téléphone").fill(codeDuTelephone(secret));
  await page.getByRole("button", { name: "Activer" }).click();
  const codes = page.getByRole("list", { name: "Codes de secours" }).getByRole("listitem");
  await expect(codes).toHaveCount(10);
  const secours = await codes.first().innerText();
  Object.assign(administrateur, {
    email,
    secours: await codes.last().innerText(),
    autreSecours: await codes.nth(1).innerText(),
  });
  await page.getByRole("button", { name: "J'ai gardé mes codes" }).click();
  await expect(page.getByText("Codes de secours restants : 10.")).toBeVisible();

  // Le nom et la déconnexion sont sur l'accueil.
  await page.getByRole("link", { name: "Retour à l'application" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(NOM_PROJET);
  await page.getByRole("button", { name: "Se déconnecter" }).click();
  await expect(page).toHaveURL(/\/connexion\/$/);
  await page.goBack();
  if (process.env.KORA_DEV === "1") {
    await expect(page.getByRole("link", { name: "Se connecter" })).toBeVisible();
  } else {
    await expect(page).toHaveURL(/\/connexion\//);
  }

  // Reconnexion avec le téléphone ; on revient à la page demandée.
  await page.goto("/compte/?depuis=essai");
  await expect(page).toHaveURL(/\/connexion\/\?retour=/);
  await seConnecter(page, email);
  await expect(page.getByLabel("Code du téléphone")).toBeFocused();
  await page.keyboard.type(codeDuTelephone(secret, 1));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/compte\/\?depuis=essai$/);
  await page.getByRole("button", { name: "Se déconnecter" }).click();
  await expect(page).toHaveURL(/\/connexion\/$/);

  // Puis avec un code de secours, qui ne sert qu'une fois.
  await seConnecter(page, email);
  await page.getByRole("button", { name: "Téléphone perdu ?" }).click();
  await page.keyboard.type(secours);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("link", { name: "Awa Koné" })).toBeVisible();
  await page.getByRole("link", { name: "Awa Koné" }).click();
  await expect(page.getByText("Codes de secours restants : 9.")).toBeVisible();

  await page.goto(LIEN);
  await expect(page.getByRole("alert").first()).toContainText(/ne sert plus|plus valable/);
  expect(erreurs).toEqual([]);
});

test("un rôle, une invitation, puis un compte désactivé", async ({ browser, page }) => {
  // Le nom le plus long permis, sans espace : la page doit le couper, même étroite.
  const role = `Caisse${"é".repeat(54)}`;
  const courriel = "koffi@essai.test";
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto("/connexion/");
  await seConnecter(page, administrateur.email);
  await page.getByRole("button", { name: "Téléphone perdu ?" }).click();
  await page.keyboard.type(administrateur.secours);
  await page.keyboard.press("Enter");

  // Un rôle, sans la souris.
  await page.getByRole("link", { name: "Rôles" }).click();
  const creer = page.getByRole("button", { name: "Créer un rôle" });
  await creer.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Nom du rôle")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(creer).toBeFocused();
  await page.keyboard.press("Enter");
  await page.keyboard.type(role);
  await page.keyboard.press("Enter");
  await expect(page.getByText("Rôle créé.")).toBeVisible();
  await expect(page.getByText(role)).toBeVisible();
  await tientDansLaPage(page);

  // Une invitation, dont le lien ne se montre qu'une fois.
  await page.getByRole("link", { name: "Utilisateurs" }).click();
  await page.getByRole("button", { name: "Inviter une personne" }).click();
  await page.getByLabel("Adresse e-mail").fill(courriel);
  await page.getByRole("dialog").getByRole("checkbox", { name: role }).check();
  await page.getByRole("button", { name: "Créer le lien" }).click();
  const lien = await page.getByLabel("Lien à envoyer").inputValue();
  await tientDansLaPage(page);
  await page.getByRole("button", { name: "Fermer" }).click();
  await expect(page.getByText("Invitation en attente")).toBeVisible();
  await tientDansLaPage(page);

  // La personne entre, dans un autre navigateur, et ne voit pas ce que son rôle ne permet pas.
  const autre = await browser.newContext();
  const koffi = await autre.newPage();
  await koffi.goto(lien);
  await koffi.getByLabel("Votre nom").fill("Koffi Yao");
  await koffi.getByLabel("Nouveau mot de passe").fill(MOT_DE_PASSE);
  await koffi.getByRole("button", { name: "Enregistrer et se connecter" }).click();
  await expect(koffi.getByRole("link", { name: "Koffi Yao" })).toBeVisible();
  await expect(koffi.getByRole("link", { name: "Utilisateurs" })).toHaveCount(0);
  // Par la page : le navigateur est parfois seul à connaître le nom du serveur.
  expect(await koffi.evaluate(async () => (await fetch("/api/utilisateurs")).status)).toBe(403);
  await koffi.goto("/utilisateurs/");
  await expect(koffi.getByText("ne donne pas accès à cette page")).toBeVisible();

  await changerSansSurprise(page, role, "Koffi Yao");

  // Son compte est désactivé : sa page suivante le mène à la connexion.
  await page.getByRole("link", { name: "Utilisateurs" }).click();
  await page.getByLabel("Chercher un nom ou une adresse").fill("yao");
  await page.getByText("Koffi Yao").click();
  await page.getByRole("button", { name: "Désactiver" }).click();
  // Le curseur part du choix sans risque.
  await expect(page.getByRole("button", { name: "Annuler" })).toBeFocused();
  await page.getByRole("dialog").getByRole("button", { name: "Désactiver" }).click();
  await expect(page.getByText("Compte désactivé.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Réactiver" })).toBeFocused();
  await koffi.goto("/compte/");
  await expect(koffi).toHaveURL(/\/connexion\//);
  await autre.close();
});

test("une clé d'accès, sans adresse, ni mot de passe, ni code", async ({ page, baseURL }) => {
  // « kora dev » donne une adresse IP, où les navigateurs refusent les clés.
  const adresse = (baseURL ?? "").replace("127.0.0.1", "localhost");
  await poserSonDoigt(page);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto(`${adresse}/connexion/?retour=%2Fcompte%2F`);
  await seConnecter(page, administrateur.email);
  await page.getByRole("button", { name: "Téléphone perdu ?" }).click();
  await page.keyboard.type(administrateur.autreSecours);
  await page.keyboard.press("Enter");

  await page.getByRole("button", { name: "Ajouter une clé d'accès" }).click();
  await page.getByLabel("Nom de la clé").fill("Téléphone");
  await page.getByRole("button", { name: "Créer la clé" }).click();
  await expect(page.getByText("Clé créée.")).toBeVisible();
  await tientDansLaPage(page);
  await page.getByRole("button", { name: "Se déconnecter" }).click();
  await page.getByRole("button", { name: "Entrer avec une clé d'accès" }).click();
  await page.getByRole("link", { name: "Awa Koné" }).click();
  await expect(page.getByText(/employée le/)).toBeVisible();

  // Retirée, elle n'ouvre plus rien, même si l'appareil l'a encore.
  await page.getByRole("button", { name: "Retirer la clé Téléphone" }).click();
  await expect(page.getByText("Clé retirée")).toBeVisible();
  await page.getByRole("button", { name: "Se déconnecter" }).click();
  await page.getByRole("button", { name: "Entrer avec une clé d'accès" }).click();
  await expect(page.getByRole("alert").first()).toContainText("n'ouvre aucun compte ici");
});
