import { describe, expect, it } from "vitest";

import { ErreurApi } from "@/lib/api";
import { deLaForme, lignes, lireSaisie } from "@/lib/champs";
import { direLaForme, exempleDeForme, lireUneForme } from "@/lib/formes";

const PLAQUE = "AA-000-AA";

// Les mêmes cas que backend/tests/test_formes.py : une différence laisserait passer dans la page ce
// que l'API refuse.
describe("la règle, la même que celle de l'API", () => {
  it.each([
    ["AB-123-CD", PLAQUE, "AB-123-CD"],
    ["ab123cd", PLAQUE, "AB-123-CD"],
    ["  ab 123 cd ", PLAQUE, "AB-123-CD"],
    ["AB.123/CD", PLAQUE, "AB-123-CD"],
    ["AB\u2013123\u00a0CD", PLAQUE, "AB-123-CD"],
    ["\u202dAB-123-CD\u202c", PLAQUE, "AB-123-CD"],
    ["ci0042", "CI-0000", "CI-0042"],
    ["225 12", "225/00", "225/12"],
    ["a1", "A 0", "A 1"],
    ["12", "#00", "#12"],
  ])("garde « %s » selon « %s »", (saisi, forme, garde) => {
    expect(lireUneForme(saisi, forme)).toBe(garde);
  });

  it.each([
    ["AB-12-CD", PLAQUE],
    ["AB-1234-CD", PLAQUE],
    ["12-ABC-34", PLAQUE],
    ["AB-123-C0", PLAQUE],
    ["AB-12O-CD", PLAQUE],
    ["0042", "CI-0000"],
    ["SN-0042", "CI-0000"],
    ["ÉB-123-CD", PLAQUE],
    ["\u0131B-123-CD", PLAQUE],
    ["ß-123-CD", PLAQUE],
    ["AB-\u0661\u0662\u0663-CD", PLAQUE],
    ["AB-123-CD?", PLAQUE],
    ["AB\n123CD", PLAQUE],
    ["---", PLAQUE],
    ["", PLAQUE],
  ])("refuse « %s » selon « %s »", (faux, forme) => {
    expect(lireUneForme(faux, forme)).toBeNull();
  });

  it.each([
    [PLAQUE, "AB-123-CD", "2 lettres, 3 chiffres, 2 lettres"],
    ["CI-0000", "CI-1234", "« CI », 4 chiffres"],
    ["A0", "A1", "1 lettre, 1 chiffre"],
    ["00/00", "12/34", "2 chiffres, 2 chiffres"],
    ["CI225.0", "CI225.1", "« CI225 », 1 chiffre"],
    ["000000000000", "123456789012", "12 chiffres"],
  ])("montre et décrit « %s »", (forme, exemple, decrite) => {
    expect(exempleDeForme(forme)).toBe(exemple);
    expect(lireUneForme(exemple, forme)).toBe(exemple);
    expect(direLaForme(forme)).toBe(`Écrivez-le comme ${exemple} : ${decrite}.`);
  });

  it("montre aussi une forme de trente lettres", () => {
    const forme = "A".repeat(30);
    expect(lireUneForme(exempleDeForme(forme), forme)).toBe(exempleDeForme(forme));
  });
});

describe("deLaForme", () => {
  const forme = {
    plaque: deLaForme("texte", PLAQUE),
    ancienne: deLaForme("texte?", PLAQUE),
    badges: lignes({ code: deLaForme("texte", "CI-0000") }),
  };

  it("rend une seule écriture, dans un champ comme dans une ligne", () => {
    const valeurs = {
      plaque: "ab 123 cd",
      ancienne: " \u200b ",
      badges: '[""]',
      "badges.0.code": "ci0042",
    };
    expect(lireSaisie(valeurs, forme)).toEqual({
      plaque: "AB-123-CD",
      ancienne: null,
      badges: [{ id: null, code: "CI-0042" }],
    });
    expect(lireSaisie({ plaque: "Effacé" }, { plaque: forme.plaque })).toEqual({
      plaque: "Effacé",
    });
  });

  it("dit sous le champ quoi écrire", () => {
    let refus: unknown;
    try {
      lireSaisie({ plaque: "AB-12-CD", ancienne: "12", badges: '[""]' }, forme);
    } catch (erreur) {
      refus = erreur;
    }
    expect((refus as ErreurApi).probleme?.erreurs).toEqual([
      { champ: "body.plaque", message: direLaForme(PLAQUE) },
      { champ: "body.ancienne", message: direLaForme(PLAQUE) },
      { champ: "body.badges.0.code", message: "Ce champ est obligatoire." },
    ]);
  });
});
