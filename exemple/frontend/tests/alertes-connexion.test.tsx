import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { COMPTE, CONNECTEE, essai, json, refus } from "./fausse-api";

// La vraie bibliothèque, avec un faux réseau : ce sont ses retours après une coupure qui comptent ici.

/** Une demande de la bibliothèque : son numéro, et le jeton si elle se connecte. */
interface Commande {
  /** Numéro à remettre dans la réponse. */
  id: number;
  /** Présent si elle se connecte. */
  connect?: { token: string };
}

/** Jetons montrés, du premier au dernier. */
let jetons: string[] = [];
/** Connexions ouvertes, de la première à la dernière. */
let prises: FaussePrise[] = [];

/** WebSocket dont le test tient l'autre bout. Seul le jeton « neuf » et le premier sont bons. */
class FaussePrise {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  readyState = FaussePrise.CONNECTING;
  binaryType = "blob";
  onopen: (() => void) | null = null;
  onmessage: ((recu: { data: string }) => void) | null = null;
  onclose: ((fin: { code: number; reason: string }) => void) | null = null;
  onerror: (() => void) | null = null;

  /** S'ouvre au tour suivant, comme une vraie. */
  constructor() {
    prises.push(this);
    setTimeout(() => {
      this.readyState = FaussePrise.OPEN;
      this.onopen?.();
    });
  }

  /**
   * Répond comme le wrapper : un jeton périmé est à changer, et un bon reçoit l'état du moment.
   *
   * @param texte - Une commande par ligne, en JSON.
   */
  send(texte: string) {
    for (const ligne of texte.split("\n").filter(Boolean)) {
      const { id, connect } = JSON.parse(ligne) as Commande;
      if (!connect) continue;
      jetons.push(connect.token);
      const perime = prises.length > 1 && connect.token !== "neuf";
      if (perime) this.dire({ id, error: { code: 109, message: "token expired" } });
      else {
        this.dire({ id, connect: { client: "essai", version: "" } });
        this.dire({ push: { message: { data: { en_cours: [ALERTE] } } } });
      }
    }
  }

  /**
   * Envoie à la page.
   *
   * @param message - Ce qui part, en JSON.
   */
  dire(message: object) {
    setTimeout(() => this.onmessage?.({ data: JSON.stringify(message) }));
  }

  /**
   * Ferme la connexion.
   *
   * @param code - Pourquoi. À partir de 3500, la page ne revient pas.
   * @param reason - La même chose en mots.
   */
  close(code = 1000, reason = "") {
    this.readyState = FaussePrise.CLOSED;
    this.onclose?.({ code, reason });
  }
}

const ALERTE = {
  cle: "1-1-0",
  nom: "Application muette",
  constat: "Elle ne répond plus.",
  depuis: "2026-01-05T08:00:00Z",
};

beforeEach(() => {
  jetons = [];
  prises = [];
  vi.stubGlobal("WebSocket", FaussePrise);
  essai.reponses["GET /api/session"] = json({
    ...CONNECTEE,
    compte: { ...COMPTE, droits: ["alertes.voir"] },
  });
});

it("revient seule avec un jeton neuf, et garde le bandeau pendant ce temps", async () => {
  essai.reponses["GET /api/alertes/acces"] = [
    json({ jeton: "premier" }),
    refus(503, "L'application redémarre."),
    json({ jeton: "neuf" }),
  ];
  const { Connecte } = await import("@/components/connecte");
  render(<Connecte>La page</Connecte>);
  // Chargée à la demande, la bibliothèque du temps réel arrive tard sur un poste occupé : la seconde
  // d'attente habituelle n'y suffit pas toujours.
  expect(await screen.findByRole("listitem", {}, { timeout: 10_000 })).toBeDefined();

  // La bibliothèque tire ses attentes au hasard : trois de suite vont jusqu'à 20 secondes. Ici, les
  // plus courtes, 2 secondes chacune : le test dure toujours pareil.
  vi.spyOn(Math, "random").mockReturnValue(0);
  // Fin du jeton : le wrapper renvoie la page.
  prises[0]?.close(3005, "expired");
  await waitFor(
    () => {
      expect(jetons.at(-1)).toBe("neuf");
    },
    { timeout: 15_000 },
  );
  expect(screen.getByRole("listitem").textContent).toContain("Application muette");
}, 30_000);
