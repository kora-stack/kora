import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { Equipes } from "@/components/equipes/equipes";
import type { Membre } from "@/contrats/equipes";

import {
  choisirLien,
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  refus,
  remplir,
  vide,
  visiter,
} from "./fausse-api";

const AWA: Membre = { id: "awa", nom: "Awa", email: "awa@exemple.ci", actif: true };
const KOFFI: Membre = { id: "koffi", nom: "", email: "koffi@exemple.ci", actif: false };
const LISTE = "GET /api/equipes?page=1";
const MEMBRES = "GET /api/equipes/bouake/membres?page=1";
const CANDIDATS = "GET /api/equipes/bouake/candidats?page=1";

/**
 * Prépare une page de liste.
 *
 * @param elements - Ce qu'elle contient.
 * @returns De quoi fabriquer la réponse.
 */
const page = (...elements: object[]) => json({ total: elements.length, pages: 1, elements });

/**
 * Dit quelles demandes ont changé quelque chose.
 *
 * @returns Leur méthode et leur adresse, dans l'ordre.
 */
const gestes = () => essai.recues.map(([demande]) => demande).filter((d) => !d.startsWith("GET"));

beforeEach(async () => {
  essai.reponses["GET /api/session"] = json({
    ...CONNECTEE,
    compte: { ...COMPTE, droits: ["equipes.gerer"] },
  });
  essai.reponses[LISTE] = page({ id: "bouake", nom: "Bouaké", membres: 2 });
  essai.reponses[MEMBRES] = page(AWA, KOFFI);
  visiter("/equipes/");
  render(
    <Connecte>
      <Preuve>
        <Equipes />
      </Preuve>
    </Connecte>,
  );
  await screen.findByText("Bouaké");
});

describe("Equipes", () => {
  it("crée une équipe, puis l'ouvre pour y mettre des personnes", async () => {
    essai.reponses["POST /api/equipes"] = [
      refus(409, "Une autre équipe porte déjà ce nom.", {
        erreurs: [{ champ: "body.nom", message: "Ce nom est pris." }],
      }),
      json({ id: "bouake", nom: "Bouaké nord", membres: 0 }),
    ];
    essai.reponses[MEMBRES] = [page(), page(AWA)];
    essai.reponses[CANDIDATS] = page(AWA);
    essai.reponses["PUT /api/equipes/bouake/membres/awa"] = vide;
    await cliquer("Créer une équipe");
    remplir("Nom de l'équipe", "Bouaké");
    await cliquer("Créer l'équipe");
    expect(await screen.findByText("Ce nom est pris.")).toBeDefined();
    remplir("Nom de l'équipe", "Bouaké nord");
    await cliquer("Créer l'équipe");

    const fenetre = within(await screen.findByRole("dialog", { name: "Équipe Bouaké nord" }));
    expect(await fenetre.findByText("Personne pour l'instant.")).toBeDefined();
    await choisirLien("Ajouter une personne", /Awa/);
    await cliquer("Ajouter");
    expect(await fenetre.findByText(/Personne ajoutée/)).toBeDefined();
    expect(await fenetre.findByRole("button", { name: "Retirer Awa" })).toBeDefined();
    // Prêt pour la personne suivante.
    expect(fenetre.getByLabelText<HTMLInputElement>("Ajouter une personne").value).toBe("");
    expect(gestes()).toEqual([
      "POST /api/equipes",
      "POST /api/equipes",
      "PUT /api/equipes/bouake/membres/awa",
    ]);
  });

  it("retire une personne, et dit le refus sur sa ligne", async () => {
    essai.reponses[MEMBRES] = [page(AWA, KOFFI), page(AWA, KOFFI), page(AWA)];
    essai.reponses["DELETE /api/equipes/bouake/membres/koffi"] = [
      refus(503, "La base ne répond pas."),
      vide,
    ];
    await cliquer("Modifier Bouaké");
    const fenetre = within(await screen.findByRole("dialog"));
    // Sans nom, l'adresse le remplace.
    expect(await fenetre.findByText("compte désactivé")).toBeDefined();
    await cliquer("Retirer koffi@exemple.ci");
    expect((await fenetre.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Retirer koffi@exemple.ci");
    const annonce = await fenetre.findByText(/Personne retirée/);
    expect(document.activeElement).toBe(annonce);
    await waitFor(() => {
      expect(fenetre.queryByText("koffi@exemple.ci")).toBeNull();
    });
  });

  it("renomme une équipe, et relit la liste en fermant", async () => {
    essai.reponses["PUT /api/equipes/bouake"] = vide;
    await cliquer("Modifier Bouaké");
    remplir("Nom de l'équipe", " Korhogo ");
    essai.reponses[LISTE] = page({ id: "bouake", nom: "Korhogo", membres: 1 });
    await cliquer("Renommer");
    expect(await screen.findByRole("dialog", { name: "Équipe Korhogo" })).toBeDefined();
    await cliquer("Fermer");
    expect(await screen.findByText("Korhogo")).toBeDefined();
    expect(screen.getByText("1 personne")).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("supprime une équipe après avoir dit ce que cela change", async () => {
    essai.reponses["DELETE /api/equipes/bouake"] = vide;
    await cliquer("Supprimer Bouaké");
    expect((await screen.findByRole("dialog")).textContent).toMatch(/gardent leur compte/);
    essai.reponses[LISTE] = page();
    await cliquer("Supprimer");
    expect(await screen.findByText(/Équipe supprimée\. Aucune équipe\./)).toBeDefined();
  });
});
