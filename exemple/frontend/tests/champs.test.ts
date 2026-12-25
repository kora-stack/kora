import { describe, expect, it } from "vitest";

import { ErreurApi } from "@/lib/api";
import { lireSaisie, montrerArgent, montrerDate, montrerEntier } from "@/lib/champs";

/**
 * Lit une saisie qui doit être refusée.
 *
 * @param lecture - La lecture.
 * @returns Les champs refusés, avec la raison de chacun.
 */
function refuses(lecture: () => unknown): Record<string, string> {
  try {
    lecture();
  } catch (erreur) {
    if (!(erreur instanceof ErreurApi)) throw erreur;
    return Object.fromEntries(
      (erreur.probleme?.erreurs ?? []).map(({ champ, message }) => [champ, message]),
    );
  }
  throw new Error("la saisie est acceptée");
}

describe("lireSaisie", () => {
  it("met chaque champ dans la forme du contrat", () => {
    const valeurs = {
      numero: "F-1",
      quantite: "1 250",
      montant: "1 250,5",
      echeance: "2026-12-31",
      payee: "on",
    };
    expect(
      lireSaisie(valeurs, {
        numero: "texte",
        quantite: "entier",
        montant: "argent",
        echeance: "date",
        payee: "oui-non",
      }),
    ).toEqual({
      numero: "F-1",
      quantite: 1250,
      montant: "1250.5",
      echeance: "2026-12-31",
      payee: true,
    });
  });

  it("lit une case vide comme « non », et un champ facultatif vide comme null", () => {
    expect(
      lireSaisie(
        { client: " ", quantite: "", montant: "", echeance: "" },
        {
          client: "texte?",
          quantite: "entier?",
          montant: "argent?",
          echeance: "date?",
          payee: "oui-non",
        },
      ),
    ).toEqual({ client: null, quantite: null, montant: null, echeance: null, payee: false });
  });

  it.each([
    ["0", "0"],
    ["-12,50", "-12.50"],
    ["1250.75", "1250.75"],
    ["1\u202f250,50", "1250.50"],
    ["1\u00a0250", "1250"],
    ["999 999 999 999,99", "999999999999.99"],
  ])("lit la somme « %s »", (texte, somme) => {
    expect(lireSaisie({ montant: texte }, { montant: "argent" })).toEqual({ montant: somme });
  });

  it.each(["", "douze", "1.250", "1,250.50", "1.250,50", "1e3", "12,", ",5", "--1", "0x10"])(
    "refuse la somme « %s »",
    (texte) => {
      // « 1.250 » vaut mille deux cent cinquante pour l'un, un et quart pour l'autre.
      expect(
        Object.keys(refuses(() => lireSaisie({ montant: texte }, { montant: "argent" }))),
      ).toEqual(["body.montant"]);
    },
  );

  it.each(["", "1,5", "1.5", "douze", "1e3", "9007199254740993"])(
    "refuse le nombre « %s »",
    (texte) => {
      expect(
        Object.keys(refuses(() => lireSaisie({ quantite: texte }, { quantite: "entier" }))),
      ).toEqual(["body.quantite"]);
    },
  );

  it("refuse tous les mauvais champs à la fois, facultatifs compris", () => {
    expect(
      refuses(() =>
        lireSaisie(
          { quantite: "x", montant: "1,234", numero: "" },
          { quantite: "entier", montant: "argent?", numero: "texte" },
        ),
      ),
    ).toEqual({
      "body.quantite": "Écrivez un nombre entier, comme 1250.",
      "body.montant": "Écrivez une somme comme 1250,50 : 2 chiffres au plus après la virgule.",
      "body.numero": "Ce champ est obligatoire.",
    });
  });
});

describe("montrer", () => {
  it.each([
    ["0.00", "0"],
    ["999.00", "999"],
    ["1250.50", "1\u202f250,50"],
    ["-1250.05", "-1\u202f250,05"],
    ["999999999999.99", "999\u202f999\u202f999\u202f999,99"],
    // PostgreSQL rend toujours deux décimales, mais une règle du module peut calculer.
    ["12.5", "12,50"],
    ["12", "12"],
  ])("la somme %s", (somme, texte) => {
    expect(montrerArgent(somme)).toBe(texte);
  });

  it("un nombre entier et une date", () => {
    expect(montrerEntier(-1234567)).toBe("-1\u202f234\u202f567");
    expect(montrerEntier(12)).toBe("12");
    expect(montrerDate("2026-01-31")).toBe("31/01/2026");
  });

  it("ce qui se relit sans changer", () => {
    for (const somme of ["1250.50", "-999999999999.99"]) {
      expect(lireSaisie({ montant: montrerArgent(somme) }, { montant: "argent" }).montant).toBe(
        somme,
      );
    }
  });
});
