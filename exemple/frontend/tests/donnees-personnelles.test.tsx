import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Connecte } from "@/components/connecte";
import { DonneesPersonnelles } from "@/components/donnees-personnelles/donnees-personnelles";
import type { FichePersonnelle, FichesTrouvees } from "@/contrats/donnees_personnelles";

import { cliquer, COMPTE, CONNECTEE, essai, json, refus, remplir, vide } from "./fausse-api";

const RECHERCHE = "POST /api/donnees-personnelles/recherche";
const DOSSIER = "POST /api/donnees-personnelles/dossier";
const EFFACEMENT = "POST /api/donnees-personnelles/effacement";

/** Fiche d'une patiente. */
const FATOU: FichePersonnelle = {
  source: "patients",
  id: "p1",
  module: "Patients",
  nom: "Fatou Diop",
  supprimee: false,
  champs: [{ libelle: "Téléphone", valeur: "07 01 02 03 04" }],
  fichiers: [
    { libelle: "Ordonnances", nom: "mars.pdf" },
    { libelle: "Ordonnances", nom: "avril.pdf" },
  ],
};
/** Fiche d'un autre module, avec le même identifiant, mise à la corbeille. */
const RENDEZ_VOUS: FichePersonnelle = {
  source: "rendez_vous",
  id: "p1",
  module: "Rendez-vous",
  nom: null,
  supprimee: true,
  champs: [],
  fichiers: [],
};

/**
 * Prépare ce que la recherche rend.
 *
 * @param reponse - Ce qui change d'une recherche où rien ne manque.
 * @returns De quoi fabriquer la réponse.
 */
const trouver = (reponse: Partial<FichesTrouvees>) =>
  json({ fiches: [], suites: [], absents: [], reserves: [], ...reponse });

/** Ouvre la page et cherche « Fatou ». */
async function chercher() {
  render(
    <Connecte>
      <DonneesPersonnelles />
    </Connecte>,
  );
  await screen.findByLabelText("Nom, téléphone ou e-mail");
  remplir("Nom, téléphone ou e-mail", "Fatou");
  await cliquer("Chercher la personne");
}

/**
 * Donne les demandes reçues à une adresse.
 *
 * @param demande - Méthode et adresse.
 * @returns Leurs corps.
 */
const corpsDe = (demande: string) =>
  essai.recues.filter(([recue]) => recue === demande).map(([, corps]) => corps);

/** Noms des fichiers enregistrés par le navigateur. */
let enregistres: string[] = [];

beforeEach(() => {
  enregistres = [];
  essai.reponses["GET /api/session"] = json({
    ...CONNECTEE,
    compte: { ...COMPTE, droits: ["donnees-personnelles.chercher"] },
  });
  // jsdom n'enregistre pas de fichier.
  URL.createObjectURL = () => "blob:essai";
  URL.revokeObjectURL = () => undefined;
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    enregistres.push(this.download);
  });
});

describe("la page « Données personnelles »", () => {
  it("montre les fiches de tous les modules, sans rien cocher", async () => {
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU, RENDEZ_VOUS] });

    await chercher();

    const [fatou, rendezVous] = within(await screen.findByRole("list", { name: "Fiches" }))
      .getAllByRole("listitem")
      .map((ligne) => ligne.textContent);
    expect(fatou).toContain("Fatou Diop");
    expect(fatou).toContain("Téléphone : 07 01 02 03 04");
    expect(fatou).toContain("Ordonnances : mars.pdf");
    expect(fatou).toContain("Ordonnances : avril.pdf");
    expect(rendezVous).toContain("Nom réservé");
    expect(rendezVous).toContain("Rendez-vous, dans la corbeille");
    expect(corpsDe(RECHERCHE)).toEqual([{ recherche: "Fatou" }]);
    for (const caseACocher of screen.getAllByRole<HTMLInputElement>("checkbox"))
      expect(caseACocher.checked).toBe(false);
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("dit ce qui manque à la réponse", async () => {
    essai.reponses[RECHERCHE] = trouver({
      suites: ["Patients"],
      absents: ["Rendez-vous"],
      reserves: ["Dossiers : Salaire"],
    });

    await chercher();

    expect(await screen.findByText("Aucune fiche trouvée.")).toBeDefined();
    expect(screen.getByRole("alert").textContent).toContain("Rendez-vous");
    expect(screen.getAllByRole("note").map((note) => note.textContent)).toEqual([
      expect.stringContaining("Patients"),
      expect.stringContaining("Dossiers : Salaire"),
    ]);
  });

  it("télécharge les fiches cochées, et elles seules", async () => {
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU, RENDEZ_VOUS] });
    essai.reponses[DOSSIER] = () => new Response("PK");
    await chercher();

    await cliquer("Télécharger");
    expect(screen.getByRole("alert").textContent).toContain("Cochez d'abord");
    expect(corpsDe(DOSSIER)).toEqual([]);

    const [, seconde] = screen.getAllByRole("checkbox");
    if (seconde) fireEvent.click(seconde);
    expect(screen.queryByRole("alert")).toBeNull();
    await cliquer("Télécharger 1 fiche");

    expect(await screen.findByText("Dossier téléchargé : 1 fiche.")).toBeDefined();
    expect(corpsDe(DOSSIER)).toEqual([{ fiches: [{ source: "rendez_vous", id: "p1" }] }]);
    expect(enregistres).toEqual(["donnees-personnelles.zip"]);
  });

  it("redemande le mot de passe s'il est ancien, puis télécharge", async () => {
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU] });
    essai.reponses[DOSSIER] = [
      refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" }),
      () => new Response("PK"),
    ];
    essai.reponses["POST /api/session/preuve"] = vide;
    await chercher();
    fireEvent.click(await screen.findByRole("checkbox"));
    await cliquer("Télécharger 1 fiche");

    await screen.findByLabelText("Mot de passe");
    remplir("Mot de passe", "essai");
    await cliquer("Continuer");

    await waitFor(() => {
      expect(enregistres).toHaveLength(1);
    });
    // Les cases cochées sont restées.
    expect(screen.getByRole<HTMLInputElement>("checkbox").checked).toBe(true);
  });

  it("montre le refus, sans enregistrer de fichier", async () => {
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU] });
    essai.reponses[DOSSIER] = refus(404, "Une fiche choisie n'existe plus.");
    await chercher();
    fireEvent.click(await screen.findByRole("checkbox"));
    await cliquer("Télécharger 1 fiche");

    expect((await screen.findByRole("alert")).textContent).toBe("Une fiche choisie n'existe plus.");
    expect(enregistres).toEqual([]);
  });

  it("refuse plus de 200 fiches avant de les demander", async () => {
    const fiches = Array.from({ length: 201 }, (_, rang) => ({ ...FATOU, id: `p${String(rang)}` }));
    essai.reponses[RECHERCHE] = trouver({ fiches });
    await chercher();
    // Par le texte : chercher par rôle parmi autant de lignes prend des secondes dans jsdom.
    await screen.findByText(/^201 fiches trouvées/);
    const cases = document.querySelectorAll<HTMLInputElement>("input[type=checkbox]");
    // Ensemble : la page ne se redessine qu'une fois.
    act(() => {
      for (const caseACocher of cases) caseACocher.click();
    });
    fireEvent.click(screen.getByText("Télécharger 201 fiches"));

    expect(screen.getByText(/^200 fiches au plus/)).toBeDefined();
    expect(corpsDe(DOSSIER)).toEqual([]);
  });

  /** Donne aussi le droit d'effacer. */
  function permettre() {
    essai.reponses["GET /api/session"] = json({
      ...CONNECTEE,
      compte: {
        ...COMPTE,
        droits: ["donnees-personnelles.chercher", "donnees-personnelles.effacer"],
      },
    });
  }

  it("ne propose pas d'effacer à qui n'en a pas le droit", async () => {
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU] });
    await chercher();
    fireEvent.click(await screen.findByRole("checkbox"));
    expect(screen.queryByRole("button", { name: /Effacer/ })).toBeNull();
  });

  it("dit ce qui part, demande EFFACER, puis retire les fiches vidées", async () => {
    permettre();
    essai.reponses[RECHERCHE] = trouver({
      fiches: [FATOU, RENDEZ_VOUS],
      reserves: ["Patients : Diagnostic", "Dossiers : Salaire"],
      suites: ["Séances"],
    });
    essai.reponses[EFFACEMENT] = [
      refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" }),
      json({ fiches: 1, fichiers_restants: 2 }),
    ];
    essai.reponses["POST /api/session/preuve"] = vide;
    await chercher();
    await cliquer("Effacer…");
    expect(screen.getByRole("alert").textContent).toContain("Cochez d'abord");
    const [premiere] = screen.getAllByRole("checkbox");
    if (premiere) fireEvent.click(premiere);
    await cliquer("Effacer 1 fiche…");

    const fenetre = within(screen.getByRole("dialog"));
    expect(fenetre.getByRole("listitem").textContent).toBe(
      "Fatou Diop, Patients : Téléphone, Ordonnances",
    );
    const notes = fenetre.getAllByRole("note").map((note) => note.textContent);
    expect(notes[0]).toContain("Patients : Diagnostic");
    expect(notes[0]).not.toContain("Salaire");
    expect(notes[1]).toContain("Séances");

    remplir("Tapez EFFACER pour confirmer", "oui");
    await cliquer("Effacer 1 fiche");
    expect((await fenetre.findByRole("alert")).textContent).toBe("Tapez EFFACER pour confirmer.");
    expect(corpsDe(EFFACEMENT)).toEqual([]);

    remplir("Tapez EFFACER pour confirmer", "effacer ");
    await cliquer("Effacer 1 fiche");
    await screen.findByLabelText("Mot de passe");
    remplir("Mot de passe", "essai");
    await cliquer("Continuer");

    const phrase = await screen.findByText(/^1 fiche effacée\. Le stockage ne répond pas/);
    await waitFor(() => {
      expect(document.activeElement).toBe(phrase);
    });
    expect(phrase.textContent).toContain("2 fichiers joints ne se montrent plus");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(corpsDe(EFFACEMENT).at(-1)).toEqual({ fiches: [{ source: "patients", id: "p1" }] });
    expect(
      within(screen.getByRole("list", { name: "Fiches" })).getAllByRole("listitem"),
    ).toHaveLength(1);
    expect(screen.queryByText("Fatou Diop")).toBeNull();
  });

  it("garde les fiches si l'on renonce ou si l'API refuse", async () => {
    permettre();
    essai.reponses[RECHERCHE] = trouver({ fiches: [FATOU] });
    essai.reponses[EFFACEMENT] = refus(409, "Le module « Patients » refuse.");
    await chercher();
    fireEvent.click(await screen.findByRole("checkbox"));
    await cliquer("Effacer 1 fiche…");
    remplir("Tapez EFFACER pour confirmer", "EFFACER");
    await cliquer("Effacer 1 fiche");
    expect((await screen.findByRole("alert")).textContent).toBe("Le module « Patients » refuse.");
    await cliquer("Annuler");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("Fatou Diop")).toBeDefined();
  });

  it("retire les fiches d'avant dès qu'on cherche une autre personne", async () => {
    essai.reponses[RECHERCHE] = [trouver({ fiches: [FATOU] }), refus(503, "La base est arrêtée.")];
    await chercher();
    await screen.findByRole("list", { name: "Fiches" });

    remplir("Nom, téléphone ou e-mail", "Koffi");
    await cliquer("Chercher la personne");

    expect((await screen.findByRole("alert")).textContent).toBe("La base est arrêtée.");
    expect(screen.queryByRole("list", { name: "Fiches" })).toBeNull();
  });
});
