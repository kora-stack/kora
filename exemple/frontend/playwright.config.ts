import { defineConfig } from "@playwright/test";

// Parcours dans un vrai navigateur, sur une application déjà lancée : ces tests ne
// lancent rien eux-mêmes, et le port n'est jamais connu d'avance.
const adresse = process.env.KORA_URL;
if (!adresse) {
  throw new Error("KORA_URL n'est pas réglé : donnez l'adresse affichée par « kora dev ».");
}

export default defineConfig({
  testDir: "e2e",
  // Refuse un « test.only » oublié, qui ferait sauter tous les autres.
  forbidOnly: true,
  // Ces deux parcours emploient un lien, qui ne sert qu'une fois : ils se demandent à
  // part, et jamais ensemble. Le second arrête la base de données.
  testIgnore: [
    ...(process.env.KORA_LIEN && !process.env.KORA_ARRETER_BASE ? [] : ["connexion.spec.ts"]),
    ...(process.env.KORA_LIEN && process.env.KORA_ARRETER_BASE ? [] : ["secours.spec.ts"]),
  ],
  use: { baseURL: adresse, locale: "fr-FR" },
});
