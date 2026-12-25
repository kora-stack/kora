import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Champ, Formulaire } from "@/components/ui/formulaire";
import { envoyer, nouvelleCle } from "@/lib/api";

import { cliquer, essai, json, refus, remplir } from "./fausse-api";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/**
 * Simule un réseau qui coupe avant la réponse.
 *
 * @throws Toujours, comme `fetch`.
 */
const coupure = () => {
  throw new TypeError("Failed to fetch");
};

/**
 * Donne les numéros des envois reçus par l'API.
 *
 * @returns Les numéros, dans l'ordre.
 */
const numeros = () =>
  vi
    .mocked(fetch)
    .mock.calls.map(([, options]) => new Headers(options?.headers).get("idempotency-key"));

beforeEach(() => {
  render(
    <Formulaire
      bouton="Enregistrer"
      envoyer={async ({ nom }, _donnees, cle) => {
        await envoyer("POST", "/api/essais", { nom }, cle);
      }}
    >
      <Champ nom="nom" libelle="Nom" />
    </Formulaire>,
  );
});

describe("Le numéro d'un envoi", () => {
  it("reste le même tant que l'envoi n'a pas réussi, puis change", async () => {
    essai.reponses["POST /api/essais"] = [
      coupure,
      refus(422, "Un champ ne convient pas."),
      json({}),
      json({}),
    ];
    await cliquer("Enregistrer");
    expect(await screen.findByText("Le serveur ne répond pas.")).toBeDefined();
    remplir("Nom", "Awa");
    await cliquer("Enregistrer");
    expect(await screen.findByText("Un champ ne convient pas.")).toBeDefined();
    for (const reussis of [3, 4]) {
      await cliquer("Enregistrer");
      await vi.waitFor(() => {
        expect(essai.recues).toHaveLength(reussis);
        expect(screen.getByRole("button").getAttribute("aria-disabled")).toBe("false");
      });
    }
    const [perdu, refuse, reussi, suivant] = numeros();
    expect(perdu).toMatch(UUID);
    expect([refuse, reussi]).toEqual([perdu, perdu]);
    expect(suivant).toMatch(UUID);
    expect(suivant).not.toBe(perdu);
  });

  it("se crée aussi en HTTP, où le navigateur ne donne pas randomUUID", () => {
    vi.stubGlobal("crypto", {
      getRandomValues: (octets: Uint8Array) => octets.fill(255),
    });
    expect(nouvelleCle()).toBe("ffffffff-ffff-4fff-bfff-ffffffffffff");
  });
});
