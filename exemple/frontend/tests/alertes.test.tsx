import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { cliquer, COMPTE, CONNECTEE, essai, json, refus } from "./fausse-api";

const ACCES = "GET /api/alertes/acces";
const DISQUE = {
  cle: "1-1-0",
  nom: "Disque presque plein",
  constat: "Il est rempli à 92 %.",
  depuis: "2026-01-05T08:00:00Z",
};
const PLACE = { ...DISQUE, cle: "2-2-1", nom: "Place d'un client", constat: "Dupont a pris 91 %." };

/** Ce que la page donne à la connexion. */
interface Options {
  /** Premier jeton. */
  token: string;
  /** Donne les suivants. */
  getToken: () => Promise<string>;
}
/** Ce que la page fait d'un événement. */
type Suite = (recu: { data: unknown }) => void;

/** Ce que la fausse connexion a reçu de la page, et de quoi lui parler. */
interface Direct {
  /** Adresses demandées. */
  adresses: string[];
  /** Ce que la page a donné. */
  options: Options | undefined;
  /** Ce qu'elle fait de chaque événement. */
  suites: Record<string, Suite>;
}
const direct = vi.hoisted((): Direct => ({ adresses: [], options: undefined, suites: {} }));

vi.mock("centrifuge", () => {
  /** Dit à la vraie de renoncer. */
  class UnauthorizedError extends Error {}
  /** Fausse connexion : le test y parle à la place du wrapper. */
  class Centrifuge {
    /**
     * Retient ce que la page demande.
     *
     * @param adresse - Où se connecter.
     * @param options - Jeton, et de quoi en avoir d'autres.
     */
    constructor(adresse: string, options: Options) {
      direct.adresses.push(adresse);
      direct.options = options;
    }
    /**
     * Retient ce qu'il faut faire d'un événement.
     *
     * @param evenement - Son nom.
     * @param suite - Ce qu'il faut en faire.
     * @returns La connexion.
     */
    on(evenement: string, suite: Suite) {
      direct.suites[evenement] = suite;
      return this;
    }
    /** Se dit prête : tout est branché. */
    connect() {
      direct.suites["prete"] = () => undefined;
    }
  }
  return { Centrifuge, UnauthorizedError };
});

/**
 * Envoie à la page ce que le wrapper enverrait.
 *
 * @param evenement - Nom de l'événement de la connexion.
 * @param alertes - Les alertes qui durent.
 */
function recevoir(evenement: string, ...alertes: object[]) {
  act(() => {
    direct.suites[evenement]?.({ data: { en_cours: alertes } });
  });
}

/**
 * Ouvre une page neuve, chez quelqu'un qui a le droit de voir les alertes.
 *
 * @param droits - Ses droits.
 */
async function ouvrir(droits = ["alertes.voir"]) {
  essai.reponses["GET /api/session"] = json({ ...CONNECTEE, compte: { ...COMPTE, droits } });
  // Chargée ici, et non en haut : chaque test a ainsi sa propre connexion.
  const { Connecte } = await import("@/components/connecte");
  render(<Connecte>La page</Connecte>);
  await screen.findByText("La page");
}

beforeEach(() => {
  // La connexion dure d'une page à l'autre : chaque test repart sans elle.
  vi.resetModules();
  window.sessionStorage.clear();
  Object.assign(direct, { adresses: [], options: undefined, suites: {} });
  essai.reponses[ACCES] = json({ jeton: "un-jeton" });
});

describe("Le bandeau des alertes du serveur", () => {
  it("paraît, change et part avec le problème", async () => {
    await ouvrir();
    await waitFor(() => {
      expect(direct.suites["prete"]).toBeDefined();
    });
    expect(direct.adresses).toEqual(["ws://essai.test/_kora/direct"]);
    expect(direct.options?.token).toBe("un-jeton");
    expect(screen.queryByText(/Le serveur a/)).toBeNull();

    recevoir("message", DISQUE);
    expect(screen.getByText("Le serveur a un problème")).toBeDefined();
    expect(screen.getByText(/rempli à 92\s%/)).toBeDefined();
    const annonce = document.querySelector("[aria-live=polite]");
    expect(annonce?.parentElement?.className).not.toContain("absolute");
    expect(annonce?.textContent).toBe("Le serveur a un problème\u00a0: Disque presque plein.");
    recevoir("publication", DISQUE, PLACE);
    expect(screen.getByText("Le serveur a des problèmes")).toBeDefined();
    recevoir("publication");
    expect(screen.queryByText(/Le serveur a/)).toBeNull();
    // Sans alerte, il ne laisse pas de vide en haut de la page.
    expect(annonce?.parentElement?.className).toContain("absolute");
  });

  it("se masque, et revient pour un autre problème", async () => {
    await ouvrir();
    await waitFor(() => {
      expect(direct.suites["prete"]).toBeDefined();
    });
    recevoir("message", DISQUE);
    await cliquer("Masquer");
    expect(screen.queryByText(/Le serveur a/)).toBeNull();
    // Le bouton est parti : le curseur reste où était le bandeau.
    expect(document.activeElement?.querySelector("[aria-live]")).toBeTruthy();
    recevoir("publication", { ...DISQUE, constat: "Il est rempli à 93 %." });
    expect(screen.queryByText(/Le serveur a/)).toBeNull();
    recevoir("publication", DISQUE, PLACE);
    expect(screen.getByRole("listitem").textContent).toContain("Place d'un client");
    expect(screen.queryByText(/Disque presque plein/)).toBeNull();
  });

  it("montre à la personne suivante ce que la première a masqué", async () => {
    window.sessionStorage.setItem("kora:alertes-masquees", `quelqu-un@exemple.ci ${DISQUE.cle}`);
    await ouvrir();
    await waitFor(() => {
      expect(direct.suites["prete"]).toBeDefined();
    });
    recevoir("message", DISQUE);
    expect(screen.getByRole("listitem")).toBeDefined();
  });

  it("se retire quand le client n'a plus à le voir", async () => {
    await ouvrir();
    await waitFor(() => {
      expect(direct.suites["prete"]).toBeDefined();
    });
    recevoir("message", DISQUE);
    act(() => {
      direct.suites["message"]?.({ data: null });
    });
    expect(screen.queryByText(/Le serveur a/)).toBeNull();
  });

  it("n'est demandé que par qui en a le droit", async () => {
    await ouvrir([]);
    expect(essai.recues.map(([demande]) => demande)).not.toContain(ACCES);
  });

  it("ne se connecte pas sans rien à suivre, comme sous « kora dev »", async () => {
    essai.reponses[ACCES] = json({ jeton: null });
    await ouvrir();
    await waitFor(() => {
      expect(essai.recues.map(([demande]) => demande)).toContain(ACCES);
    });
    expect(direct.adresses).toEqual([]);
  });

  it("renonce à un refus sans déranger la page, et réessaie après une panne", async () => {
    await ouvrir();
    await waitFor(() => {
      expect(direct.suites["prete"]).toBeDefined();
    });
    recevoir("message", DISQUE);
    const { UnauthorizedError } = await import("centrifuge");
    essai.reponses[ACCES] = [
      refus(503, "Panne."),
      json({ jeton: "un-autre" }),
      refus(401, "Session finie.", { type: "kora:connexion-necessaire" }),
    ];
    const demander = () => direct.options?.getToken();
    await expect(demander()).rejects.not.toBeInstanceOf(UnauthorizedError);
    await expect(demander()).resolves.toBe("un-autre");
    await expect(demander()).rejects.toBeInstanceOf(UnauthorizedError);
    expect(essai.departs).toEqual([]);
    // La connexion est finie : ce que l'on savait ne vaut plus.
    recevoir("disconnected");
    expect(screen.queryByText(/Le serveur a/)).toBeNull();

    // La page suivante réessaie : le droit est peut-être revenu.
    essai.reponses[ACCES] = json({ jeton: "encore-un" });
    cleanup();
    await ouvrir();
    await waitFor(() => {
      expect(direct.options?.token).toBe("encore-un");
    });
    expect(direct.adresses).toHaveLength(2);
  });
});
