import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Arbre, ListeOuArbre } from "@/components/arbre";
import { Connecte } from "@/components/connecte";
import type { Branche } from "@/contrats/commun";

import { cliquer, essai, json, plusTard, refus } from "./fausse-api";

const HAUT = "GET /api/salaries/arbre?page=1";
const SOUS_KOFFI = "GET /api/salaries/arbre?page=1&sous=koffi";

/**
 * Prépare un élément de l'arbre.
 *
 * @param nom - Son nom, qui sert aussi d'identifiant en minuscules.
 * @param dependants - Combien d'autres en dépendent.
 * @returns L'élément.
 */
const une = (nom: string, dependants = 0): Branche => ({
  id: nom.toLowerCase(),
  nom,
  dependants,
});

/**
 * Prépare une page d'un étage.
 *
 * @param elements - Ses éléments.
 * @param total - Nombre d'éléments de l'étage, toutes pages comprises.
 * @param pages - Nombre de pages.
 * @returns De quoi fabriquer la réponse.
 */
const etage = (elements: Branche[], total = elements.length, pages = total && 1) =>
  json({ total, pages, elements });

/** Affiche l'arbre des salariés à une personne connectée. */
function afficher() {
  render(
    <Connecte>
      <Arbre api="/api/salaries" page="/salaries/" titre="Salariés" vide="Aucun salarié." />
    </Connecte>,
  );
}

/**
 * Lit les noms d'un étage, sans ceux des étages ouverts dessous.
 *
 * @param nom - Nom de l'étage pour un lecteur d'écran.
 * @returns Les noms, dans l'ordre.
 */
const noms = (nom: string) =>
  [...screen.getByRole("list", { name: nom }).children].map(
    (ligne) => ligne.querySelector("a")?.textContent,
  );

/**
 * Appuie sur un bouton au clavier : le curseur y est, comme avec la touche Entrée.
 *
 * @param nom - Son nom.
 */
async function suivre(nom: string) {
  (await screen.findByRole("button", { name: nom })).focus();
  await cliquer(nom);
}

/**
 * Note où est le curseur à l'instant où un nom paraît, avant tout ce que la page ferait ensuite.
 *
 * Un `findByText` peut rendre la main à cet instant : ce que la page fait un peu après n'y est pas
 * encore, et seulement quand la machine est chargée.
 *
 * @param nom - Le nom attendu.
 * @returns De quoi arrêter, et lire le texte de ce qui avait alors le curseur.
 */
function guetterLeCurseur(nom: string) {
  const vus: (string | null | undefined)[] = [];
  const guetteur = new MutationObserver(() => {
    if (screen.queryByText(nom)) vus.push(document.activeElement?.textContent);
  });
  guetteur.observe(document.body, { childList: true, subtree: true });
  return () => {
    guetteur.disconnect();
    return vus[0];
  };
}

beforeEach(() => {
  history.replaceState(null, "");
  essai.reponses[HAUT] = etage([une("Awa"), une("Koffi", 2)]);
  essai.reponses[SOUS_KOFFI] = etage([une("Mariam", 1), une("Yao")]);
});

describe("Arbre", () => {
  it("demande un étage seulement quand on l'ouvre", async () => {
    afficher();
    await screen.findByText("Koffi");
    expect(noms("Arbre : Salariés")).toEqual(["Awa", "Koffi"]);
    expect(essai.recues.filter(([demande]) => demande.includes("arbre"))).toHaveLength(1);
    // Personne ne dépend d'Awa : elle n'a rien à ouvrir.
    expect(screen.getAllByRole("button")).toHaveLength(1);

    const bouton = screen.getByRole("button", { name: "Ce qui dépend de « Koffi »" });
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    await cliquer("Ce qui dépend de « Koffi »");
    await screen.findByText("Mariam");
    expect(bouton.getAttribute("aria-expanded")).toBe("true");
    expect(noms("Dépendent de « Koffi »")).toEqual(["Mariam", "Yao"]);

    await cliquer("Ce qui dépend de « Koffi »");
    expect(screen.queryByText("Mariam")).toBeNull();
    // Rouvert, il est relu : quelqu'un a pu changer de responsable.
    essai.reponses[SOUS_KOFFI] = etage([une("Yao")]);
    await cliquer("Ce qui dépend de « Koffi »");
    await screen.findByText("Yao");
    expect(noms("Dépendent de « Koffi »")).toEqual(["Yao"]);
  });

  it("mène à la fiche, et dit combien d'éléments en dépendent", async () => {
    afficher();
    const lien = await screen.findByRole("link", { name: "Koffi" });
    expect(lien.getAttribute("href")).toMatch(/^\/salaries\/?\?voir=koffi$/);
    const ligne = lien.closest("li");
    expect(ligne && within(ligne).getByText("2").textContent).toBe("2 en dépendent");
  });

  it("lit un grand étage page par page, et y place le curseur", async () => {
    essai.reponses[HAUT] = etage([une("Awa"), une("Koffi")], 3, 2);
    // Un salarié ajouté entre les deux lectures a décalé la page : Koffi y revient.
    essai.reponses["GET /api/salaries/arbre?page=2"] = etage([une("Koffi"), une("Yao")], 4, 2);
    afficher();
    await suivre("Voir la suite (2 sur 3)");
    await screen.findByText("Yao");
    expect(noms("Arbre : Salariés")).toEqual(["Awa", "Koffi", "Yao"]);
    expect(screen.queryByRole("button", { name: /^Voir la suite/ })).toBeNull();
    expect(document.activeElement?.textContent).toBe("Yao");
  });

  it("montre aussi celui qu'une suppression a fait changer de page", async () => {
    const page2 = "GET /api/salaries/arbre?page=2";
    essai.reponses[HAUT] = [
      etage([une("Awa"), une("Issa")], 5, 3),
      // Awa est supprimée : Koffi passe en page 1, déjà lue.
      etage([une("Issa"), une("Koffi")], 4, 2),
    ];
    essai.reponses[page2] = etage([une("Mariam"), une("Yao")], 4, 2);
    afficher();
    await suivre("Voir la suite (2 sur 5)");
    await screen.findByText("Yao");
    expect(noms("Arbre : Salariés")).toEqual(["Issa", "Koffi", "Mariam", "Yao"]);
    expect(document.activeElement?.textContent).toBe("Koffi");
  });

  it("place le curseur en même temps que les noms, et pas un instant après", async () => {
    essai.reponses[HAUT] = etage([une("Awa"), une("Koffi")], 3, 2);
    essai.reponses["GET /api/salaries/arbre?page=2"] = etage([une("Yao")], 3, 2);
    afficher();
    await screen.findByText("Koffi");
    const curseur = guetterLeCurseur("Yao");
    await suivre("Voir la suite (2 sur 3)");
    await screen.findByText("Yao");
    expect(curseur()).toBe("Yao");

    screen.getByText("Yao").addEventListener("click", (clic) => {
      clic.preventDefault();
    });
    screen.getByText("Yao").click();
    cleanup();
    // De retour de la fiche, pareil.
    const retour = guetterLeCurseur("Yao");
    afficher();
    await screen.findByText("Yao");
    expect(retour()).toBe("Yao");
  });

  it("laisse le curseur du clavier à qui est parti ailleurs", async () => {
    const { reponse, arriver } = plusTard(etage([une("Yao")], 3, 2));
    essai.reponses[HAUT] = etage([une("Awa"), une("Koffi")], 3, 2);
    essai.reponses["GET /api/salaries/arbre?page=2"] = reponse;
    afficher();
    await suivre("Voir la suite (2 sur 3)");
    // Le bouton reste pendant la lecture, sans rien demander de plus.
    const bouton = screen.getByRole("button", { name: /^Voir la suite/ });
    expect(bouton.getAttribute("aria-disabled")).toBe("true");
    expect(document.activeElement).toBe(bouton);
    screen.getByRole("link", { name: "Awa" }).focus();
    await arriver();
    await screen.findByText("Yao");
    expect(document.activeElement?.textContent).toBe("Awa");
  });

  it("ne dit pas vide un étage dont la suite a disparu, et place le curseur", async () => {
    essai.reponses[HAUT] = etage([une("Awa"), une("Koffi")], 3, 2);
    essai.reponses["GET /api/salaries/arbre?page=2"] = etage([], 0);
    afficher();
    await suivre("Voir la suite (2 sur 3)");
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /^Voir la suite/ })).toBeNull();
    });
    expect(screen.queryByText("Aucun salarié.")).toBeNull();
    expect(document.activeElement?.textContent).toBe("Koffi");
  });

  it("met à jour le nombre avec l'étage, et se referme encore quand il est vide", async () => {
    essai.reponses[SOUS_KOFFI] = etage([]);
    afficher();
    await screen.findByText("Koffi");
    await cliquer("Ce qui dépend de « Koffi »");
    await screen.findByText("Plus rien n'en dépend.");
    expect(screen.queryByText("2")).toBeNull();
    await cliquer("Ce qui dépend de « Koffi »");
    expect(screen.queryByText("Plus rien n'en dépend.")).toBeNull();
  });

  it("rouvre au retour ce qui était ouvert, et y place le curseur", async () => {
    // Ce que le routeur de Next range là ne doit pas se perdre.
    history.replaceState({ routeur: "Next" }, "");
    const suite = "GET /api/salaries/arbre?page=2&sous=koffi";
    essai.reponses[SOUS_KOFFI] = etage([une("Mariam", 1)], 2, 2);
    essai.reponses[suite] = etage([une("Yao")], 2, 2);
    essai.reponses["GET /api/salaries/arbre?page=1&sous=mariam"] = etage([une("Issa")]);
    afficher();
    await screen.findByText("Koffi");
    await cliquer("Ce qui dépend de « Koffi »");
    await suivre("Voir la suite (1 sur 2)");
    await screen.findByText("Yao");
    await cliquer("Ce qui dépend de « Mariam »");
    const fiche = await screen.findByRole("link", { name: "Issa" });
    fiche.addEventListener("click", (clic) => {
      clic.preventDefault();
    });
    fiche.click();
    expect(JSON.stringify(history.state)).not.toContain("Issa");
    expect(history.state).toMatchObject({ routeur: "Next" });
    cleanup();

    afficher();
    const revenue = await screen.findByRole("link", { name: "Issa" });
    expect(noms("Dépendent de « Koffi »")).toEqual(["Mariam", "Yao"]);
    expect(document.activeElement).toBe(revenue);
    // Refermé, il le reste à la visite d'après.
    await cliquer("Ce qui dépend de « Koffi »");
    cleanup();
    afficher();
    await screen.findByText("Koffi");
    expect(screen.queryByText("Mariam")).toBeNull();
  });

  it("dit le chargement, et ce qu'il n'a pas à montrer", async () => {
    const { reponse, arriver } = plusTard(etage([]));
    essai.reponses[HAUT] = reponse;
    afficher();
    expect(await screen.findByText("Chargement…")).toBeDefined();
    await arriver();
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toBe("Aucun salarié.");
    });
  });

  it("dit une panne à l'étage où elle arrive, et le redemande", async () => {
    essai.reponses[SOUS_KOFFI] = [
      refus(503, "La base ne répond pas."),
      etage([une("Mariam"), une("Yao")]),
    ];
    afficher();
    await screen.findByText("Koffi");
    await cliquer("Ce qui dépend de « Koffi »");
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    expect(noms("Arbre : Salariés")).toEqual(["Awa", "Koffi"]);
    await cliquer("Réessayer");
    await screen.findByText("Mariam");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("dit de qui dépend un étage trop profond pour être décalé", async () => {
    const suite = ["A", "B", "C", "D", "E", "F"];
    essai.reponses[HAUT] = etage([une("A", 1)]);
    for (const [rang, nom] of suite.slice(1).entries()) {
      const dessus = suite[rang]?.toLowerCase() ?? "";
      essai.reponses[`GET /api/salaries/arbre?page=1&sous=${dessus}`] = etage([
        une(nom, nom === "F" ? 0 : 1),
      ]);
    }
    afficher();
    for (const nom of suite.slice(0, -1)) {
      await screen.findByText(nom);
      await cliquer(`Ce qui dépend de « ${nom} »`);
    }
    await screen.findByText("F");
    expect(screen.queryByText("Dépendent de « D » :")).toBeNull();
    expect(screen.getByText("Dépendent de « E » :")).toBeDefined();
  });
});

describe("ListeOuArbre", () => {
  it("mène à l'autre vue, et marque celle qui est ouverte", () => {
    render(<ListeOuArbre page="/salaries/" vue="arbre" />);
    const choix = within(screen.getByRole("navigation", { name: "Affichage" }));
    expect(
      choix
        .getAllByRole("link")
        .map((lien) => [
          lien.textContent,
          lien.getAttribute("href")?.replace(/\/?$/, "/"),
          lien.getAttribute("aria-current"),
        ]),
    ).toEqual([
      ["Liste", "/salaries/", null],
      ["Arbre", "/salaries/arbre/", "page"],
    ]);
  });
});
