import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";
import { choisirLesMenus, ranger } from "@/lib/menu";

import { COMPTE, essai, json, visiter } from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [
    { adresse: "/achats/", titre: "Achats", droit: "achats.lire" },
    { adresse: "/films/", titre: "Films", droit: "films.lire", rubrique: "Programme" },
    { adresse: "/roles/", titre: "Rôles des acteurs", droit: "roles.lire" },
    { adresse: "/salles/", titre: "Salles", droit: "salles.lire", rubrique: "Écrans" },
    { adresse: "/seances/", titre: "Séances", droit: "seances.lire", rubrique: "Programme" },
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

  it("laisse la place au module du projet qui a l'adresse d'une page de Kora", async () => {
    expect(await liens("roles.lire", "roles.gerer")).toEqual(["Accueil", "Rôles des acteurs"]);
  });

  it("réunit les modules d'une rubrique, après ceux qui n'en ont pas", async () => {
    const tous = ["films.lire", "salles.lire", "seances.lire", "ventes.lire", "comptes.gerer"];
    expect(await liens(...tous)).toEqual([
      "Accueil",
      "Ventes",
      "Salles",
      "Films",
      "Séances",
      "Utilisateurs",
    ]);
    const programme = within(screen.getByRole("group", { name: "Programme" }));
    expect(programme.getAllByRole("link").map((lien) => lien.textContent)).toEqual([
      "Films",
      "Séances",
    ]);
  });

  it("ne montre pas une rubrique dont la personne n'ouvre rien", async () => {
    await liens("ventes.lire", "salles.lire");
    expect(screen.getAllByRole("group")).toHaveLength(1);
    expect(screen.queryByText("Programme")).toBeNull();
  });

  it("range sans perdre une page, quel que soit l'ordre", () => {
    const page = (titre: string, rubrique?: string) => ({
      adresse: `/${titre}/`,
      titre,
      droit: "a.lire",
      ...(rubrique && { rubrique }),
    });
    const rangees = ranger([page("c", "Zone"), page("b"), page("a", "Zone"), page("d", "Aire")]);
    expect(rangees.map(({ titre, pages }) => [titre, pages.map((une) => une.titre)])).toEqual([
      ["", ["b"]],
      ["Aire", ["d"]],
      ["Zone", ["c", "a"]],
    ]);
    expect(ranger([])).toEqual([]);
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

describe("les menus en bas d'un téléphone", () => {
  it("ne perd aucune page", () => {
    const pages = ["/a/", "/b/", "/c/", "/d/", "/e/", "/f/"].map((adresse) => ({ adresse }));
    const { bas, plus } = choisirLesMenus(pages, ["/f/", "/inconnue/", "/f/"]);
    expect(bas.map(({ adresse }) => adresse)).toEqual(["/f/", "/a/", "/b/", "/c/"]);
    expect(plus.map(({ adresse }) => adresse)).toEqual(["/d/", "/e/"]);
  });
});
