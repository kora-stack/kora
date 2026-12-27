import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { Remplacants } from "@/components/validation/remplacants";
import type { Remplacement, Remplacements } from "@/contrats/validation";
import { debutDuJour } from "@/lib/champs";
import { aLaPlaceDe, raconterLesJours } from "@/lib/validation";

import {
  choisirLien,
  cliquer,
  CONNECTEE,
  essai,
  json,
  proposer,
  refus,
  remplir,
} from "./fausse-api";

const ADRESSE = "/api/validation/remplacements";
const LIRE = `GET ${ADRESSE}`;
const CHOISIR = `POST ${ADRESSE}`;

const SEMAINE: Remplacement = {
  id: "r1",
  absent: { id: "mariam", nom: "Mariam" },
  remplacant: { id: "fatou", nom: "Fatou" },
  moi: "absent",
  du: debutDuJour("2026-01-03"),
  jusqu_a: debutDuJour("2026-01-10", 1),
  choisi_par: "Mariam",
  ne_voit_pas: [],
  voit_son_equipe: [],
};

/**
 * Prépare ce que l'API donne.
 *
 * @param lus - Ce qui diffère d'une personne qui décide, sans remplaçant.
 * @returns De quoi fabriquer la réponse.
 */
const lus = (lus: Partial<Remplacements> = {}) =>
  json({ peut_decider: true, tous: false, elements: [], ...lus });

/**
 * Affiche la carte.
 *
 * @param autres - Vrai pour celle de la page « Circuits ».
 */
function afficher(autres = false) {
  render(
    <Connecte>
      <Preuve>
        <p>Page prête</p>
        <Remplacants autres={autres} />
      </Preuve>
    </Connecte>,
  );
}

/**
 * Donne le corps des demandes envoyées à une adresse.
 *
 * @param demande - « MÉTHODE adresse ».
 * @returns Les corps, dans l'ordre.
 */
const envoyes = (demande: string) =>
  essai.recues.filter(([recue]) => recue === demande).map(([, corps]) => corps);

beforeEach(() => {
  essai.reponses["GET /api/session"] = json(CONNECTEE);
  proposer("/api/validation/decideurs", "", [
    { id: "fatou", nom: "Fatou", email: "fatou@exemple.ci" },
    { id: "mariam", nom: "", email: "mariam@exemple.ci" },
  ]);
});

it("écrit « d' » devant une voyelle", () => {
  expect(["Mariam", "Awa", "Élise", "Yao"].map(aLaPlaceDe)).toEqual([
    "à la place de Mariam",
    "à la place d'Awa",
    "à la place d'Élise",
    "à la place de Yao",
  ]);
});

describe("les jours d'un remplacement", () => {
  it("compte le dernier jour, et n'en dit qu'un s'il n'y en a qu'un", () => {
    expect(raconterLesJours(SEMAINE)).toBe("du 03/01/2026 au 10/01/2026");
    const jour = { du: debutDuJour("2026-01-03"), jusqu_a: debutDuJour("2026-01-03", 1) };
    expect(raconterLesJours(jour)).toBe("le 03/01/2026");
  });

  it("donne l'heure s'il a été choisi dans un autre pays", () => {
    const decaler = (moment: string) => new Date(Date.parse(moment) + 3_600_000).toISOString();
    const ailleurs = { du: decaler(SEMAINE.du), jusqu_a: decaler(SEMAINE.jusqu_a) };
    expect(raconterLesJours(ailleurs)).toBe("du 03/01/2026 01:00 au 11/01/2026 01:00");
  });
});

describe("Remplacants", () => {
  it("ne montre rien à qui ne décide nulle part", async () => {
    essai.reponses[LIRE] = lus({ peut_decider: false });
    afficher();
    await screen.findByText("Page prête");
    await waitFor(() => {
      expect(envoyes(LIRE)).toHaveLength(1);
    });
    expect(screen.queryByText("Remplaçants")).toBeNull();
  });

  it("laisse choisir qui valide à sa place", async () => {
    essai.reponses[LIRE] = [lus(), lus({ elements: [SEMAINE] })];
    essai.reponses[CHOISIR] = json(SEMAINE);
    afficher();
    await screen.findByText("Remplaçants");
    await cliquer("Choisir un remplaçant");
    expect(screen.queryByLabelText("Personne absente")).toBeNull();
    await choisirLien("Qui valide à votre place", /Fatou/);
    remplir("Premier jour", "2026-01-03");
    remplir("Dernier jour", "2026-01-10");
    await cliquer("Enregistrer");
    expect(
      await screen.findByText("Enregistré : Fatou vous remplace, du 03/01/2026 au 10/01/2026."),
    ).toBeDefined();
    expect(envoyes(CHOISIR)).toEqual([
      { absent: null, remplacant: "fatou", du: SEMAINE.du, jusqu_a: SEMAINE.jusqu_a },
    ]);
  });

  it("montre un refus à côté de son champ", async () => {
    essai.reponses[LIRE] = lus();
    essai.reponses[CHOISIR] = refus(422, "Saisie refusée", {
      erreurs: [{ champ: "body.jusqu_a", message: "Un an au plus." }],
    });
    afficher();
    await screen.findByText("Remplaçants");
    await cliquer("Choisir un remplaçant");
    await choisirLien("Qui valide à votre place", /Fatou/);
    remplir("Premier jour", "2026-01-03");
    remplir("Dernier jour", "2028-01-10");
    await cliquer("Enregistrer");
    expect(await screen.findByText("Un an au plus.")).toBeDefined();
    expect(screen.getByRole("dialog")).toBeDefined();
  });

  it("arrête son remplacement, et non celui où l'on remplace", async () => {
    const autre: Remplacement = {
      ...SEMAINE,
      id: "r2",
      moi: "remplacant",
      absent: { id: "awa", nom: "Awa" },
      ne_voit_pas: ["Dépenses"],
      voit_son_equipe: ["Congés"],
    };
    essai.reponses[LIRE] = [lus({ elements: [SEMAINE, autre] }), lus({ elements: [autre] })];
    essai.reponses[`DELETE ${ADRESSE}/r1`] = () => new Response(null, { status: 204 });
    afficher();
    const liste = within(await screen.findByRole("list", { name: "Remplacements" }));
    expect(liste.getByText("Vous remplacez Awa, du 03/01/2026 au 10/01/2026")).toBeDefined();
    expect(liste.getByText(/n'y décidera pas, faute de pouvoir voir : Dépenses/)).toBeDefined();
    expect(liste.getByText(/n'y décidera que pour sa propre équipe : Congés/)).toBeDefined();
    const [bouton, ...reste] = liste.getAllByRole("button");
    expect(reste).toEqual([]);
    if (bouton) fireEvent.click(bouton);
    const fenetre = within(screen.getByRole("dialog", { name: "Arrêter ce remplacement ?" }));
    fireEvent.click(fenetre.getByRole("button", { name: "Arrêter" }));
    expect(await screen.findByText("Remplacement arrêté.")).toBeDefined();
    expect(screen.queryByText(/Fatou vous remplace/)).toBeNull();
  });

  it("fait remplacer une autre personne depuis la page des circuits", async () => {
    const autre: Remplacement = { ...SEMAINE, moi: "aucun" };
    essai.reponses[LIRE] = lus({ tous: true, elements: [autre] });
    essai.reponses[CHOISIR] = json(autre);
    afficher(true);
    expect(await screen.findByText(/Fatou remplace Mariam/)).toBeDefined();
    await cliquer("Choisir un remplaçant");
    await choisirLien("Personne absente", /mariam/);
    await choisirLien("Qui valide à sa place", /Fatou/);
    remplir("Premier jour", "2026-01-03");
    remplir("Dernier jour", "2026-01-10");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(CHOISIR)).toEqual([
        { absent: "mariam", remplacant: "fatou", du: SEMAINE.du, jusqu_a: SEMAINE.jusqu_a },
      ]);
    });
  });

  it("ne montre pas la carte des autres à qui ne règle pas tout", async () => {
    essai.reponses[LIRE] = lus({ elements: [SEMAINE] });
    afficher(true);
    await waitFor(() => {
      expect(envoyes(LIRE)).toHaveLength(1);
    });
    expect(screen.queryByText("Remplaçants")).toBeNull();
  });
});
