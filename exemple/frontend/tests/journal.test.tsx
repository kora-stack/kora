import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Connecte } from "@/components/connecte";
import { Journal } from "@/components/journal/journal";
import { TABLES } from "@/components/journal/tables";
import type { LigneDuJournal, PageDuJournal } from "@/contrats/journal";
import { detailler, raconter, type TableDuJournal } from "@/lib/journal";

import {
  choisirLien,
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  plusTard,
  proposer,
  refus,
  remplir,
  visiter,
} from "./fausse-api";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(location.search),
}));

const TOUT = "GET /api/journal";

/** Connexion d'Awa, à compléter par ce que le test montre. */
const LIGNE: LigneDuJournal = {
  id: "un",
  le: "2026-12-26T10:00:00Z",
  auteur: "Awa",
  soi: false,
  source: "comptes",
  element: "koffi",
  nom: "Koffi",
  fiche: null,
  source_de_la_fiche: null,
  geste: "modifie",
  fait: null,
  avant: {},
  apres: {},
  caches: [],
  noms: {},
};

/** Identifiant d'un client. */
const C1 = "01a2b2f8-71fb-75ff-860f-b521e43574f5";

/** Table d'essai, avec un champ de chaque genre. */
const FACTURES: TableDuJournal = {
  table: "factures",
  titre: "Factures",
  champs: {
    numero: ["Numéro", "texte"],
    client: ["Client", "lien"],
    statut: ["Statut", { envoyee: "Envoyée" }],
    montant: ["Montant", "argent"],
    nombre: ["Nombre", "entier"],
    poids: ["Poids (kg)", "nombre"],
    jour: ["Jour", "date"],
    ouvre: ["Ouvre à", "heure"],
    seance: ["Séance", "date-heure"],
    vue: ["Vue le", "moment"],
    payee: ["Payée", "oui-non"],
    moyens: ["Moyens", { carte: "Carte", especes: "Espèces" }],
    technique: null,
  },
};

/**
 * Prépare une page du journal.
 *
 * @param lignes - Ses lignes, chacune par ce qui la distingue.
 * @param suite - De quoi demander la suite.
 * @returns De quoi fabriquer la réponse.
 */
const page = (lignes: Partial<LigneDuJournal>[], suite: string | null = null) =>
  json({
    elements: lignes.map((ligne, rang) => ({ ...LIGNE, id: String(rang), ...ligne })),
    suite,
  } satisfies PageDuJournal);

/**
 * Trouve l'état de la page, tel qu'un lecteur d'écran l'annonce. Le champ « Personne » a le sien, avant.
 *
 * @returns Le paragraphe.
 */
const etat = () => screen.getAllByRole("status").at(-1);

/** Affiche la page, puis attend qu'elle ait lu le journal. */
async function ouvrir() {
  render(
    <Connecte>
      <Journal />
    </Connecte>,
  );
  await waitFor(() => {
    expect(etat()?.textContent).not.toBe("Chargement…");
  });
}

/**
 * Donne les demandes faites au journal.
 *
 * @returns Leurs adresses, dans l'ordre.
 */
const demandes = () =>
  essai.recues.map(([demande]) => demande).filter((demande) => /journal(\?|$)/.test(demande));

describe("raconter", () => {
  it.each([
    [{}, "Awa a modifié « Koffi »"],
    [{ geste: "ajoute" }, "Awa a ajouté « Koffi »"],
    [{ geste: "supprime" }, "Awa a supprimé « Koffi »"],
    [{ geste: "remis" }, "Awa a remis « Koffi »"],
    [{ geste: "efface", auteur: null }, "L'application a effacé pour de bon « Koffi »"],
    [{ geste: "efface", nom: null }, "Awa a effacé pour de bon un élément sans nom"],
    [{ geste: "ajoute", nom: "Voir", fiche: "Caisse" }, "Awa a ajouté « Voir » dans « Caisse »"],
    [{ soi: true, nom: "Awa" }, "Awa a modifié son propre compte"],
    [{ geste: "fait", fait: "Connexion", soi: true, nom: "Awa" }, "Awa : Connexion"],
    [{ geste: "fait", fait: "Lien créé", nom: null }, "Awa, un élément sans nom : Lien créé"],
    [{ geste: "fait", fait: "Envoyée", nom: "F-1" }, "Awa, « F-1 » : Envoyée"],
  ] satisfies [Partial<LigneDuJournal>, string][])("dit %o", (ligne, phrase) => {
    expect(raconter({ ...LIGNE, ...ligne })).toBe(phrase);
  });
});

it("dit ce que fait l'administrateur du serveur", () => {
  const serveur = TABLES.find(({ table }) => table === "serveur");
  const ligne = { ...LIGNE, geste: "fait", fait: "Clé changée", auteur: null, nom: null } as const;
  expect(raconter(ligne, serveur)).toBe("L'administrateur du serveur : Clé changée");
});

it("nomme un élément comme les pages de son module", () => {
  const releves = { ...FACTURES, nom: "jour" };
  expect(raconter({ ...LIGNE, nom: "2026-01-31" }, releves)).toBe("Awa a modifié « 31/01/2026 »");
  expect(raconter({ ...LIGNE, nom: "2026-01-31" }, FACTURES)).toBe("Awa a modifié « 2026-01-31 »");
  const mesure = { ...LIGNE, nom: "Pluie", fiche: "2026-01-31" };
  expect(raconter(mesure, undefined, releves)).toBe("Awa a modifié « Pluie » dans « 31/01/2026 »");
});

it("nomme une pesée avec son unité, comme la liste", () => {
  const pesees: TableDuJournal = {
    table: "pesees",
    titre: "Pesées",
    nom: "poids",
    uniteDuNom: "kg",
    champs: { poids: ["Poids (kg)", "nombre"] },
  };
  expect(raconter({ ...LIGNE, nom: "12.500" }, pesees)).toBe("Awa a modifié « 12,5\u00a0kg »");
});

it("dit le rôle donné à une personne, fourni ou créé par le client", () => {
  const [roles, comptes] = ["roles_des_comptes", "comptes"].map((nom) =>
    TABLES.find(({ table }) => table === nom),
  );
  const donne = { ...LIGNE, geste: "ajoute", nom: "membre", fiche: "Koffi" } as const;
  expect(raconter(donne, roles, comptes)).toBe("Awa a donné le rôle « Membre » à « Koffi »");
  const cree = { ...donne, nom: "Comptable", apres: { role_id: "r" }, noms: { r: "Comptable" } };
  expect(raconter(cree, roles, comptes)).toBe("Awa a donné le rôle « Comptable » à « Koffi »");
  const retire = { ...cree, geste: "supprime", nom: "{fiche} $&" } as const;
  expect(raconter(retire, roles, comptes)).toBe("Awa a retiré le rôle « {fiche} $& » à « Koffi »");
  // Un seul champ « Rôle », et pas la personne : la phrase la nomme déjà.
  expect(detailler({ ...cree, apres: { ...cree.apres, compte_id: "k" } }, roles)).toEqual([
    ["Rôle", "Comptable"],
  ]);
});

it("raconte un circuit réglé, une demande envoyée et la réponse", () => {
  const [circuits, demandes, decisions] = ["circuits", "demandes", "decisions"].map((nom) =>
    TABLES.find(({ table }) => table === `${nom}_de_validation`),
  );
  const ajout = { ...LIGNE, geste: "ajoute", nom: "Groupe", fiche: "Groupe" } as const;
  // Une phrase qui ne cite pas la fiche sert aussi pour une ligne qui n'en a pas. Le nom de cette
  // table n'est celui d'aucun module : le menu du projet donnerait sinon son titre.
  expect(raconter({ ...ajout, nom: "_absente", fiche: null }, circuits)).toBe(
    "Awa a réglé qui valide « _absente »",
  );
  const valeur = (envoyee: string) => detailler({ ...ajout, apres: { valeur: envoyee } }, demandes);
  expect(valeur("700000.00")).toEqual([["Montant ou choix", "700\u202f000"]]);
  expect(valeur("1.5")).toEqual([["Montant ou choix", "1.5"]]);
  expect(valeur("Voyage")).toEqual([["Montant ou choix", "Voyage"]]);
  // La somme qui compte en plus d'un choix.
  expect(detailler({ ...ajout, apres: { montant: "800000.00" } }, demandes)).toEqual([
    ["Montant", "800\u202f000"],
  ]);
  expect(raconter(ajout, demandes)).toBe("Awa a envoyé « Groupe » pour validation");
  expect(raconter(ajout, decisions)).toBe("Awa a donné sa réponse pour « Groupe »");
  const apres = { geste: "renvoie", etape: "1", motif: "Le devis manque.", nom: "Groupe" };
  expect(detailler({ ...ajout, apres }, decisions)).toEqual([
    ["Réponse", "Renvoyé pour correction"],
    ["Étape", "1"],
    ["Motif", "Le devis manque."],
  ]);
});

describe("detailler", () => {
  it("écrit chaque valeur comme le reste de l'application", () => {
    const apres = {
      numero: "F-1",
      client: C1,
      statut: "envoyee",
      montant: "1234567.50",
      nombre: "1200",
      poids: "12.500",
      jour: "2026-01-31",
      ouvre: "14:30:00",
      seance: "2026-03-12T20:30:00",
      vue: "2026-01-31T10:00:00Z",
      payee: "true",
      technique: "x",
      parti: "gardé",
    };
    const details = detailler(
      { ...LIGNE, geste: "ajoute", apres, noms: { [C1]: "Clinique" } },
      FACTURES,
    );
    const lus = Object.fromEntries(details.map(([libelle, valeur]) => [libelle, valeur]));
    expect(Object.keys(lus)).toEqual([
      "Numéro",
      "Client",
      "Statut",
      "Montant",
      "Nombre",
      "Poids (kg)",
      "Jour",
      "Ouvre à",
      "Séance",
      "Vue le",
      "Payée",
      "parti",
    ]);
    expect(lus).toMatchObject({ Client: "Clinique", Statut: "Envoyée", Payée: "oui" });
    expect(lus.Montant?.replace(/\s/g, " ")).toContain("1 234 567,50");
    expect(lus.Jour).toBe("31/01/2026");
    // La base écrit aussi les secondes : personne ne les a saisies, elles ne se montrent pas.
    expect(lus["Ouvre à"]).toBe("14\u00a0h\u00a030");
    expect(lus.Séance).toBe("12/03/2026 à 20\u00a0h\u00a030");
    // Une colonne que le module n'a plus garde son nom : rien ne se perd.
    expect(lus.parti).toBe("gardé");
  });

  it("montre l'avant et l'après, et ce qui était ou devient vide", () => {
    expect(
      detailler(
        {
          ...LIGNE,
          avant: { montant: "10", statut: "brouillon", client: C1 },
          apres: { montant: "20", payee: "false" },
        },
        FACTURES,
      ).map(([libelle, valeur]) => `${libelle} : ${valeur.replace(/\s/g, " ")}`),
    ).toEqual([
      "Client : (inconnu), puis (vide)",
      // Une valeur que la liste n'a plus se lit telle quelle.
      "Statut : brouillon, puis (vide)",
      expect.stringMatching(/^Montant : 10.*, puis 20/) as string,
      "Payée : (vide), puis non",
    ]);
  });

  it("écrit le nom de chaque choix coché", () => {
    const avant = { moyens: '["especes"]' };
    const apres = { moyens: '["especes", "carte", "retire"]' };
    expect(detailler({ ...LIGNE, avant, apres }, FACTURES)).toEqual([
      ["Moyens", "Espèces, puis Espèces, Carte, retire"],
    ]);
  });

  it("garde le texte d'un champ devenu un lien", () => {
    const ligne = { ...LIGNE, avant: { client: "Kouassi" }, apres: { client: C1 }, noms: {} };
    expect(detailler(ligne, FACTURES)).toEqual([["Client", "Kouassi, puis (inconnu)"]]);
  });

  it("réunit deux colonnes du même libellé", () => {
    const comptes: TableDuJournal = {
      table: "comptes",
      titre: "Utilisateurs",
      champs: { role: ["Rôle", { membre: "Membre" }], role_id: ["Rôle", "lien"] },
    };
    const noms = { r1: "Comptable" };
    const aller = { ...LIGNE, avant: { role: "membre" }, apres: { role_id: "r1" }, noms };
    const retour = { ...LIGNE, avant: { role_id: "r1" }, apres: { role: "membre" }, noms };
    expect(detailler(aller, comptes)).toEqual([["Rôle", "Membre, puis Comptable"]]);
    expect(detailler(retour, comptes)).toEqual([["Rôle", "Comptable, puis Membre"]]);
  });

  it("dit qu'un champ caché a changé, sans rien en montrer", () => {
    const ligne = { ...LIGNE, caches: ["numero"] };
    expect(detailler(ligne, FACTURES)).toEqual([["Numéro", "changé, non montré"]]);
    expect(detailler({ ...ligne, geste: "ajoute" }, FACTURES)).toEqual([
      ["Numéro", "rempli, non montré"],
    ]);
  });

  it("met deux longs textes l'un sous l'autre", () => {
    const ligne = { ...LIGNE, avant: { numero: "a".repeat(61) }, apres: { numero: "b" } };
    expect(detailler(ligne, undefined)).toEqual([
      ["numero", `${"a".repeat(61)}\n\npuis :\n\nb`, "long"],
    ]);
  });
});

describe("Journal", () => {
  beforeEach(() => {
    visiter("/journal/");
    essai.reponses["GET /api/session"] = json({
      ...CONNECTEE,
      compte: { ...COMPTE, droits: ["journal.lire"] },
    });
  });

  it("raconte chaque ligne, avec son module et ce qui a changé", async () => {
    essai.reponses[TOUT] = page([{ avant: { actif: "true" }, apres: { actif: "false" } }]);
    await ouvrir();
    expect(etat()?.textContent).toBe("1 ligne, du plus récent au plus ancien.");
    const [ligne] = within(screen.getByRole("list", { name: "Journal" })).getAllByRole("listitem");
    expect(ligne?.textContent).toContain("Awa a modifié « Koffi »");
    expect(ligne?.textContent).toMatch(/Compte actif.*oui, puis non/);
    expect(ligne?.textContent).toMatch(/Utilisateurs, .+ à \d/);
    expect(screen.queryByRole("button", { name: "Voir la suite" })).toBeNull();
  });

  it("dit que rien n'a été noté", async () => {
    essai.reponses[TOUT] = page([]);
    await ouvrir();
    expect(etat()?.textContent).toBe("Rien n'a été noté ici.");
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("ajoute la suite sous ce qui est déjà lu", async () => {
    essai.reponses[TOUT] = page([{ nom: "Un" }], "un");
    essai.reponses["GET /api/journal?apres=un"] = page([{ id: "deux", nom: "Deux" }]);
    await ouvrir();
    expect(etat()?.textContent).toBe("Les 1 lignes les plus récentes.");
    await cliquer("Voir la suite");
    await waitFor(() => {
      expect(screen.getAllByRole("listitem").length).toBe(2);
    });
    expect(etat()?.textContent).toBe("2 lignes, du plus récent au plus ancien.");
    expect(screen.queryByRole("button", { name: "Voir la suite" })).toBeNull();
    // Le bouton est parti : au clavier, on ne repart pas du haut de la page.
    expect(document.activeElement).toBe(etat());
  });

  it("n'ajoute pas la suite d'un filtre quitté entre-temps", async () => {
    const suite = plusTard(page([{ id: "deux", nom: "Tardive" }]));
    essai.reponses[TOUT] = page([{ nom: "Un" }], "un");
    essai.reponses["GET /api/journal?apres=un"] = suite.reponse;
    essai.reponses["GET /api/journal?geste=efface"] = page([{ nom: "Effacée" }]);
    await ouvrir();
    await cliquer("Voir la suite");
    remplir("Geste", "efface");
    await cliquer("Filtrer");
    await screen.findByText(/« Effacée »/);
    await suite.arriver();
    expect(screen.getAllByRole("listitem").length).toBe(1);
  });

  it("envoie chaque choix du filtre, dernier jour compris", async () => {
    essai.reponses[TOUT] = page([]);
    proposer("/api/journal/personnes", "", [{ id: "k", nom: "Koffi", email: "k@exemple.ci" }]);
    await ouvrir();
    await choisirLien("Personne", /^Koffi/);
    remplir("Module", "Rôles");
    remplir("Geste", "ajoute");
    remplir("Depuis le", "2026-01-01");
    remplir("Jusqu'au", "2026-01-31");
    await cliquer("Filtrer");
    await waitFor(() => {
      expect(demandes().length).toBe(2);
    });
    const envoyee = new URL(demandes()[1]?.replace("GET ", "") ?? "", "http://essai.test");
    expect(envoyee.searchParams.get("personne")).toBe("k");
    expect(envoyee.searchParams.getAll("source")).toEqual(["roles", "droits_des_roles"]);
    expect(envoyee.searchParams.get("geste")).toBe("ajoute");
    expect(envoyee.searchParams.get("depuis")).toBe(new Date(2026, 0, 1).toISOString());
    expect(envoyee.searchParams.get("jusqu_a")).toBe(new Date(2026, 1, 1).toISOString());
  });

  it("montre l'histoire d'une fiche, puis revient à tout", async () => {
    visiter("/journal/?fiche=koffi");
    essai.reponses["GET /api/journal?element=koffi"] = page([
      { nom: "Voir", fiche: "Koffi" },
      { nom: "Koffi" },
    ]);
    essai.reponses[TOUT] = page([{ nom: "Autre" }]);
    vi.stubGlobal("history", {
      state: null,
      replaceState: (_: unknown, __: string, adresse: string) => {
        visiter(adresse);
      },
    });
    await ouvrir();
    // Le nom de la fiche, et non celui d'une de ses lignes de détail.
    expect(screen.getByRole("heading").textContent).toBe("Histoire de « Koffi »");
    expect(screen.queryByText("Filtrer")).toBeNull();
    await cliquer("Voir tout le journal");
    await screen.findByText(/« Autre »/);
    expect(document.activeElement).toBe(etat());
    expect(location.search).toBe("");
    expect(screen.queryByRole("button", { name: "Voir tout le journal" })).toBeNull();
  });

  it("oublie le filtre en passant par l'histoire d'une fiche", async () => {
    essai.reponses[TOUT] = page([{ nom: "Un" }]);
    essai.reponses["GET /api/journal?geste=efface"] = page([]);
    essai.reponses["GET /api/journal?element=koffi"] = page([{ nom: "Koffi" }]);
    const vue = () => (
      <Connecte>
        <Journal />
      </Connecte>
    );
    const { rerender } = render(vue());
    await screen.findByText(/« Un »/);
    remplir("Geste", "efface");
    await cliquer("Filtrer");
    await screen.findByText("Rien n'a été noté ici.");
    visiter("/journal/?fiche=koffi");
    rerender(vue());
    await screen.findByRole("heading", { name: "Histoire de « Koffi »" });
    visiter("/journal/");
    rerender(vue());
    await screen.findByText(/« Un »/);
    expect(screen.queryByRole("button", { name: "Voir tout le journal" })).toBeNull();
  });

  it("ne garde pas les lignes d'un autre filtre après une panne, et réessaie", async () => {
    essai.reponses[TOUT] = page([{ nom: "Un" }]);
    essai.reponses["GET /api/journal?geste=efface"] = [
      refus(503, "La base ne répond pas."),
      page([]),
    ];
    await ouvrir();
    remplir("Geste", "efface");
    await cliquer("Filtrer");
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    expect(screen.queryByText(/« Un »/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => {
      expect(etat()?.textContent).toBe("Rien n'a été noté ici.");
    });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("dit pourquoi la suite n'arrive pas, et garde ce qui est lu", async () => {
    essai.reponses[TOUT] = page([{ nom: "Un" }], "un");
    essai.reponses["GET /api/journal?apres=un"] = [
      refus(503, "La base ne répond pas."),
      page([{ id: "deux" }]),
    ];
    await ouvrir();
    await cliquer("Voir la suite");
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    expect(screen.getByText(/« Un »/)).toBeDefined();
    await cliquer("Voir la suite");
    await waitFor(() => {
      expect(screen.getAllByRole("listitem").length).toBe(2);
    });
  });
});
