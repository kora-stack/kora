import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Connecte } from "@/components/connecte";
import { raconter, Travaux } from "@/components/travaux/travaux";
import type { TravailSuivi } from "@/contrats/travaux";

import { cliquer, COMPTE, CONNECTEE, essai, json, refus } from "./fausse-api";

const A_DECIDER = "GET /api/travaux?voir=a_decider&page=1";
const A_VENIR = "GET /api/travaux?voir=a_venir&page=1";
const TERMINES = "GET /api/travaux?voir=termines&page=1";

/** Rappel qui a échoué. */
const RAPPEL: TravailSuivi = {
  id: "t1",
  titre: "Rappeler une consultation",
  etat: "echec",
  regulier: false,
  a_faire_le: "2026-03-02T07:00:00Z",
  essais: 6,
  essais_permis: 6,
  erreur: "La boîte d'envoi ne répond pas.",
  lance_le: "2026-03-01T07:00:00Z",
  lance_par: "Koffi",
  fini_le: "2026-03-02T16:36:00Z",
  decide_par: null,
  a_lire: false,
};

/**
 * Prépare une page de travaux.
 *
 * @param travaux - Chacun par ce qui le distingue du rappel.
 * @returns De quoi fabriquer la réponse.
 */
const page = (...travaux: Partial<TravailSuivi>[]) =>
  json({
    total: travaux.length,
    pages: 1,
    elements: travaux.map((travail, rang) => ({ ...RAPPEL, id: `t${String(rang)}`, ...travail })),
  });

/** Affiche la page, puis attend sa liste. */
async function ouvrir() {
  render(
    <Connecte>
      <Travaux />
    </Connecte>,
  );
  await waitFor(() => {
    expect(etat().textContent).not.toMatch(/Chargement/);
  });
}

/**
 * Trouve la phrase qui dit ce que la liste contient.
 *
 * @returns Le paragraphe.
 */
const etat = () => screen.getByRole("status");

/**
 * Trouve la ligne d'un travail.
 *
 * @param titre - Son titre.
 * @returns La ligne.
 */
const ligne = async (titre: string) => {
  const trouvee = (await screen.findByText(titre)).closest("li");
  if (!trouvee) throw new Error(`pas de ligne « ${titre} »`);
  return trouvee;
};

beforeEach(() => {
  essai.reponses = {
    "GET /api/session": json({
      ...CONNECTEE,
      compte: { ...COMPTE, droits: ["travaux.suivre"] },
    }),
    [A_DECIDER]: page({}),
    [A_VENIR]: page(),
    [TERMINES]: page(),
  };
});

describe("la page « Travaux »", () => {
  it("montre d'abord ce qui attend une décision, avec la raison", async () => {
    await ouvrir();
    const rappel = await ligne("Rappeler une consultation");
    expect(rappel.textContent).toContain("après 6 essais");
    expect(rappel.textContent).toContain("La boîte d'envoi ne répond pas.");
    expect(rappel.textContent).toContain("par Koffi");
    expect(screen.getByRole("button", { name: "À décider", pressed: true })).toBeDefined();
  });

  it("relance un travail, puis place le curseur sur l'annonce", async () => {
    essai.reponses[A_DECIDER] = [page({}), page()];
    essai.reponses["POST /api/travaux/t0/relance"] = json({ ...RAPPEL, etat: "attente" });
    await ouvrir();
    await cliquer("Relancer : Rappeler une consultation");
    await waitFor(() => {
      expect(etat().textContent).toContain("« Rappeler une consultation » est relancé.");
    });
    expect(document.activeElement).toBe(etat());
    await waitFor(() => {
      expect(etat().textContent).toContain("Rien n'attend votre décision.");
    });
  });

  it("essaie maintenant ce qui attend après une erreur, et rien d'autre", async () => {
    const attend = { ...RAPPEL, id: "t0", etat: "attente", essais: 2 } as const;
    essai.reponses[A_VENIR] = [
      page(attend, { ...attend, id: "t1", titre: "Compter les visites", erreur: null }),
      page(),
    ];
    essai.reponses["POST /api/travaux/t0/relance"] = json({ ...attend, erreur: null });
    await ouvrir();
    await cliquer("À venir");
    await ligne("Compter les visites");
    expect(screen.queryByRole("button", { name: "Relancer : Compter les visites" })).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Essayer maintenant/ })).toHaveLength(1);
    await cliquer("Essayer maintenant : Rappeler une consultation");
    await waitFor(() => {
      expect(etat().textContent).toContain("« Rappeler une consultation » est relancé.");
    });
  });

  it("dit pourquoi une relance est refusée, sur la ligne", async () => {
    essai.reponses["POST /api/travaux/t0/relance"] = refus(409, "Quelqu'un l'a déjà relancé.");
    await ouvrir();
    await cliquer("Relancer : Rappeler une consultation");
    const rappel = await ligne("Rappeler une consultation");
    expect(await within(rappel).findByText("Quelqu'un l'a déjà relancé.")).toBeDefined();
  });

  it("demande une confirmation avant d'abandonner", async () => {
    essai.reponses[A_DECIDER] = [page({}), page()];
    essai.reponses["POST /api/travaux/t0/abandon"] = json({ ...RAPPEL, etat: "abandonne" });
    await ouvrir();
    await cliquer("Abandonner : Rappeler une consultation");
    const fenetre = await screen.findByRole("dialog");
    expect(essai.recues.some(([demande]) => demande.includes("abandon"))).toBe(false);
    fireEvent.click(within(fenetre).getByRole("button", { name: "Abandonner" }));
    await waitFor(() => {
      expect(etat().textContent).toContain("« Rappeler une consultation » est abandonné.");
    });
  });

  it("ne propose que ce qui est possible", async () => {
    essai.reponses[A_VENIR] = page(
      { titre: "Bilan", etat: "attente", regulier: true, erreur: null },
      { titre: "Envoi", etat: "attente", erreur: null },
      { titre: "Tri", etat: "en_cours", erreur: null },
    );
    essai.reponses[A_DECIDER] = page(
      { titre: "retire.ancien", essais_permis: null },
      { titre: "Vieux rappel", etat: "retard" },
    );
    await ouvrir();
    const boutons = async (titre: string) =>
      within(await ligne(titre))
        .queryAllByRole("button")
        .map(({ textContent }) => textContent);
    expect(await boutons("retire.ancien")).toEqual(["Abandonner"]);
    expect(await boutons("Vieux rappel")).toEqual(["Le faire", "Abandonner"]);
    await cliquer("À venir");
    expect(await boutons("Bilan")).toEqual([]);
    expect(await boutons("Envoi")).toEqual(["Abandonner"]);
    expect(await boutons("Tri")).toEqual([]);
  });

  it("montre un e-mail qui n'est pas parti, avec ce que son bouton ouvre", async () => {
    essai.reponses[A_DECIDER] = page({ titre: "Envoyer un e-mail", a_lire: true });
    essai.reponses["GET /api/travaux/t0/message"] = [
      refus(404, "Ce message ne se lit plus."),
      json({
        a: "mariam@exemple.ci",
        sujet: "Votre séance de samedi",
        texte: "Bonjour Mariam,\n\nVotre place est gardée.",
        bouton: "Voir ma place",
        page: "http://127.0.0.1:3000/places/7",
      }),
    ];
    await ouvrir();
    await cliquer("Lire le message : Envoyer un e-mail");
    expect(await screen.findByText("Ce message ne se lit plus.")).toBeDefined();
    await cliquer("Lire le message : Envoyer un e-mail");
    const fenetre = await screen.findByRole("dialog", { name: "Votre séance de samedi" });
    expect(fenetre.textContent).toContain("Pour mariam@exemple.ci");
    expect(fenetre.textContent).toContain("Votre place est gardée.");
    expect(within(fenetre).getByRole("link", { name: "Voir ma place" }).getAttribute("href")).toBe(
      "http://127.0.0.1:3000/places/7",
    );
    fireEvent.click(within(fenetre).getByRole("button", { name: "Fermer" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("change de vue, et dit qui a décidé", async () => {
    essai.reponses[TERMINES] = page({ etat: "abandonne", decide_par: "Awa" });
    await ouvrir();
    await cliquer("Terminés");
    expect((await ligne("Rappeler une consultation")).textContent).toContain("Abandonné par Awa.");
    expect(etat().textContent).toContain("1 travail");
  });
});

describe("raconter un travail", () => {
  const maintenant = new Date(2026, 2, 3, 8);
  const hier = new Date(2026, 2, 2, 7).toISOString();
  const tantot = new Date(2026, 2, 3, 9, 10).toISOString();

  it.each<[Partial<TravailSuivi>, RegExp]>([
    [{ etat: "retard", a_faire_le: hier }, /^Prévu hier à 7\sh\s00, et pas commencé à temps/],
    [{ etat: "echec", essais: 1, fini_le: hier }, /^Arrêté hier à 7\sh\s00, après 1 essai\.$/],
    [{ etat: "echec", essais: 0, fini_le: hier }, /^Arrêté hier à 7\sh\s00\.$/],
    [{ etat: "en_cours", essais: 2 }, /^En cours, essai 2 sur 6\.$/],
    [{ etat: "attente", essais: 0, a_faire_le: tantot }, /^Prévu aujourd'hui à 9\sh\s10\.$/],
    [{ etat: "attente", essais: 0, a_faire_le: hier }, /^Va commencer\.$/],
    [
      { etat: "attente", essais: 1, a_faire_le: tantot },
      /^Nouvel essai aujourd'hui à 9\sh\s10, le 2e sur 6\.$/,
    ],
    [{ etat: "fini", fini_le: hier }, /^Fait hier à 7\sh\s00\.$/],
    [{ etat: "abandonne", fini_le: hier }, /^Abandonné hier à 7\sh\s00\.$/],
  ])("%j", (travail, attendu) => {
    expect(raconter({ ...RAPPEL, ...travail }, maintenant)).toMatch(attendu);
  });
});
