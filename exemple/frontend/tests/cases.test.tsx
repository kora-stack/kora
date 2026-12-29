import { render, screen, waitFor, within } from "@testing-library/react";
import { expect, it } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { Formulaire, PlusieursChoix } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";
import { lireSaisie, plusieurs } from "@/lib/champs";

import { cliquer, cocherParmi, essai, json, refus } from "./fausse-api";

const ALLERGIES = { lait: "Lait", arachide: "Arachide", pollen: "Pollen" };

/**
 * Formulaire d'un patient, avec ses allergies à cocher.
 *
 * @param props - Propriétés.
 * @param props.coches - Celles déjà enregistrées.
 * @returns Le formulaire.
 */
function Patient({ coches }: { coches?: string[] | null }) {
  const { brouillon, effacer } = useBrouillon("patients");
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs, _donnees, cle) => {
        const saisie = lireSaisie(valeurs, { allergies: plusieurs(ALLERGIES) });
        await envoyer("POST", "/api/patients", saisie, cle);
        effacer();
      }}
    >
      <PlusieursChoix
        nom="allergies"
        libelle="Allergies"
        options={Object.entries(ALLERGIES)}
        coches={coches}
      />
    </Formulaire>
  );
}

/**
 * Ouvre le formulaire, comme si la personne arrivait sur la page.
 *
 * @param coches - Les allergies déjà enregistrées.
 * @returns De quoi quitter la page.
 */
async function ouvrir(coches?: string[] | null) {
  const { unmount } = render(
    <Connecte>
      <Patient {...(coches !== undefined && { coches })} />
    </Connecte>,
  );
  await screen.findByRole("group", { name: "Allergies" });
  return unmount;
}

/**
 * Lit les cases cochées.
 *
 * @returns Leur texte, dans l'ordre de l'écran.
 */
function cochees() {
  const cases = within(screen.getByRole("group", { name: "Allergies" }));
  return cases
    .getAllByRole<HTMLInputElement>("checkbox")
    .filter(({ checked }) => checked)
    .map(({ labels }) => labels?.[0]?.textContent);
}

it("envoie les choix cochés, dans l'ordre de la liste", async () => {
  essai.reponses["POST /api/patients"] = json({});
  await ouvrir(["pollen"]);
  expect(cochees()).toEqual(["Pollen"]);
  cocherParmi("Allergies", ["Lait"]);
  await cliquer("Enregistrer");
  const envoi = essai.recues.find(([appel]) => appel === "POST /api/patients");
  expect(envoi?.[1]).toEqual({ allergies: ["lait", "pollen"] });
});

it("demande au moins un choix, et y remet le curseur", async () => {
  await ouvrir(null);
  await cliquer("Enregistrer");
  expect(await screen.findByText("Cochez au moins un choix.")).toBeDefined();
  // Le curseur est placé juste après l'affichage du message, pas en même temps.
  await waitFor(() => {
    expect(document.activeElement).toBe(screen.getByLabelText("Lait"));
  });
});

it.each(["body.allergies", "body.allergies.0"])(
  "place le refus de « %s » sous les cases",
  async (champ) => {
    essai.reponses["POST /api/patients"] = refus(422, "Un champ ne convient pas.", {
      erreurs: [{ champ, message: "À revoir." }],
    });
    await ouvrir(["lait"]);
    await cliquer("Enregistrer");
    const cases = within(screen.getByRole("group", { name: "Allergies" }));
    expect(await cases.findByText("À revoir.")).toBeDefined();
  },
);

it("retrouve les cases d'une saisie interrompue", async () => {
  const quitter = await ouvrir();
  cocherParmi("Allergies", ["Arachide", "Pollen"]);
  quitter();
  await ouvrir();
  expect(cochees()).toEqual(["Arachide", "Pollen"]);
});
