import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { Blocages } from "@/components/validation/blocages";
import type { Blocages as Lus, DemandeEnAttente } from "@/contrats/validation";
import { raconterLeBlocage } from "@/lib/validation";

import { cliquer, CONNECTEE, essai, json, refus } from "./fausse-api";

const { modules } = vi.hoisted(() => ({
  modules: [{ circuit: { regler: "depenses.regler" } }] as object[],
}));
vi.mock("@/modules/registre", () => ({ MODULES: modules }));

const LIRE = "GET /api/validation/blocages";
const ETAPE = { titre: "Dépenses", etape: "Direction", auteurs: [], nombre: 0, partis: [] };
const DEMANDE: DemandeEnAttente = {
  id: "d1",
  titre: "Dépenses",
  adresse: "/depenses/",
  element: "e1",
  nom: "Groupe électrogène",
  champ: "Montant",
  valeur: "800000",
  choix: false,
  somme: null,
  etape: "Direction",
  envoyee_le: "2026-12-26T10:00:00Z",
  envoyee_par: "Koffi",
  remplace: null,
};

/** La même demande, telle que sa fenêtre la lit. */
const COMPLETE = {
  ...DEMANDE,
  etat: "a_valider",
  etape: 1,
  etapes: ["Direction"],
  attend: [],
  nombre: 0,
  decisions: [],
  gestes: ["rouvre"],
  refus: null,
};

/**
 * Prépare ce que l'API donne.
 *
 * @param lus - Ce qui diffère d'une application où tout va bien.
 * @returns De quoi fabriquer la réponse.
 */
const lus = (lus: Partial<Lus> = {}) => json({ etapes: [], demandes: [], nombre: 0, ...lus });

/**
 * Page d'essai, avec un geste qui change qui peut valider.
 *
 * @param props - Propriétés du composant.
 * @param props.demandes - Vrai pour montrer les demandes bloquées.
 * @returns La page.
 */
function Page({ demandes = false }: { demandes?: boolean }) {
  const [gestes, setGestes] = useState(0);
  return (
    <Connecte>
      <Preuve>
        <p>Page prête</p>
        <button
          onClick={() => {
            setGestes(gestes + 1);
          }}
        >
          Désactiver Mariam
        </button>
        <Blocages apres={gestes} demandes={demandes} />
      </Preuve>
    </Connecte>
  );
}

describe("raconterLeBlocage", () => {
  it.each([
    [ETAPE, "Dépenses, étape « Direction » : personne ne peut valider."],
    [
      { ...ETAPE, partis: ["Mariam"] },
      "Dépenses, étape « Direction » : personne ne peut valider. Mariam ne peut pas se connecter.",
    ],
    [
      { ...ETAPE, auteurs: ["Awa"], nombre: 1 },
      "Dépenses, étape « Direction » : ce que saisit Awa resterait bloqué, faute d'une autre personne pour valider.",
    ],
    [
      { ...ETAPE, auteurs: ["Awa", "Koffi"], nombre: 2, partis: ["Mariam", "Yao"] },
      "Dépenses, étape « Direction » : ce que saisissent Awa et Koffi resterait bloqué, faute d'une autre personne pour valider. Mariam et Yao ne peuvent pas se connecter.",
    ],
  ])("dit qui manque : %j", (blocage, phrase) => {
    expect(raconterLeBlocage(blocage)).toBe(phrase);
  });
});

describe("Blocages", () => {
  it("ne montre rien quand tout va bien, puis prévient après un geste", async () => {
    essai.reponses[LIRE] = [lus(), lus({ etapes: [{ ...ETAPE, partis: ["Mariam"] }], nombre: 3 })];
    render(<Page />);
    await screen.findByText("Page prête");
    await waitFor(() => {
      expect(essai.recues.filter(([demande]) => demande === LIRE)).toHaveLength(1);
    });
    expect(screen.queryByRole("note")).toBeNull();
    await cliquer("Désactiver Mariam");
    const alerte = await screen.findByRole("note");
    expect(alerte.textContent).toContain("Mariam ne peut pas se connecter.");
    expect(alerte.textContent).toContain("3 demandes attendent");
    expect(within(alerte).queryByRole("button")).toBeNull();
  });

  it("ouvre une demande bloquée, puis relit la liste", async () => {
    essai.reponses[LIRE] = [lus({ demandes: [DEMANDE], nombre: 2 }), lus()];
    essai.reponses["GET /api/validation/demandes/d1"] = json(COMPLETE);
    essai.reponses["POST /api/validation/demandes/d1/reouverture"] = json({});
    render(<Page demandes />);
    const liste = await screen.findByRole("list", { name: "Demandes bloquées" });
    expect(liste.textContent).toContain("étape « Direction »");
    expect(screen.getByText("Et 1 autre.")).toBeDefined();
    await cliquer("Examiner Groupe électrogène");
    // Elle peut la débloquer : inutile de lui dire de prévenir quelqu'un.
    expect(await screen.findByText(/la demande est bloquée\. Réactivez la personne/)).toBeDefined();
    await cliquer("Rouvrir");
    fireEvent.change(await screen.findByLabelText("Pourquoi la rouvrir ?"), {
      target: { value: "Mariam est partie." },
    });
    await cliquer("Rouvrir");
    const annonce = await screen.findByText("Demande rouverte.");
    await waitFor(() => {
      expect(document.activeElement).toBe(annonce);
    });
    await waitFor(() => {
      expect(screen.queryByRole("list", { name: "Demandes bloquées" })).toBeNull();
    });
  });

  it("ne laisse pas une réponse lente effacer la dernière", async () => {
    const enPanne = { ...ETAPE, partis: ["Mariam"] };
    let repondre: (reponse: Response) => void = () => undefined;
    const lente = new Promise<Response>((finir) => {
      repondre = finir;
    });
    const adresses: string[] = [];
    const fausse = globalThis.fetch;
    vi.stubGlobal("fetch", (...recu: Parameters<typeof fetch>) => {
      if (recu[0] !== "/api/validation/blocages") return fausse(...recu);
      adresses.push(recu[0]);
      // À l'ouverture tout va bien. Mariam est désactivée, puis réactivée aussitôt.
      if (adresses.length === 2) return lente;
      return Promise.resolve(Response.json({ etapes: [], demandes: [], nombre: 0 }));
    });
    render(<Page />);
    await waitFor(() => {
      expect(adresses).toHaveLength(1);
    });
    await cliquer("Désactiver Mariam");
    await cliquer("Désactiver Mariam");
    await waitFor(() => {
      expect(adresses).toHaveLength(3);
    });
    await act(async () => {
      repondre(Response.json({ etapes: [enPanne], demandes: [], nombre: 0 }));
      await new Promise((suite) => setTimeout(suite, 20));
    });
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("garde l'annonce du geste, même si la relecture échoue", async () => {
    essai.reponses[LIRE] = [
      lus({ demandes: [DEMANDE], nombre: 1 }),
      refus(500, "Une erreur est survenue."),
    ];
    essai.reponses["GET /api/validation/demandes/d1"] = json({ ...COMPLETE, gestes: ["reprend"] });
    essai.reponses["POST /api/validation/demandes/d1/reprise"] = json({});
    render(<Page demandes />);
    await cliquer("Examiner Groupe électrogène");
    await cliquer("Reprendre ma demande");
    expect(await screen.findByText(/Impossible de dire si une validation/)).toBeDefined();
    expect(screen.getByText("Demande reprise.")).toBeDefined();
  });

  it("fermer une demande bloquée n'annonce rien", async () => {
    essai.reponses[LIRE] = lus({ demandes: [DEMANDE], nombre: 1 });
    essai.reponses["GET /api/validation/demandes/d1"] = refus(404, "Cette demande n'existe pas.");
    render(<Page demandes />);
    await cliquer("Examiner Groupe électrogène");
    await screen.findByText("Cette demande n'existe pas.");
    await cliquer("Fermer");
    expect(screen.queryByText(/n'attend plus votre décision/)).toBeNull();
  });

  it("dit que l'on ne sait pas, au lieu de se taire", async () => {
    essai.reponses[LIRE] = refus(500, "Une erreur est survenue.");
    render(<Page />);
    expect(await screen.findByText(/Impossible de dire si une validation/)).toBeDefined();
  });

  it("ne demande rien sans circuit, ni pendant une panne de la base", async () => {
    essai.reponses["GET /api/session"] = json({ ...CONNECTEE, secours: true });
    const { unmount } = render(<Page />);
    await screen.findByText("Page prête");
    unmount();
    essai.reponses["GET /api/session"] = json(CONNECTEE);
    const [avec] = modules.splice(0);
    render(<Page />);
    await screen.findByText("Page prête");
    if (avec) modules.push(avec);
    expect(essai.recues.some(([demande]) => demande === LIRE)).toBe(false);
  });
});
