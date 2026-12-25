import { afterEach, describe, expect, it, vi } from "vitest";

import { ErreurApi, lire } from "@/lib/api";

/**
 * Remplace le réseau par une réponse choisie, jusqu'à la fin du test.
 *
 * @param corps - Contenu de la réponse.
 * @param options - Code et en-têtes ; 200 par défaut.
 */
function repondre(corps: string, options: ResponseInit = {}) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(corps, options))),
  );
}

/**
 * Attend l'échec d'une demande.
 *
 * @param promesse - La demande, qui doit échouer avec une ErreurApi.
 * @returns L'erreur. Le test échoue si la demande aboutit.
 */
async function erreurDe(promesse: Promise<unknown>): Promise<ErreurApi> {
  const erreur: unknown = await promesse.catch((e: unknown) => e);
  expect(erreur).toBeInstanceOf(ErreurApi);
  return erreur as ErreurApi;
}

afterEach(() => vi.unstubAllGlobals());

describe("lire", () => {
  it("rend le contenu de la réponse", async () => {
    repondre('{"etat":"pret"}');

    await expect(lire("/api/etat")).resolves.toEqual({ etat: "pret" });
  });

  it("porte le problème décrit par l'API", async () => {
    const probleme = {
      type: "about:blank",
      title: "Erreur interne",
      status: 500,
      detail: "Une erreur est survenue. Référence à donner au support : 7F3K9Q2M.",
      reference: "7F3K9Q2M",
    };
    repondre(JSON.stringify(probleme), {
      status: 500,
      headers: { "content-type": "application/problem+json" },
    });

    const erreur = await erreurDe(lire("/api/etat"));

    expect(erreur.message).toBe(probleme.detail);
    expect(erreur.probleme).toEqual(probleme);
  });

  it("explique une erreur venue d'ailleurs que de l'API", async () => {
    repondre("Application en cours de démarrage.", { status: 503 });

    const erreur = await erreurDe(lire("/api/etat"));

    expect(erreur.message).toBe("Le serveur a répondu avec le code 503.");
    expect(erreur.probleme).toBeUndefined();
  });

  it("explique une réponse illisible", async () => {
    repondre("<html>");

    const erreur = await erreurDe(lire("/api/etat"));

    expect(erreur.message).toBe("La réponse du serveur est illisible.");
  });

  it("explique un serveur injoignable", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new TypeError("fetch failed"))),
    );

    const erreur = await erreurDe(lire("/api/etat"));

    expect(erreur.message).toBe("Le serveur ne répond pas.");
  });
});
