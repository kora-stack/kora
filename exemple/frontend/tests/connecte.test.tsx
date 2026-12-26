import { render, screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

import { Connecte, usePersonne } from "@/components/connecte";

import { COMPTE, CONNECTEE, essai, json, plusTard } from "./fausse-api";

it("montre le griot si l'API tarde à répondre, puis le contenu", async () => {
  const session = plusTard(json(CONNECTEE));
  essai.reponses = { "GET /api/session": session.reponse };
  const { container } = render(<Connecte>Mes factures</Connecte>);

  expect(screen.getByRole("status").textContent).toBe("Chargement…");
  expect(container.querySelector("svg.kg")).toBeNull();
  await waitFor(
    () => {
      expect(container.querySelector("svg.kg")).not.toBeNull();
    },
    { timeout: 5000 },
  );
  expect(screen.getByRole("status").contains(screen.getByText("Chargement…"))).toBe(true);

  await session.arriver();
  expect(screen.getByText("Mes factures")).toBeTruthy();
  expect(container.querySelector("svg.kg")).toBeNull();
});

it("dit pour quels éléments un droit limité vaut", async () => {
  /**
   * Montre ce que la personne peut faire, élément par élément.
   *
   * @returns Les éléments, puis si elle le peut sans dire lequel.
   */
  function Gestes() {
    const { peut } = usePersonne();
    const permis = (["moi", "equipe", "autre"] as const).filter((a_qui) =>
      peut("factures.modifier", { a_qui }),
    );
    return (
      <p>
        {permis.join()} {String(peut("factures.modifier"))} {String(peut("factures.lire"))}
      </p>
    );
  }
  const compte = {
    ...COMPTE,
    droits: ["factures.modifier"],
    limites: [{ droit: "factures.modifier", portee: "equipe" }],
  };
  essai.reponses = { "GET /api/session": json({ ...CONNECTEE, compte }) };
  render(
    <Connecte>
      <Gestes />
    </Connecte>,
  );
  // Sans élément : ajouter reste permis, puisque l'élément sera à soi.
  expect(await screen.findByText("moi,equipe true false")).toBeDefined();
});
