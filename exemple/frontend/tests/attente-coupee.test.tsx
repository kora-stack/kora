// À part de attente.test.tsx : le griot n'est demandé qu'une fois par fichier de test.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { Attente } from "@/components/attente";

const essai = vi.hoisted(() => ({ demandes: 0 }));
vi.mock("@/components/kora/GriotChargeur", () => {
  essai.demandes++;
  throw new Error("Réseau coupé.");
});
afterEach(cleanup);

it("garde le texte si le griot ne peut pas être téléchargé", async () => {
  render(<Attente />);
  await vi.waitFor(() => {
    expect(essai.demandes).toBe(1);
  });
  // Le refus arrive au tour suivant : sans secours, la page entière tomberait en erreur.
  await new Promise((suite) => setTimeout(suite, 50));
  expect(screen.getByRole("status").textContent).toBe("Chargement…");
});
