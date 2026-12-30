import { describe, expect, it } from "vitest";

import { nomDe, sousLeNom } from "@/lib/personnes";

describe("nommer une personne", () => {
  it("montre son nom, et son adresse dessous", () => {
    const mariam = { nom: "Mariam", email: "mariam@exemple.ci" };
    expect([nomDe(mariam), sousLeNom(mariam)]).toEqual(["Mariam", "mariam@exemple.ci"]);
  });

  it("montre son adresse si elle n'a pas de nom, une seule fois", () => {
    const invitee = { nom: "", email: "mariam@exemple.ci" };
    expect([nomDe(invitee), sousLeNom(invitee)]).toEqual(["mariam@exemple.ci", ""]);
  });
});
