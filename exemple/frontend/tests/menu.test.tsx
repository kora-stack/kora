import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";

import { COMPTE, essai, json, visiter } from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [
    { adresse: "/achats/", titre: "Achats", droit: "achats.lire" },
    { adresse: "/ventes/", titre: "Ventes", droit: "ventes.lire" },
  ],
}));

/**
 * Affiche la barre pour une personne.
 *
 * @param droits - Ses droits.
 * @returns Les textes des liens de la barre.
 */
async function liens(...droits: string[]) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours: false,
    compte: { ...COMPTE, droits },
  });
  visiter("/ventes/");
  render(
    <Connecte>
      <BarreDuCompte />
    </Connecte>,
  );
  const barre = within(await screen.findByRole("navigation", { name: "Pages" }));
  return barre.getAllByRole("link").map((lien) => lien.textContent);
}

describe("la barre de menu", () => {
  it("place les modules avant la gestion", async () => {
    expect(await liens("ventes.lire", "achats.lire", "comptes.gerer")).toEqual([
      "Accueil",
      "Achats",
      "Ventes",
      "Utilisateurs",
    ]);
  });

  it("ne montre un module qu'à qui peut le lire", async () => {
    expect(await liens("ventes.lire", "achats.modifier")).toEqual(["Accueil", "Ventes"]);
  });

  it("mène à l'aide, que la recherche rapide propose aussi", async () => {
    await liens("ventes.lire");
    expect(screen.getByRole("link", { name: "Aide" })).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: /^Chercher/ }));
    expect(await screen.findByRole("option", { name: /^Aide/ })).toBeDefined();
  });

  it("cache l'aide tant que la double authentification demandée manque", async () => {
    essai.reponses["GET /api/session"] = json({
      manque: "protection",
      secours: false,
      compte: { ...COMPTE, droits: ["ventes.lire"] },
    });
    visiter("/compte/");
    render(
      <Connecte>
        <BarreDuCompte />
      </Connecte>,
    );
    expect(await screen.findByRole("button", { name: "Se déconnecter" })).toBeDefined();
    expect(screen.queryByRole("link", { name: "Aide" })).toBeNull();
  });
});
