import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Connecte, usePersonne } from "@/components/connecte";
import { SessionPartagee } from "@/components/session-partagee";
import { DROITS_CHANGES } from "@/lib/api";

import { COMPTE, CONNECTEE, essai, json, PERSONNE, plusTard, refus, visiter } from "./fausse-api";

/** La même personne, à qui un administrateur vient de donner un autre rôle. */
const PROMUE = { ...CONNECTEE, compte: { ...COMPTE, roles: ["Chef"] } };

/**
 * Montre le rôle de la personne, comme le fait une page.
 *
 * @returns Le rôle.
 */
function Role() {
  return <p>Rôle : {usePersonne().compte.roles}</p>;
}

/**
 * Application réduite à une page, qui change quand son nom change.
 *
 * @param props - Propriétés du composant.
 * @param props.page - Nom de la page.
 * @returns L'application.
 */
function Application({ page }: { page: string }) {
  return (
    <SessionPartagee>
      <Connecte key={page}>
        <h1>{page}</h1>
        <Role />
      </Connecte>
    </SessionPartagee>
  );
}

/**
 * Ouvre l'application sur une première page, puis passe à la suivante.
 *
 * @returns De quoi changer encore de page.
 */
async function changerDePage() {
  const { rerender } = render(<Application page="Factures" />);
  await screen.findByText("Rôle : Membre");
  rerender(<Application page="Clients" />);
  return rerender;
}

beforeEach(() => {
  visiter("/factures/");
});

describe("D'une page à l'autre", () => {
  it("la suivante paraît tout de suite, et la session est relue derrière", async () => {
    const relecture = plusTard(json(PROMUE));
    essai.reponses["GET /api/session"] = [json(CONNECTEE), relecture.reponse];
    await changerDePage();

    // Aucune attente entre les deux : la réponse n'est pas encore arrivée.
    expect(screen.getByRole("heading").textContent).toBe("Clients");
    expect(screen.queryByText("Chargement…")).toBeNull();
    expect(screen.getByText("Rôle : Membre")).toBeDefined();

    await relecture.arriver();
    expect(screen.getByText("Rôle : Chef")).toBeDefined();
    expect(essai.recues).toHaveLength(2);
  });

  it("une session fermée ailleurs mène à la connexion", async () => {
    const relecture = plusTard(json(PERSONNE));
    essai.reponses["GET /api/session"] = [json(CONNECTEE), relecture.reponse];
    await changerDePage();
    await relecture.arriver();
    expect(essai.departs).toEqual(["/connexion/?retour=%2Ffactures%2F"]);
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("une protection devenue obligatoire mène à « Mon compte »", async () => {
    const relecture = plusTard(json({ ...CONNECTEE, manque: "protection" }));
    essai.reponses["GET /api/session"] = [json(CONNECTEE), relecture.reponse];
    await changerDePage();
    await relecture.arriver();
    expect(essai.departs).toEqual(["/compte/"]);
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("une API muette ne cache pas la page déjà là", async () => {
    const relecture = plusTard(refus(503, "Ne répond pas."));
    essai.reponses["GET /api/session"] = [json(CONNECTEE), relecture.reponse];
    await changerDePage();
    await relecture.arriver();
    expect(screen.getByRole("heading").textContent).toBe("Clients");
    expect(screen.queryByText("Ne répond pas.")).toBeNull();
  });

  it("la réponse de la page quittée n'efface pas une plus récente", async () => {
    const [ancienne, recente] = [plusTard(json(CONNECTEE)), plusTard(json(PROMUE))];
    essai.reponses["GET /api/session"] = [json(CONNECTEE), ancienne.reponse, recente.reponse];
    const rerender = await changerDePage();
    rerender(<Application page="Stocks" />);
    await recente.arriver();
    await ancienne.arriver();
    expect(screen.getByText("Rôle : Chef")).toBeDefined();
  });
});

it("dans une même page aussi, une réponse en retard est ignorée", async () => {
  const [ancienne, recente] = [plusTard(json(CONNECTEE)), plusTard(json(PROMUE))];
  essai.reponses["GET /api/session"] = [json(CONNECTEE), ancienne.reponse, recente.reponse];
  render(<Application page="Factures" />);
  await screen.findByText("Rôle : Membre");
  act(() => {
    window.dispatchEvent(new Event(DROITS_CHANGES));
    window.dispatchEvent(new Event(DROITS_CHANGES));
  });
  await recente.arriver();
  await ancienne.arriver();
  expect(screen.getByText("Rôle : Chef")).toBeDefined();
});
