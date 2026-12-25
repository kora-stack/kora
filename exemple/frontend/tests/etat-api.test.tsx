import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EtatApi } from "@/components/etat-api";
import type { LireEtatResponse } from "@/contrats/systeme";

/**
 * Réseau où l'API répond.
 *
 * @param base - Ce que l'API dit de sa base de données.
 * @returns La réponse de « /api/etat ».
 */
const repondre = (base: LireEtatResponse["base"]) =>
  Promise.resolve(
    Response.json({ etat: "pret", base, heure: "2026-12-22T14:36:07Z" } satisfies LireEtatResponse),
  );
/**
 * Réseau où l'API et sa base répondent.
 *
 * @returns La réponse de « /api/etat ».
 */
const pret = () => repondre("prete");
/**
 * Réseau où l'API est injoignable.
 *
 * @returns Une promesse qui échoue, comme celle de `fetch`.
 */
const panne = () => Promise.reject(new TypeError("fetch failed"));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("EtatApi", () => {
  it("montre le chargement, puis l'heure du serveur", async () => {
    vi.stubGlobal("fetch", vi.fn(pret));

    render(<EtatApi />);

    expect(screen.getByRole("status").textContent).toContain("Chargement");
    expect(await screen.findByText("En marche")).toBeDefined();
    expect(screen.getByText(/22\/12\/2026/).getAttribute("datetime")).toBe("2026-12-22T14:36:07Z");
  });

  it.each([
    ["prete", /^Base de données : prête$/],
    ["indisponible", /^Base de données : indisponible/],
  ] as const)("dit que la base est « %s », l'API étant en marche", async (base, texte) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => repondre(base)),
    );

    render(<EtatApi />);

    expect(await screen.findByText(texte)).toBeDefined();
    expect(screen.getByRole("status").textContent).toBe("En marche");
  });

  it("dit que l'API ne répond pas, puis réessaie à la demande", async () => {
    const appel = vi.fn(panne as () => Promise<Response>);
    vi.stubGlobal("fetch", appel);
    render(<EtatApi />);
    expect(await screen.findByText("Ne répond pas")).toBeDefined();
    expect(screen.getByText("Le serveur ne répond pas.")).toBeDefined();

    appel.mockImplementation(pret);
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));

    expect(await screen.findByText("En marche")).toBeDefined();
    expect(screen.queryByText("Le serveur ne répond pas.")).toBeNull();
    expect(screen.getByRole("button", { name: "Actualiser" })).toBeDefined();
  });

  it("ne garde que la dernière demande", async () => {
    // Une réponse retenue, qu'on laisse partir après la disparition du composant.
    const reponses: ((r: Response) => void)[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise<Response>((resoudre) => reponses.push(resoudre))),
    );
    const { unmount } = render(<EtatApi />);

    unmount();
    await act(() => {
      reponses[0]?.(Response.json({ etat: "pret", base: "prete", heure: "2026-12-22T14:36:07Z" }));
      return Promise.resolve();
    });

    expect(screen.queryByText("En marche")).toBeNull();
  });
});
