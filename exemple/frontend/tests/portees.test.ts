import { describe, expect, it } from "vitest";

import {
  choixDePortees,
  comprend,
  nommerLaPortee,
  plusPetite,
  type Portee,
  porteeDe,
} from "@/lib/portees";

describe("portees", () => {
  it("ne propose rien de plus grand que ce que l'on a", () => {
    const valeurs = (permise: Portee) => choixDePortees(permise).map(([valeur]) => valeur);
    expect(valeurs("toutes")).toEqual(["toutes", "equipe", "siennes"]);
    expect(valeurs("equipe")).toEqual(["equipe", "siennes"]);
    expect(valeurs("siennes")).toEqual(["siennes"]);
    expect(nommerLaPortee("equipe")).toBe("Ceux de son équipe");
  });

  it("lit une limite, et garde la plus petite", () => {
    const limites = [{ droit: "factures.lire", portee: "equipe" }] as const;
    expect(porteeDe(limites, "factures.lire")).toBe("equipe");
    expect(porteeDe(limites, "factures.modifier")).toBe("toutes");
    expect(plusPetite("toutes", "siennes")).toBe("siennes");
    expect(plusPetite("equipe", "toutes")).toBe("equipe");
  });

  it.each([
    ["toutes", ["moi", "equipe", "autre"]],
    ["equipe", ["moi", "equipe"]],
    ["siennes", ["moi"]],
  ] as const)("« %s » vaut pour %j", (portee, voulus) => {
    const tous = ["moi", "equipe", "autre"] as const;
    expect(tous.filter((a_qui) => comprend(portee, { a_qui }))).toEqual(voulus);
  });
});
