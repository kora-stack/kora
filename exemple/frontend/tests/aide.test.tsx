import { render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Aide } from "@/components/aide";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";

import { COMPTE, essai, json, visiter } from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [{ adresse: "/ventes/", titre: "Ventes", droit: "ventes.lire" }],
}));
vi.mock("@/modules/registre-aide", () => ({
  AIDES: [
    {
      adresse: "/ventes/",
      titre: "Ventes",
      droit: "ventes.lire",
      resume: "Ce que la boutique a vendu.",
      gestes: [
        { dit: "Ajouter une vente", droit: "ventes.ajouter" },
        { dit: "Modifier une vente", droit: "ventes.modifier" },
        { dit: "Supprimer une vente", droit: "ventes.supprimer" },
      ],
      champs: [
        { nom: "Total", dit: "La somme payée." },
        { nom: "Marge", dit: "Ce qui reste.", droit: "ventes.marge" },
      ],
      aSavoir: ["Une vente payée ne se change plus."],
    },
  ],
}));

/**
 * Affiche l'aide à une personne, sous la barre de menu.
 *
 * @param droits - Ses droits.
 * @param limites - Ceux qui ne valent que pour certaines fiches.
 * @param adresse - Page où elle est.
 * @param secours - Si la base est arrêtée.
 */
async function afficher(
  droits: string[],
  limites: unknown[] = [],
  adresse = "/aide/",
  secours = false,
) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours,
    compte: { ...COMPTE, droits, limites },
  });
  visiter(adresse);
  render(
    <Connecte>
      <BarreDuCompte />
      <Aide />
    </Connecte>,
  );
  await screen.findByRole("region", { name: "Partout" });
}

/**
 * Donne les parties affichées.
 *
 * @returns Leurs titres, dans l'ordre.
 */
const parties = () =>
  screen
    .getAllByRole("region")
    .map((partie) => within(partie).getByRole("heading", { level: 2 }).textContent);

describe("l'aide", () => {
  it("ne parle que des pages que la personne peut ouvrir", async () => {
    await afficher([]);
    expect(parties()).toEqual(["Partout", "Mon compte"]);
    // Sans page à ouvrir, le bouton « Chercher » n'est pas là non plus.
    expect(screen.queryByText("Trouver vite")).toBeNull();
    const compte = screen.getByRole("region", { name: "Mon compte" });
    expect(within(compte).getByText("Changer votre mot de passe.")).toBeDefined();
  });

  it("dit comment chercher à qui peut ouvrir une page", async () => {
    await afficher(["ventes.lire"]);
    expect(screen.getByText("Trouver vite")).toBeDefined();
  });

  it("ne promet aucun geste pendant que la base est arrêtée", async () => {
    await afficher(["ventes.lire", "ventes.ajouter"], [], "/aide/", true);
    expect(screen.queryByText("Ce que vous pouvez y faire")).toBeNull();
    expect(
      screen.getByText("Ce que vous pourrez y faire quand la base sera revenue"),
    ).toBeDefined();
    expect(screen.getByText("Quand la base sera revenue, vous pourrez :")).toBeDefined();
  });

  it("dit qu'un droit s'arrête à l'équipe", async () => {
    await afficher(
      ["ventes.lire", "ventes.modifier"],
      [{ droit: "ventes.modifier", portee: "equipe" }],
    );
    expect(
      screen.getByText("Modifier une vente : seulement ce que votre équipe a ajouté"),
    ).toBeDefined();
  });

  it("dit ce que la personne peut faire, et sur quelles fiches", async () => {
    await afficher(
      ["ventes.lire", "ventes.ajouter", "ventes.modifier", "journal.lire"],
      [{ droit: "ventes.modifier", portee: "siennes" }],
    );
    expect(parties()).toEqual(["Partout", "Ventes", "Journal", "Mon compte"]);
    const ventes = screen.getByRole("region", { name: "Ventes" });
    expect(
      within(ventes)
        .getAllByRole("listitem")
        .map((ligne) => ligne.textContent),
    ).toEqual([
      "Ajouter une vente",
      "Modifier une vente : seulement ce que vous avez ajouté",
      "Une vente payée ne se change plus.",
    ]);
    expect(within(ventes).getByRole("link", { name: "Ouvrir « Ventes »" })).toBeDefined();
    const sommaire = screen.getByRole("navigation", { name: "Dans cette page" });
    expect(
      within(sommaire)
        .getAllByRole("link")
        .map((lien) => lien.getAttribute("href")),
    ).toEqual(["#ventes", "#journal"]);
  });

  it("ne montre un champ réservé qu'à qui a son droit", async () => {
    await afficher(["ventes.lire"]);
    expect(screen.getAllByRole("term").map((nom) => nom.textContent)).not.toContain("Marge");
    expect(screen.getByText("La somme payée.")).toBeDefined();
  });

  it("montre un champ réservé à qui a son droit", async () => {
    await afficher(["ventes.lire", "ventes.marge"]);
    expect(screen.getByText("Ce qui reste.")).toBeDefined();
  });

  it("s'ouvre, depuis une page, à ce qu'elle en dit", async () => {
    await afficher(["ventes.lire"], [], "/ventes/");
    const lien = screen.getByRole("link", { name: "Aide" });
    expect(lien.getAttribute("href")).toMatch(/^\/aide\/?#ventes$/);
    // Le nom employé dans l'adresse est bien celui d'une partie.
    expect(document.getElementById("ventes")).toBe(screen.getByRole("region", { name: "Ventes" }));
  });

  it("s'ouvre, depuis une corbeille, à ce qu'elle dit de sa page", async () => {
    await afficher(["ventes.lire"], [], "/ventes/corbeille/");
    expect(screen.getByRole("link", { name: "Aide" }).getAttribute("href")).toMatch(/#ventes$/);
  });

  it("ne mène nulle part de plus depuis elle-même", async () => {
    await afficher(["ventes.lire"]);
    const lien = screen.getByRole("link", { name: "Aide" });
    expect(lien.getAttribute("href")).toMatch(/^\/aide\/?$/);
    expect(lien.getAttribute("aria-current")).toBe("page");
  });

  it("n'emploie pour elle aucun nom qu'un module pourrait prendre", async () => {
    await afficher(["ventes.lire", "journal.lire"]);
    // Un identifiant de module n'a jamais de trait bas.
    const noms = [...document.querySelectorAll("[id]")].map(({ id }) => id);
    expect(noms.filter((nom) => !nom.includes("_"))).toEqual(["ventes", "journal", "compte"]);
    expect(new Set(noms).size).toBe(noms.length);
  });

  it("va à la partie demandée une fois la session lue", async () => {
    const aller = vi.fn();
    Element.prototype.scrollIntoView = aller;
    await afficher(["ventes.lire"], [], "/aide/#ventes");
    // React y va juste après l'affichage, pas pendant.
    await waitFor(() => {
      expect(aller.mock.contexts).toEqual([screen.getByRole("region", { name: "Ventes" })]);
    });
  });
});
