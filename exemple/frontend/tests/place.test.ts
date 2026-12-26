import { describe, expect, it } from "vitest";

import { ecrirePlace, lirePlace } from "@/lib/place";

import { visiter } from "./fausse-api";

describe("lirePlace", () => {
  it.each([
    ["", 1, 50],
    ["?page=40&lignes=100", 40, 100],
    // Une adresse abîmée ou changée à la main n'empêche pas de lire la liste.
    ["?page=0&lignes=37", 1, 50],
    ["?page=-3&lignes=", 1, 50],
    ["?page=1e3&lignes=1000", 1, 50],
    ["?page=2%C2%A0000", 2000, 50],
    ["?page=99999999999999999999", 1_000_000, 50],
  ])("lit « %s »", (recherche, page, nombre) => {
    expect(lirePlace(recherche)).toEqual({ page, nombre });
  });

  it("distingue deux listes sur la même page", () => {
    visiter("/fiche/?page=2");
    ecrirePlace({ page: 3, nombre: 20 }, "relances");
    expect(location.search).toBe("?page=2&relances-page=3&relances-lignes=20");
    expect(lirePlace(location.search)).toEqual({ page: 2, nombre: 50 });
    expect(lirePlace(location.search, "relances")).toEqual({ page: 3, nombre: 20 });
    ecrirePlace({ page: 1, nombre: 50 }, "relances");
    expect(location.search).toBe("?page=2");
  });
});
