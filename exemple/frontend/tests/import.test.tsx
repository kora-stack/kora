import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { FenetreDImport } from "@/components/import";
import type { ControleDImport } from "@/contrats/commun";

import { choisirFichiers, cliquer, essai, json, plusTard, refus } from "./fausse-api";

const ADRESSE = "/api/seances/import";
const JUSTE: ControleDImport = {
  prets: 48,
  a_corriger: 0,
  refus: [],
  refus_en_tout: 0,
  remarques: ["2 noms existent déjà dans « Séances »."],
};
const FAUX: ControleDImport = {
  prets: 46,
  a_corriger: 2,
  refus: [
    { feuille: "Séances", ligne: 3, colonne: "Prix", raison: "Un nombre est attendu." },
    { feuille: "Billets", ligne: null, colonne: "Place", raison: "Cette colonne manque." },
  ],
  refus_en_tout: 5,
  remarques: [],
};

/**
 * Ouvre la fenêtre d'import.
 *
 * @returns Ce qui reçoit l'annonce, à la fermeture.
 */
function ouvrir() {
  const fermer = vi.fn();
  render(<FenetreDImport adresse={ADRESSE} titre="Séances" fermer={fermer} />);
  return fermer;
}

/** Choisit un fichier Excel. */
async function choisir() {
  await choisirFichiers("Fichier rempli", new File(["contenu"], "janvier.xlsx"));
}

test("un fichier juste ne s'ajoute qu'après un oui", async () => {
  essai.reponses[`POST ${ADRESSE}/controle`] = json(JUSTE);
  essai.reponses[`POST ${ADRESSE}`] = json({ ajoutes: 48 });
  const fermer = ouvrir();
  await choisir();
  await screen.findByText(/janvier\.xlsx\s: 48 éléments prêts\./);
  expect(screen.getByText(/2 noms existent déjà/)).toBeTruthy();
  expect(essai.recues).toEqual([[`POST ${ADRESSE}/controle`, "janvier.xlsx"]]);
  await cliquer("Ajouter les 48 éléments");
  await waitFor(() => {
    expect(fermer).toHaveBeenCalledWith("48 éléments ajoutés.");
  });
  expect(essai.recues.at(-1)).toEqual([`POST ${ADRESSE}`, "janvier.xlsx"]);
});

test("un fichier faux montre chaque place, et ne peut pas s'ajouter", async () => {
  essai.reponses[`POST ${ADRESSE}/controle`] = [json(FAUX), json({ ...JUSTE, prets: 1 })];
  ouvrir();
  await choisir();
  await screen.findByText(/46 éléments prêts, 2 à corriger/);
  expect(screen.getByText("Séances, ligne 3, colonne « Prix »")).toBeTruthy();
  expect(screen.getByText("Billets, colonne « Place »")).toBeTruthy();
  expect(screen.getByText(/Et 3 autres/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^Ajouter/ })).toBeNull();
  // Corrigé, le même fichier se choisit de nouveau.
  await choisir();
  await screen.findByRole("button", { name: "Ajouter cet élément" });
  expect(screen.queryByText(/à corriger/)).toBeNull();
});

test("après une coupure, le même envoi garde son numéro", async () => {
  essai.reponses[`POST ${ADRESSE}/controle`] = json(JUSTE);
  essai.reponses[`POST ${ADRESSE}`] = [
    () => Promise.reject(new TypeError("coupure")),
    json({ ajoutes: 48 }),
  ];
  const fermer = ouvrir();
  await choisir();
  await cliquer("Ajouter les 48 éléments");
  await screen.findByText("L'envoi a été coupé.");
  await cliquer("Ajouter les 48 éléments");
  await waitFor(() => {
    expect(fermer).toHaveBeenCalledOnce();
  });
  expect(essai.cles).toHaveLength(2);
  expect(essai.cles[0]).toBe(essai.cles[1]);
});

test("la fenêtre ne se ferme pas pendant l'ajout", async () => {
  const ajout = plusTard(json({ ajoutes: 48 }));
  essai.reponses[`POST ${ADRESSE}/controle`] = json(JUSTE);
  essai.reponses[`POST ${ADRESSE}`] = ajout.reponse;
  const fermer = ouvrir();
  await choisir();
  await cliquer("Ajouter les 48 éléments");
  await screen.findByText(/Ajout en cours/);
  await cliquer("Annuler");
  expect(fermer).not.toHaveBeenCalled();
  await ajout.arriver();
  expect(fermer).toHaveBeenCalledWith("48 éléments ajoutés.");
});

test("un fichier illisible dit pourquoi, et se remplace", async () => {
  essai.reponses[`POST ${ADRESSE}/controle`] = [
    refus(415, "Ce fichier ne se lit pas."),
    json(JUSTE),
  ];
  ouvrir();
  await choisir();
  await screen.findByText("Ce fichier ne se lit pas.");
  await choisir();
  await screen.findByText(/48 éléments prêts/);
  expect(screen.queryByText("Ce fichier ne se lit pas.")).toBeNull();
});

test("un fichier se dépose aussi, et le modèle se télécharge", async () => {
  essai.reponses[`POST ${ADRESSE}/controle`] = json(JUSTE);
  essai.reponses[`POST ${ADRESSE}/modele`] = refus(503, "Réessayez dans un moment.");
  ouvrir();
  await cliquer("Télécharger le modèle");
  await screen.findByText("Réessayez dans un moment.");
  fireEvent.drop(screen.getByText("Choisir un fichier"), {
    dataTransfer: { files: [new File(["contenu"], "janvier.xlsx")] },
  });
  await screen.findByText(/48 éléments prêts/);
});
