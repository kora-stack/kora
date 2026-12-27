import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { Connecte } from "@/components/connecte";
import { RechercheRapide } from "@/components/recherche-rapide";

import { cliquer, essai, json, plusTard, refus } from "./fausse-api";

const AWA = "0198c0de-0000-7000-8000-000000000001";
const PAGES = [
  { adresse: "/", titre: "Accueil" },
  { adresse: "/factures/", titre: "Factures" },
  { adresse: "/equipes/", titre: "Équipes" },
];

/**
 * Nomme la demande que la recherche envoie.
 *
 * @param mots - Ce qui est tapé.
 * @returns La demande.
 */
const demande = (mots: string) =>
  `GET /api/recherche-rapide?${new URLSearchParams({ recherche: mots }).toString()}`;

/**
 * Prépare ce que trouve le module « Clients ».
 *
 * @param noms - Noms des clients.
 * @param suite - Vrai s'il y en a d'autres.
 * @returns De quoi fabriquer la réponse.
 */
const clients = (noms: string[], suite = false) =>
  json({
    modules: [
      {
        titre: "Clients",
        adresse: "/clients/",
        suite,
        elements: noms.map((nom, rang) => ({
          id: AWA.replace(/1$/, String(rang + 1)),
          nom,
          detail: rang === 0 ? "Bouaké" : null,
        })),
      },
    ],
    cherches: ["Clients"],
    absents: [],
  });

/**
 * Prépare une recherche sans résultat.
 *
 * @param cherches - Modules où l'on a cherché.
 * @param absents - Modules qui n'ont pas pu répondre.
 * @returns De quoi fabriquer la réponse.
 */
const rien = (cherches: string[], absents: string[] = []) =>
  json({ modules: [], cherches, absents });

/** Affiche le bouton à une personne connectée. */
async function afficher() {
  render(
    <Connecte>
      <RechercheRapide pages={PAGES} />
    </Connecte>,
  );
  await screen.findByRole("button", { name: "Chercher" });
  // React écoute le clavier juste après avoir montré le bouton.
  await act(() => Promise.resolve());
}

/**
 * Appuie sur une touche dans le champ.
 *
 * @param key - La touche.
 * @returns Faux si la fenêtre s'en est servie.
 */
const appuyer = (key: string) => fireEvent.keyDown(screen.getByRole("combobox"), { key });

/**
 * Tape des mots.
 *
 * @param mots - Les mots.
 * @returns Vrai si le champ les a reçus.
 */
const taper = (mots: string) =>
  fireEvent.change(screen.getByRole("combobox"), { target: { value: mots } });

/**
 * Donne ce que la fenêtre dit de la recherche.
 *
 * @returns La phrase.
 */
const etat = () => within(screen.getByRole("dialog")).getByRole("status").textContent;

/**
 * Donne les lignes proposées.
 *
 * @returns Leurs textes.
 */
const lignes = () => screen.queryAllByRole("option").map((ligne) => ligne.textContent);

/**
 * Donne la ligne désignée par les flèches, après avoir vérifié que le champ la nomme aussi.
 *
 * @returns Son texte.
 */
function designee() {
  const ligne = screen.getByRole("option", { selected: true });
  expect(screen.getByRole("combobox").getAttribute("aria-activedescendant")).toBe(ligne.id);
  return ligne.textContent;
}

/** Adresses des liens suivis, sans la barre finale que Next n'ajoute qu'une fois le front compilé. */
let suivis: (string | undefined)[] = [];

beforeEach(() => {
  suivis = [];
  document.addEventListener(
    "click",
    (evenement) => {
      const lien = (evenement.target as HTMLElement).closest("a");
      if (!lien) return;
      evenement.preventDefault();
      suivis.push(lien.getAttribute("href")?.replace(/(.)\/(?=\?|$)/, "$1"));
    },
    { signal: fin.signal },
  );
  return () => {
    fin.abort();
    fin = new AbortController();
  };
});
let fin = new AbortController();

describe("la recherche rapide", () => {
  it("s'ouvre avec Ctrl+K ou ⌘K, et montre toutes les pages", async () => {
    await afficher();
    for (const touches of [{ ctrlKey: true }, { metaKey: true, key: "K" }]) {
      expect(fireEvent.keyDown(document.body, { key: "k", ...touches })).toBe(false);
      expect(lignes()).toEqual(["Accueil", "Factures", "Équipes"]);
      await cliquer("Fermer");
      expect(screen.queryByRole("dialog")).toBeNull();
    }
    // Ce ne sont pas ces touches-là.
    for (const autres of [{}, { ctrlKey: true, shiftKey: true }, { ctrlKey: true, altKey: true }])
      expect(fireEvent.keyDown(document.body, { key: "k", ...autres })).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("ne s'ouvre pas par-dessus une autre fenêtre", async () => {
    await afficher();
    const autre = document.body.appendChild(document.createElement("dialog"));
    autre.open = true;
    fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
    expect(screen.queryByRole("combobox")).toBeNull();
    autre.remove();
  });

  it("mène à une page en deux touches, sans attendre l'API", async () => {
    await afficher();
    await cliquer("Chercher");
    taper("EQ");
    expect(lignes()).toEqual(["Équipes"]);
    expect(designee()).toBe("Équipes");
    appuyer("Enter");
    expect(suivis).toEqual(["/equipes"]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("propose les pages, puis les éléments, et se parcourt avec les flèches", async () => {
    essai.reponses[demande("ac")] = clients(["Thérèse Accra", "Zacharie"], true);
    await afficher();
    await cliquer("Chercher");
    // Une lettre : l'API n'est pas dérangée.
    taper("a");
    taper(" ac ");
    expect(await screen.findByText("4 résultats.")).toBeDefined();
    expect(
      essai.recues.map(([recue]) => recue).filter((recue) => recue.includes("rapide")),
    ).toEqual([demande("ac")]);
    expect(lignes()).toEqual(["Accueil", "Factures", "Thérèse Accra Bouaké", "Zacharie"]);
    expect(screen.getByRole("group", { name: /^Clients\s*Les premiers$/ })).toBeDefined();
    appuyer("ArrowUp");
    expect(designee()).toBe("Zacharie");
    appuyer("ArrowDown");
    expect(designee()).toBe("Accueil");
    for (let pas = 0; pas < 2; pas++) appuyer("ArrowDown");
    expect(designee()).toBe("Thérèse Accra Bouaké");
    appuyer("Enter");
    // Le nom n'est pas dans l'adresse : il resterait dans l'historique.
    expect(suivis).toEqual([`/clients?voir=${AWA}`]);
  });

  it("s'ouvre aussi d'un doigt", async () => {
    essai.reponses[demande("the")] = clients(["Thérèse"]);
    await afficher();
    await cliquer("Chercher");
    taper("the");
    fireEvent.click(await screen.findByRole("option", { name: /Thérèse/ }));
    expect(suivis).toEqual([`/clients?voir=${AWA}`]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("n'ouvre pas un élément que la suite de la frappe va remplacer", async () => {
    const suite = plusTard(clients(["Koffi"]));
    essai.reponses[demande("ko")] = clients(["Konan"]);
    essai.reponses[demande("kof")] = suite.reponse;
    await afficher();
    await cliquer("Chercher");
    taper("ko");
    expect(await screen.findByText("1 résultat.")).toBeDefined();
    taper("kof");
    expect(etat()).toBe("Recherche…");
    expect(lignes()).toEqual(["Konan Bouaké"]);
    // Une flèche désigne une ligne qui va partir.
    appuyer("ArrowDown");
    await waitFor(() => {
      expect(essai.recues.at(-1)?.[0]).toBe(demande("kof"));
    });
    await suite.arriver();
    expect(designee()).toBe("Koffi Bouaké");
    expect(suivis).toEqual([]);
    appuyer("Enter");
    expect(suivis).toHaveLength(1);
  });

  it("retient Entrée tapée avant la réponse, et ne fait alors pas attendre", async () => {
    const suite = plusTard(clients(["Awa Koné"]));
    essai.reponses[demande("kone")] = suite.reponse;
    await afficher();
    await cliquer("Chercher");
    taper("kone");
    appuyer("Enter");
    // Partie tout de suite, et une seule fois malgré l'attente prévue.
    expect(essai.recues.at(-1)?.[0]).toBe(demande("kone"));
    appuyer("Enter");
    expect(suivis).toEqual([]);
    await suite.arriver();
    expect(suivis).toEqual([`/clients?voir=${AWA}`]);
    expect(essai.recues.filter(([recue]) => recue === demande("kone"))).toHaveLength(1);
  });

  it("oublie Entrée si la personne continue de taper", async () => {
    const suite = plusTard(clients(["Awa Koné"]));
    essai.reponses[demande("kone")] = clients(["Awa Koné"]);
    essai.reponses[demande("koné awa")] = suite.reponse;
    await afficher();
    await cliquer("Chercher");
    taper("kone");
    appuyer("Enter");
    taper("koné awa");
    await waitFor(() => {
      expect(essai.recues.at(-1)?.[0]).toBe(demande("koné awa"));
    });
    await suite.arriver();
    expect(etat()).toBe("1 résultat.");
    expect(suivis).toEqual([]);
  });

  it("dit où elle a cherché, et ce qui n'a pas répondu", async () => {
    essai.reponses[demande("zz")] = [
      rien(["Clients", "Factures"], ["Visites"]),
      rien([]),
      rien(["A", "B", "C", "D", "E", "F", "G"]),
    ];
    await afficher();
    await cliquer("Chercher");
    for (const attendu of [
      "Rien ne correspond dans : Clients, Factures. Pas de réponse de : Visites.",
      "Rien ne correspond dans les pages. Une fiche se cherche dans la page de son module.",
      "Rien ne correspond dans les 7 modules où l'on cherche ici.",
    ]) {
      taper("z");
      expect(etat()).toBe("Tapez encore une lettre.");
      taper("zz");
      expect(await screen.findByText(attendu)).toBeDefined();
    }
  });

  it("dit qu'il n'y a rien, ou ce qui ne va pas, et garde les pages", async () => {
    essai.reponses[demande("zz")] = rien(["Clients"]);
    essai.reponses[demande("fact")] = refus(503, "La base est arrêtée.");
    await afficher();
    await cliquer("Chercher");
    taper("zz");
    expect(await screen.findByText("Rien ne correspond dans : Clients.")).toBeDefined();
    appuyer("ArrowDown");
    appuyer("Enter");
    expect(suivis).toEqual([]);
    taper("fact");
    expect(await screen.findByText("La base est arrêtée.")).toBeDefined();
    expect(lignes()).toEqual(["Factures"]);
    appuyer("Enter");
    expect(suivis).toEqual(["/factures"]);
  });
});
