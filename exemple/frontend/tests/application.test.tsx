import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Application } from "@/components/application";
import { RELECTURE } from "@/components/bandeau-de-secours";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { Connecte } from "@/components/connecte";
import type { MonIdentite } from "@/contrats/installable";

import { COMPTE, essai, json, refus, TELEPHONE, visiter } from "./fausse-api";

const ICONE = "/api/installable/icone";
const DEPART: MonIdentite = {
  nom: "Salon Awa",
  image: "/api/installable/icones/grande?v=1",
  change_le: null,
};
const MISE: MonIdentite = {
  ...DEPART,
  image: "/api/installable/icones/grande?v=2",
  change_le: "2020-03-05T10:00:00Z",
};

/**
 * Affiche la page à une personne connectée.
 *
 * @param identite - L'icône de départ.
 * @param droits - Les droits de la personne.
 * @param installable - Faux si le développeur a éteint la fonction.
 */
async function afficher(identite = DEPART, droits = ["installable.regler"], installable = true) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours: false,
    compte: { ...COMPTE, droits },
    telephone: { ...TELEPHONE, installable },
  });
  essai.reponses[`GET ${ICONE}`] = json(identite);
  visiter("/application/");
  render(
    <Connecte>
      <BarreDuCompte />
      <Application />
    </Connecte>,
  );
  await screen.findByRole("button", { name: "Se déconnecter" });
}

/**
 * Choisit une image.
 *
 * @param nom - Nom du fichier.
 */
function choisir(nom: string) {
  fireEvent.change(screen.getByLabelText("Image de l'icône"), {
    target: { files: [new File(["points"], nom)] },
  });
}

afterEach(() => {
  vi.useRealTimers();
});

describe("la page « Application »", () => {
  it("change l'icône, et montre la nouvelle", async () => {
    await afficher();
    expect(await screen.findByText("L'icône fournie avec l'application.")).toBeDefined();
    expect(screen.queryByRole("button", { name: /^Revenir/ })).toBeNull();
    essai.reponses[`POST ${ICONE}`] = json(MISE);

    choisir("logo.png");

    expect(await screen.findByText("L'icône est changée.")).toBeDefined();
    expect(screen.getByAltText("Icône de Salon Awa").getAttribute("src")).toBe(MISE.image);
    expect(screen.getByText(/^Votre icône, mise le 5 mars 2020/)).toBeDefined();
    expect(essai.recues).toContainEqual([`POST ${ICONE}`, "logo.png"]);
  });

  it("dit pourquoi une image est refusée, et garde l'ancienne", async () => {
    await afficher(MISE);
    await screen.findByText(/^Votre icône/);
    essai.reponses[`POST ${ICONE}`] = refus(415, "Cette image est trop petite.");

    choisir("petite.png");

    expect((await screen.findByRole("alert")).textContent).toBe("Cette image est trop petite.");
    expect(screen.getByAltText("Icône de Salon Awa").getAttribute("src")).toBe(MISE.image);
  });

  it("revient à celle de l'application, après confirmation", async () => {
    await afficher(MISE);
    await screen.findByText(/^Votre icône/);
    essai.reponses[`POST ${ICONE}`] = refus(415, "Un SVG n'est pas accepté.");
    choisir("logo.svg");
    await screen.findByRole("alert");
    fireEvent.click(
      await screen.findByRole("button", { name: "Revenir à celle de l'application" }),
    );
    essai.reponses[`DELETE ${ICONE}`] = json(DEPART);
    fireEvent.click(screen.getByRole("button", { name: "Revenir" }));

    expect(await screen.findByText("L'icône de l'application est revenue.")).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("L'icône fournie avec l'application.")).toBeDefined();
    // L'ancien refus ne reste pas à côté, et le clavier a une place : le bouton est parti.
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() => {
      expect(document.activeElement?.textContent).toBe("L'icône de l'application est revenue.");
    });
  });

  it("dit la panne du serveur, et revient avec la base", async () => {
    essai.reponses[`GET ${ICONE}`] = refus(503, "La base est arrêtée.");
    const session = {
      manque: "rien",
      secours: false,
      compte: { ...COMPTE, droits: ["installable.regler"] },
      telephone: TELEPHONE,
    };
    essai.reponses["GET /api/session"] = [json({ ...session, secours: true }), json(session)];
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["setInterval", "clearInterval"] });
    render(
      <Connecte>
        <Application />
      </Connecte>,
    );
    expect(await screen.findByText("La base est arrêtée.")).toBeDefined();
    essai.reponses[`GET ${ICONE}`] = json(MISE);
    await act(() => vi.advanceTimersByTimeAsync(RELECTURE));
    expect(await screen.findByText(/^Votre icône/)).toBeDefined();
    expect(screen.queryByText("La base est arrêtée.")).toBeNull();
  });

  it("est au menu de qui en a le droit, si l'application s'installe", async () => {
    await afficher();
    expect(screen.getByRole("link", { name: "Application" })).toBeDefined();
  });

  it("n'est au menu de personne quand la fonction est éteinte", async () => {
    await afficher(DEPART, ["installable.regler"], false);
    expect(screen.queryByRole("link", { name: "Application" })).toBeNull();
    expect(screen.getByRole("note").textContent).toContain("ne s'installe pas");
    expect(essai.recues.map(([demande]) => demande)).not.toContain(`GET ${ICONE}`);
  });
});
