import { describe, expect, it } from "vitest";

import { adresseDe, contient, lireVoir } from "@/lib/recherche";

const ID = "0198c0de-0000-7000-8000-000000000001";

describe("chercher une page", () => {
  it("ne regarde ni les accents, ni les majuscules, ni l'ordre des mots", () => {
    for (const recherche of ["equi", "ÉQUIPES", "  ", "chœur equipes", "l'equipe"])
      expect(contient("Équipes du Chœur, l’équipe", recherche), recherche).toBe(true);
    expect(contient("Équipes", "equipes ventes")).toBe(false);
  });
});

describe("l'adresse d'un élément", () => {
  it("se relit telle qu'elle a été écrite", () => {
    expect(adresseDe("/clients/", ID)).toBe(`/clients/?voir=${ID}`);
    expect(lireVoir(`?voir=${ID}`)).toBe(ID);
  });

  it("ignore ce qui n'est pas un identifiant", () => {
    for (const adresse of ["", "?voir=", "?voir=../compte", `?voir=${ID}/x`, "?page=2"])
      expect(lireVoir(adresse), adresse).toBeUndefined();
  });
});
