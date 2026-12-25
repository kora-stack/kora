import { act, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Bienvenue } from "@/components/kora/bienvenue";
import { RELEVE } from "@/components/kora/rack";
import { NOM_PROJET } from "@/projet";

import { CONNECTEE, essai, json, PERSONNE, vide } from "./fausse-api";

const etat = (base: string) => json({ etat: "pret", base, heure: "2026-12-24T10:00:00Z" });
/**
 * Réseau où l'API est injoignable.
 *
 * @returns Une promesse qui échoue, comme celle de `fetch`.
 */
const injoignable = () => Promise.reject(new TypeError("fetch failed"));

/**
 * Lit ce qu'un serveur du rack montre.
 *
 * @param nom - Son nom.
 * @returns Son texte et la couleur de son voyant.
 */
function serveur(nom: string) {
  const rack = screen.getByRole("region", { name: "État de l'application" });
  const ligne = within(rack).getByText(nom).closest("li");
  return [ligne?.textContent.replace(nom, ""), ligne?.dataset["voyant"]];
}

/** Affiche la page, et attend le rack et sa première lecture. */
async function ouvrir() {
  render(<Bienvenue version="1.4.0-canary">Mon accueil</Bienvenue>);
  await screen.findByRole("region");
  await act(() => vi.advanceTimersByTimeAsync(0));
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["setInterval", "clearInterval"] });
  essai.reponses = {
    "GET /api/session": json(PERSONNE),
    "GET /api/etat": etat("prete"),
    "HEAD /apple-icon.png": vide,
  };
  return () => {
    vi.useRealTimers();
  };
});

describe("Bienvenue", () => {
  it("montre la marque, la version, le projet et l'état réel", async () => {
    await ouvrir();

    expect(screen.getByRole("heading", { level: 1, name: "Kora Stack" })).toBeDefined();
    expect(screen.getByText("1.4.0-canary")).toBeDefined();
    expect(screen.getByText(NOM_PROJET)).toBeDefined();
    expect(screen.getByRole("link", { name: "Se connecter" }).getAttribute("href")).toMatch(
      /^\/connexion/,
    );
    for (const nom of ["Front-end", "API"]) {
      expect(serveur(nom)).toEqual([expect.stringMatching(/^répond en \d+ ms$/), "marche"]);
    }
    expect(serveur("Base de données")).toEqual(["prête", "marche"]);
    expect(screen.queryByText("Mon accueil")).toBeNull();
  });

  it("laisse la place à l'accueil pour une personne connectée", async () => {
    essai.reponses["GET /api/session"] = json(CONNECTEE);

    render(<Bienvenue version="dev">Mon accueil</Bienvenue>);

    expect(await screen.findByText("Mon accueil")).toBeDefined();
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("suit une panne de la base, puis de l'API, sans recharger", async () => {
    await ouvrir();

    essai.reponses["GET /api/etat"] = etat("indisponible");
    await act(() => vi.advanceTimersByTimeAsync(RELEVE));
    expect(serveur("API")[1]).toBe("marche");
    expect(serveur("Base de données")).toEqual(["ne répond pas", "panne"]);

    essai.reponses["GET /api/etat"] = injoignable;
    await act(() => vi.advanceTimersByTimeAsync(RELEVE));
    expect(serveur("API")).toEqual(["ne répond pas", "panne"]);
    expect(serveur("Base de données")).toEqual(["…", "inconnu"]);
    expect(serveur("Front-end")[1]).toBe("marche");
  });

  it("se montre aussi quand rien ne répond, « kora dev » étant arrêté", async () => {
    essai.reponses = {
      "GET /api/session": injoignable,
      "GET /api/etat": injoignable,
      "HEAD /apple-icon.png": injoignable,
    };

    await ouvrir();

    expect(serveur("Front-end")).toEqual(["ne répond pas", "panne"]);
    expect(serveur("API")).toEqual(["ne répond pas", "panne"]);
  });
});
