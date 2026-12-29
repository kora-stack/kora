import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { MonCompte } from "@/components/compte/mon-compte";
import { Connecte } from "@/components/connecte";
import { Connexion } from "@/components/connexion";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";

import {
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  PERSONNE,
  refus,
  remplir,
  vide,
  visiter,
} from "./fausse-api";

const EN_SECOURS = { ...CONNECTEE, compte: { ...COMPTE, codes_restants: null }, secours: true };
const ARRETEE = refus(503, "Rien ne peut être enregistré pour l'instant.", {
  type: "kora:secours",
});
const BANDEAU = /Votre session reste ouverte, mais rien ne peut être enregistré/;

/** Laisse passer le temps entre deux questions à l'API. */
async function patienter() {
  await act(() => vi.advanceTimersByTimeAsync(15_000));
}

/**
 * Page d'exemple, avec un formulaire.
 *
 * @returns La page.
 */
function Page() {
  return (
    <Connecte>
      <BarreDuCompte />
      <Formulaire
        bouton="Enregistrer"
        envoyer={async ({ titre }) => {
          await envoyer("POST", "/api/notes", { titre });
        }}
      >
        <Champ nom="titre" libelle="Titre" />
      </Formulaire>
    </Connecte>
  );
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["setInterval", "clearInterval"] });
  return () => {
    vi.useRealTimers();
  };
});

describe("Pendant une panne de la base", () => {
  it("le bandeau paraît au premier refus, garde la saisie, et part seul", async () => {
    essai.reponses["GET /api/session"] = [json(CONNECTEE), json(EN_SECOURS), json(CONNECTEE)];
    essai.reponses["POST /api/notes"] = [ARRETEE, vide];
    render(<Page />);
    await screen.findByRole("link", { name: "Awa" });
    expect(screen.queryByText(BANDEAU)).toBeNull();

    remplir("Titre", "Réunion de mardi");
    await cliquer("Enregistrer");
    expect((await screen.findByText(BANDEAU)).getAttribute("role")).toBe("alert");
    expect(screen.getByText(/pour l'instant/)).toBeDefined();
    const champ = screen.getByLabelText("Titre");
    expect((champ as HTMLInputElement).value).toBe("Réunion de mardi");

    await patienter();
    expect(screen.queryByText(BANDEAU)).toBeNull();
    // Le même champ, pas un autre rempli pareil : le curseur n'a pas bougé non plus.
    expect(screen.getByLabelText("Titre")).toBe(champ);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(essai.recues.at(-1)).toEqual(["POST /api/notes", { titre: "Réunion de mardi" }]);
    });
    // Base revenue : la page n'interroge plus l'API pour rien.
    const demandes = essai.recues.length;
    await patienter();
    expect(essai.recues.length).toBe(demandes);
  });

  it("une API muette un instant n'efface ni la page ni le bandeau", async () => {
    essai.reponses["GET /api/session"] = [json(EN_SECOURS), refus(503, "Rien."), json(CONNECTEE)];
    render(<Page />);
    const bandeau = await screen.findByText(BANDEAU);
    await patienter();
    // Le même élément : un lecteur d'écran ne le relit pas.
    expect(screen.getByText(BANDEAU)).toBe(bandeau);
    expect(screen.queryByText("Rien.")).toBeNull();
    await patienter();
    expect(screen.queryByText(BANDEAU)).toBeNull();
  });

  it("une session finie mène à la connexion", async () => {
    essai.reponses["GET /api/session"] = [json(EN_SECOURS), json({ ...PERSONNE, secours: true })];
    render(<Page />);
    await screen.findByText(BANDEAU);
    await patienter();
    expect(essai.departs).toEqual(["/connexion/"]);
  });

  it("« Mon compte » ne montre que ce que la copie connaît, puis tout", async () => {
    visiter("/compte/");
    essai.reponses["GET /api/session"] = [json(EN_SECOURS), json(CONNECTEE)];
    render(
      <Connecte>
        <MonCompte />
      </Connecte>,
    );
    expect(await screen.findByText(/awa@exemple\.ci, Membre/)).toBeDefined();
    expect(screen.queryByRole("heading", { name: "Double authentification" })).toBeNull();
    await patienter();
    expect(await screen.findByRole("heading", { name: "Double authentification" })).toBeDefined();
    expect(screen.queryByText(/reviendra avec la base/)).toBeNull();
    // Les clés d'accès et les navigateurs viennent de la base : demandés à son retour seulement.
    // Celle des remplaçants aussi, si un module du projet suit un circuit de validation.
    const demandes = essai.recues.map(([demande]) => demande);
    expect(demandes.filter((demande) => !demande.includes("/validation/"))).toEqual([
      "GET /api/session",
      "GET /api/session",
      "GET /api/compte/cles",
      "GET /api/compte/sessions",
    ]);
    expect(demandes.lastIndexOf("GET /api/session")).toBe(1);
  });

  it("la page de connexion le dit, sans effacer la saisie", async () => {
    visiter("/connexion/");
    essai.reponses["GET /api/session"] = [json({ ...PERSONNE, secours: true }), json(PERSONNE)];
    render(<Connexion />);
    expect(await screen.findByText(/dès son retour/)).toBeDefined();
    remplir("Adresse e-mail", "awa@exemple.ci");
    await patienter();
    expect(screen.queryByText(/dès son retour/)).toBeNull();
    const email = screen.getByLabelText("Adresse e-mail");
    expect((email as HTMLInputElement).value).toBe("awa@exemple.ci");
  });

  it("le code du téléphone peut être redonné au retour de la base", async () => {
    visiter("/connexion/");
    essai.reponses["GET /api/session"] = json({ manque: "code", compte: null, secours: false });
    essai.reponses["POST /api/session/code"] = [ARRETEE, json(CONNECTEE)];
    render(<Connexion />);
    await screen.findByLabelText("Code du téléphone");
    remplir("Code du téléphone", "123456");
    await cliquer("Continuer");
    expect((await screen.findByRole("alert")).textContent).toMatch("pour l'instant");
    await cliquer("Continuer");
    await waitFor(() => {
      expect(essai.departs).toEqual(["/"]);
    });
  });
});
