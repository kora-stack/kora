import { act, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Connecte } from "@/components/connecte";
import { Tuiles } from "@/components/tuiles";

import { cliquer, COMPTE, essai, json, plusTard, refus, visiter } from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [
    { adresse: "/achats/", titre: "Achats", droit: "achats.lire" },
    { adresse: "/ventes/", titre: "Ventes", droit: "ventes.lire" },
    { adresse: "/anciens/", titre: "Anciens", droit: "anciens.lire" },
  ],
  TUILES: [
    {
      adresse: "/achats/",
      api: "/api/achats",
      nommer: ({ numero }: { numero: string }) => `Achat ${numero}`,
      vide: "Aucun achat.",
      ajouter: { texte: "Ajouter un achat", droit: "achats.ajouter" },
    },
    {
      adresse: "/ventes/",
      api: "/api/ventes",
      nommer: ({ numero }: { numero: string }) => `Vente ${numero}`,
      vide: "Aucune vente.",
      ajouter: { texte: "Ajouter une vente", droit: "ventes.ajouter" },
    },
  ],
}));

const ACHATS = "GET /api/achats?nombre=3";
const VENTES = "GET /api/ventes?nombre=3";

/**
 * Prépare le début d'une liste.
 *
 * @param total - Nombre d'éléments de la liste entière.
 * @param numeros - Numéros des derniers.
 * @returns De quoi fabriquer la réponse.
 */
const debut = (total: number, ...numeros: string[]) =>
  json({ total, pages: 1, elements: numeros.map((numero) => ({ numero })) });

/**
 * Affiche les tuiles à une personne.
 *
 * @param droits - Ses droits.
 * @param seulement - Les modules choisis par la page. Absent : tous.
 */
async function afficher(droits: string[], seulement?: string[]) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours: false,
    compte: { ...COMPTE, droits },
  });
  visiter("/");
  render(
    <Connecte>
      <p>Accueil</p>
      <Tuiles {...(seulement && { seulement })} />
    </Connecte>,
  );
  await screen.findByText("Accueil");
}

/**
 * Trouve une tuile.
 *
 * @param titre - Son titre.
 * @returns De quoi chercher dedans.
 */
const tuile = (titre: string) => within(screen.getByRole("region", { name: titre }));

/**
 * Donne les titres des tuiles, dans l'ordre.
 *
 * @returns Les titres.
 */
const titres = () => screen.queryAllByRole("heading").map((titre) => titre.textContent);

/**
 * Donne ce que la page a demandé à l'API, en dehors de la session.
 *
 * @returns Les demandes.
 */
const demandes = () =>
  essai.recues.map(([demande]) => demande).filter((demande) => !demande.endsWith("/session"));

describe("Tuiles", () => {
  it("dit combien d'éléments, les derniers, et où les voir", async () => {
    essai.reponses[ACHATS] = debut(1204, "A-3", "A-2", "A-1");
    await afficher(["achats.lire"]);
    expect(await tuile("Achats").findByText(/^1\s204 éléments$/)).toBeDefined();
    const lignes = within(tuile("Achats").getByRole("list", { name: "Derniers ajouts : Achats" }));
    expect(lignes.getAllByRole("listitem").map((ligne) => ligne.textContent)).toEqual([
      "Achat A-3",
      "Achat A-2",
      "Achat A-1",
    ]);
    const lien = tuile("Achats").getByRole("link", { name: "Tout voir" });
    // La barre finale vient des réglages de Next, absents ici.
    expect(lien.getAttribute("href")).toBe("/achats");
    // Un lecteur d'écran dit de quel module il s'agit.
    const titre = document.getElementById(lien.getAttribute("aria-describedby") ?? "");
    expect(titre?.textContent).toBe("Achats");
  });

  it("n'en montre que trois, même si une ancienne route en rend cinquante", async () => {
    essai.reponses[ACHATS] = debut(
      50,
      ...Array.from({ length: 50 }, (_, rang) => `A-${String(rang)}`),
    );
    await afficher(["achats.lire"]);
    expect(await tuile("Achats").findAllByRole("listitem")).toHaveLength(3);
  });

  it("ne montre un module, et « Ajouter », qu'à qui en a le droit", async () => {
    essai.reponses[ACHATS] = debut(1, "A-1");
    essai.reponses[VENTES] = debut(1, "V-1");
    await afficher(["achats.lire", "ventes.lire", "ventes.ajouter"]);
    expect(titres()).toEqual(["Achats", "Ventes"]);
    expect(await tuile("Achats").findByText("1 élément")).toBeDefined();
    expect(tuile("Achats").queryByRole("link", { name: /Ajouter/ })).toBeNull();
    const ajouter = tuile("Ventes").getByRole("link", { name: "Ajouter une vente" });
    expect(ajouter.getAttribute("href")).toBe("/ventes?ajouter");
  });

  it("invite à commencer, quand le module est vide", async () => {
    essai.reponses[ACHATS] = debut(0);
    await afficher(["achats.lire", "achats.ajouter"]);
    expect(await tuile("Achats").findByText("Aucun achat.")).toBeDefined();
    expect(tuile("Achats").queryByText(/élément/)).toBeNull();
    expect(tuile("Achats").getByRole("link", { name: "Ajouter un achat" })).toBeDefined();
  });

  it("garde une panne dans sa tuile, et repart avec « Réessayer »", async () => {
    essai.reponses[ACHATS] = [refus(500, "Une erreur est survenue."), debut(1, "A-1")];
    essai.reponses[VENTES] = debut(1, "V-1");
    await afficher(["achats.lire", "ventes.lire"]);
    expect((await tuile("Achats").findByRole("alert")).textContent).toBe(
      "Une erreur est survenue.",
    );
    expect(await tuile("Ventes").findByText("Vente V-1")).toBeDefined();
    await cliquer("Réessayer");
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "Achats" }));
    expect(await tuile("Achats").findByText("Achat A-1")).toBeDefined();
    expect(tuile("Achats").queryByRole("alert")).toBeNull();
  });

  it("donne au moins son lien à un module créé avant les tuiles", async () => {
    await afficher(["anciens.lire"]);
    expect(tuile("Anciens").getByRole("link").getAttribute("href")).toBe("/anciens");
    expect(tuile("Anciens").queryByText("Chargement…")).toBeNull();
    expect(demandes()).toEqual([]);
  });

  it("montre les modules choisis par la page, dans son ordre", async () => {
    essai.reponses[ACHATS] = debut(0);
    essai.reponses[VENTES] = debut(0);
    await afficher(["achats.lire", "ventes.lire", "anciens.lire"], ["ventes", "achats"]);
    expect(titres()).toEqual(["Ventes", "Achats"]);
  });

  it("ne montre rien à qui n'ouvre aucun module", async () => {
    await afficher(["comptes.gerer"]);
    expect(titres()).toEqual([]);
  });

  it("ne demande rien pour une tuile loin de l'écran", async () => {
    const vues: (() => void)[] = [];
    vi.stubGlobal(
      "IntersectionObserver",
      /** Remplace la surveillance du navigateur : le test dit quand une tuile approche. */
      class {
        /**
         * Retient qui prévenir.
         *
         * @param prevenir - Appelé quand une tuile approche.
         */
        constructor(prevenir: (vus: { isIntersecting: boolean }[]) => void) {
          vues.push(() => {
            prevenir([{ isIntersecting: true }]);
          });
        }
        observe = vi.fn();
        disconnect = vi.fn();
      },
    );
    essai.reponses[ACHATS] = debut(1, "A-1");
    await afficher(["achats.lire", "ventes.lire"]);
    // Une tuile affichée n'est surveillée qu'un instant après.
    await waitFor(() => {
      expect(vues).toHaveLength(2);
    });
    expect(demandes()).toEqual([]);
    act(() => {
      vues[0]?.();
    });
    expect(await tuile("Achats").findByText("Achat A-1")).toBeDefined();
    expect(demandes()).toEqual([ACHATS]);
  });

  it("le dit sans alarme pendant l'arrêt de la base, et revient seule", async () => {
    essai.reponses[ACHATS] = refus(503, "La base ne répond pas.");
    essai.reponses["GET /api/session"] = json({
      manque: "rien",
      secours: true,
      compte: { ...COMPTE, droits: ["achats.lire"] },
    });
    visiter("/");
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(
        <Connecte>
          <Tuiles />
        </Connecte>,
      );
      expect(await screen.findByText("Indisponible tant que la base est arrêtée.")).toBeDefined();
      expect(tuile("Achats").queryByRole("alert")).toBeNull();
      const lente = plusTard(debut(1, "A-1"));
      essai.reponses[ACHATS] = lente.reponse;
      essai.reponses["GET /api/session"] = json({
        manque: "rien",
        secours: false,
        compte: { ...COMPTE, droits: ["achats.lire"] },
      });
      await act(() => vi.advanceTimersByTimeAsync(60_000));
      // La base est revenue, la réponse pas encore : ce n'est plus une panne.
      expect(await tuile("Achats").findByText("Chargement…")).toBeDefined();
      expect(tuile("Achats").queryByRole("alert")).toBeNull();
      await lente.arriver();
      expect(await tuile("Achats").findByText("Achat A-1")).toBeDefined();
    } finally {
      vi.useRealTimers();
    }
  });
});
