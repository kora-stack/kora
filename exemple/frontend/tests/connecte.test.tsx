import { render, screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

import { Connecte } from "@/components/connecte";

import { CONNECTEE, essai, json, plusTard } from "./fausse-api";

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
