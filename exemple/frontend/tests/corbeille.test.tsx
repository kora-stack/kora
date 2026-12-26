import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Connecte } from "@/components/connecte";
import { Corbeille } from "@/components/corbeille";

import { cliquer, essai, json, refus } from "./fausse-api";

const CONTENU = "GET /api/essais/corbeille?page=1";
const GESTE = "POST /api/essais/corbeille/un";

/** Élément d'essai. */
interface Essai {
  id: string;
  nom: string;
}

beforeEach(async () => {
  essai.reponses[CONTENU] = json({ total: 1, pages: 1, elements: [{ id: "un", nom: "F-1" }] });
  render(
    <Connecte>
      <Corbeille<Essai>
        api="/api/essais"
        titre="Essais"
        retour="/essais/"
        decrire={({ nom }) => ({ nom, details: [] })}
      />
    </Connecte>,
  );
  await screen.findByText("F-1");
});

describe("Corbeille", () => {
  it("remet un élément, le dit, et y place le curseur", async () => {
    essai.reponses[GESTE] = json({ id: "un", nom: "F-1" });
    essai.reponses[CONTENU] = json({ total: 0, pages: 0, elements: [] });
    await cliquer("Remettre F-1");
    const etat = screen.getByRole("status");
    await waitFor(() => {
      expect(etat.textContent).toBe("C'est remis dans la liste. La corbeille est vide.");
    });
    // Le bouton est parti avec sa ligne.
    expect(document.activeElement).toBe(etat);
    expect(screen.queryByText("F-1")).toBeNull();
  });

  it("dit sur la ligne pourquoi un élément ne revient pas", async () => {
    essai.reponses[GESTE] = refus(404, "Cet élément n'est plus dans la corbeille.");
    await cliquer("Remettre F-1");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Cet élément n'est plus dans la corbeille.",
    );
    expect(screen.getByText("F-1")).toBeDefined();
  });

  it("mène à la liste, sans autre bouton que « Remettre »", () => {
    const lien = screen.getByRole("link", { name: "Retour à la liste" });
    expect(lien.getAttribute("href")).toMatch(/^\/essais\/?$/);
    expect(screen.getAllByRole("button").map((bouton) => bouton.textContent)).toEqual(["Remettre"]);
  });
});
