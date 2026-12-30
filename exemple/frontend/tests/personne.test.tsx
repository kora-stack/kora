import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it } from "vitest";

import { Connecte } from "@/components/connecte";
import { ChampPersonne } from "@/components/personne";
import { Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";

import { choisirLien, cliquer, COMPTE, essai, json, proposer } from "./fausse-api";

const ADRESSE = "/api/personnes-a-choisir";
const AWA = { id: "a1", nom: "Awa Koné", precision: "awa.1@exemple.ci" };
const HOMONYME = { id: "a2", nom: "Awa Koné", precision: "awa.2@exemple.ci" };
const MOUSSA = { id: "m1", nom: "Moussa", precision: null };

/**
 * Affiche une voiture dont l'ancien mécanicien n'a plus de compte, à qui peut la modifier.
 *
 * @returns Le champ du mécanicien.
 */
async function ouvrir() {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    compte: { ...COMPTE, droits: ["voitures.modifier"] },
    secours: false,
  });
  essai.reponses["POST /api/voitures"] = json({});
  render(
    <Connecte>
      <Formulaire
        bouton="Enregistrer"
        envoyer={async (valeurs) => {
          await envoyer("POST", "/api/voitures", lireSaisie(valeurs, { mecanicien: "lien" }));
        }}
      >
        <ChampPersonne
          nom="mecanicien"
          libelle="Mécanicien"
          aide="Celui qui répond au client."
          valeur={["k1", "Koffi (compte désactivé)"]}
          required
        />
      </Formulaire>
    </Connecte>,
  );
  return screen.findByLabelText<HTMLInputElement>("Mécanicien");
}

it("garde la personne d'avant, puis en choisit une autre par son nom", async () => {
  const champ = await ouvrir();
  expect(champ.value).toBe("Koffi (compte désactivé)");
  // Aucun droit de plus à demander : le champ se change.
  expect(champ.readOnly).toBe(false);
  expect(screen.getByText("Celui qui répond au client.")).toBeDefined();
  await cliquer("Enregistrer");
  proposer(ADRESSE, "", [MOUSSA]);
  await choisirLien("Mécanicien", "Moussa");
  await cliquer("Enregistrer");
  await waitFor(() => {
    expect(essai.recues.filter(([demande]) => demande === "POST /api/voitures")).toEqual([
      ["POST /api/voitures", { mecanicien: "k1" }],
      ["POST /api/voitures", { mecanicien: "m1" }],
    ]);
  });
});

it("montre l'adresse de deux personnes du même nom", async () => {
  const champ = await ouvrir();
  proposer(ADRESSE, "Awa", [AWA, HOMONYME]);
  fireEvent.change(champ, { target: { value: "Awa" } });
  const [premiere, seconde] = await screen.findAllByRole("option");
  expect(premiere?.textContent).toContain("awa.1@exemple.ci");
  expect(seconde?.textContent).toContain("awa.2@exemple.ci");
});
