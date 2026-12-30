import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte } from "@/components/connecte";
import { AValider } from "@/components/validation/a-valider";
import { Circuits } from "@/components/validation/circuits";
import { FenetreDeValidation } from "@/components/validation/element";
import type {
  CircuitDuModule,
  Demande,
  DemandeEnAttente,
  ElementDansSonCircuit,
  Etape,
  VersionDuCircuit,
} from "@/contrats/validation";
import { aideDeLaValidation } from "@/lib/aide-de-kora";
import {
  enumerer,
  ETAPE_VIDE,
  nommerLaTranche,
  nommerLEtat,
  raconterLEtape,
} from "@/lib/validation";

import {
  choisirLien,
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  proposer,
  refus,
  remplir,
  SANS_SUIVI,
} from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [
    {
      adresse: "/depenses/",
      titre: "Dépenses",
      droit: "depenses.lire",
      circuit: { regler: "depenses.regler" },
    },
    { adresse: "/clients/", titre: "Clients", droit: "clients.lire" },
  ],
  JOURNAUX: [],
}));

const LISTE = "GET /api/validation/demandes?page=1";
const NOMBRE = "GET /api/validation/demandes?nombre=1";
const DEMANDE = "GET /api/validation/demandes/d1";
const DECISION = "POST /api/validation/demandes/d1/decision";
const CIRCUITS = "GET /api/validation/circuits";
const REGLER = "PUT /api/validation/circuits/depenses";
const ESSAYER = "POST /api/validation/circuits/depenses/essai";
const ELEMENT = "/api/validation/elements/depenses/e1";

const ATTENDUE: DemandeEnAttente = {
  id: "d1",
  titre: "Dépenses",
  adresse: "/depenses/",
  element: "e1",
  nom: "Groupe électrogène",
  champ: "Montant",
  valeur: "800000",
  choix: false,
  somme: null,
  etape: "Direction",
  envoyee_le: "2026-12-26T10:00:00Z",
  envoyee_par: "Koffi",
  remplace: null,
};

const COMPLETE: Demande = {
  ...ATTENDUE,
  etat: "a_valider",
  etape: 2,
  etapes: ["Comptabilité", "Direction"],
  attend: ["Mariam"],
  nombre: 1,
  decisions: [
    {
      etape: 1,
      geste: "valide",
      motif: null,
      le: "2026-12-26T11:00:00Z",
      par: "Awa",
      a_la_place_de: null,
    },
  ],
  gestes: ["valide", "renvoie", "refuse"],
  refus: null,
};

const CAISSE: Etape = { ...ETAPE_VIDE, nom: "Caisse", roles: ["caisse"] };
const DIRECTION: Etape = { ...ETAPE_VIDE, nom: "Direction", comptes: ["mariam"] };

const CIRCUIT: CircuitDuModule = {
  module: "depenses",
  titre: "Dépenses",
  champ: "Montant",
  choix: null,
  somme: null,
  documents: [],
  version: 3,
  tranches: [
    { jusqu_a: "100000", valeur: null, etapes: [CAISSE] },
    { jusqu_a: null, valeur: null, etapes: [CAISSE, DIRECTION] },
  ],
  propose: null,
  noms: [
    { id: "caisse", nom: "Caisse" },
    { id: "mariam", nom: "Mariam" },
  ],
};
/** Le circuit d'une école : un achat a des limites, et une sortie n'a pas de prix. */
const ACHATS_ET_SORTIES: CircuitDuModule = {
  ...CIRCUIT,
  champ: "Genre",
  somme: "Montant",
  choix: [
    { valeur: "achat", nom: "Achat" },
    { valeur: "sortie", nom: "Sortie" },
    { valeur: "travaux", nom: "Travaux" },
  ],
  tranches: [
    { jusqu_a: "100000", valeur: "achat", etapes: [CAISSE] },
    { jusqu_a: null, valeur: "achat", etapes: [CAISSE, DIRECTION] },
    { jusqu_a: null, valeur: "sortie", etapes: [DIRECTION] },
  ],
};
const DOCUMENTS = [
  { valeur: "devis", nom: "Devis" },
  { valeur: "photo", nom: "Photo du reçu" },
];
const ROLES = [
  { id: "caisse", nom: "Caisse" },
  { id: "membre", nom: "Membre" },
];

/**
 * Prépare une page de demandes.
 *
 * @param elements - Ce qu'elle contient.
 * @returns De quoi fabriquer la réponse.
 */
const page = (...elements: DemandeEnAttente[]) =>
  json({ total: elements.length, pages: 1, elements });

/**
 * Prépare la page des circuits.
 *
 * @param circuit - Ce qui change par rapport au circuit d'essai.
 * @returns De quoi fabriquer la réponse.
 */
const circuits = (circuit: Partial<CircuitDuModule> = {}) =>
  json({ circuits: [{ ...CIRCUIT, ...circuit }], roles: ROLES });

/**
 * Donne ce que la page a envoyé.
 *
 * @param demande - Méthode et adresse.
 * @returns Le corps de chaque demande, dans l'ordre.
 */
const envoyes = (demande: string) =>
  essai.recues.filter(([faite]) => faite === demande).map(([, corps]) => corps);

/**
 * Connecte Awa avec des droits.
 *
 * @param droits - Ses droits.
 */
function connecter(...droits: string[]) {
  essai.reponses["GET /api/session"] = json({ ...CONNECTEE, compte: { ...COMPTE, droits } });
}

/**
 * Trouve un groupe de champs par son titre.
 *
 * @param titre - Le titre.
 * @returns De quoi y chercher.
 */
const groupe = (titre: string) => within(screen.getByRole("group", { name: titre }));

describe("les mots de la validation", () => {
  it("nomme l'état d'un élément, au masculin et au féminin", () => {
    expect(nommerLEtat("validee")).toBe("Validé");
    expect(nommerLEtat("refusee", true)).toBe("Refusée");
    expect(nommerLEtat("en_preparation", true)).toBe("En préparation");
    expect(nommerLEtat("a_valider")).toBe("À valider");
  });

  it("énumère qui peut décider", () => {
    expect(enumerer([], 0)).toBe("personne");
    expect(enumerer(["Awa"], 1)).toBe("Awa");
    expect(enumerer(["Awa", "Koffi", "Mariam"], 3)).toBe("Awa, Koffi ou Mariam");
    expect(enumerer(["Awa", "Koffi"], 3)).toBe("Awa, Koffi et 1 autre");
    expect(enumerer(["Awa", "Koffi"], 9)).toBe("Awa, Koffi et 7 autres");
  });

  it("raconte une étape, avec la règle sur sa propre saisie", () => {
    const etape: Etape = {
      ...CAISSE,
      comptes: ["mariam", "parti"],
      meme_equipe: true,
      sa_saisie: "plafond",
      plafond: "50000",
    };
    expect(raconterLEtape(etape, CIRCUIT.noms)).toBe(
      "Caisse : Caisse (même équipe), Mariam ou (inconnu). Sa propre saisie : jusqu'à 50\u202f000",
    );
    expect(raconterLEtape(DIRECTION, CIRCUIT.noms)).toBe(
      "Direction : Mariam. Sa propre saisie : jamais",
    );
    // L'étape a le nom du seul rôle qui valide : il ne se dit qu'une fois.
    expect(raconterLEtape(CAISSE, CIRCUIT.noms)).toMatch(/^Caisse\. Sa propre saisie : /);
    const exigeante = { ...DIRECTION, document: "devis" };
    expect(raconterLEtape(exigeante, CIRCUIT.noms, DOCUMENTS)).toBe(
      "Direction : Mariam. Document exigé : Devis. Sa propre saisie : jamais",
    );
    // Un champ retiré du module depuis.
    expect(raconterLEtape(exigeante, CIRCUIT.noms)).toContain("Document exigé : devis.");
  });

  it("dit à quels éléments vaut chaque partie", () => {
    const { tranches } = CIRCUIT;
    expect(nommerLaTranche(CIRCUIT, tranches, 0)).toBe("Jusqu'à 100\u202f000");
    expect(nommerLaTranche(CIRCUIT, tranches, 1)).toBe("Au-delà");
    expect(nommerLaTranche(CIRCUIT, tranches.slice(1), 0)).toBe("Dans tous les cas");
    const choix = { choix: [{ valeur: "achat", nom: "Achat" }], somme: null };
    expect(nommerLaTranche(choix, [{ jusqu_a: null, valeur: "achat" }], 0)).toBe("Achat");
    // Un choix retiré du module depuis garde au moins sa valeur.
    expect(nommerLaTranche(choix, [{ jusqu_a: null, valeur: "voyage" }], 0)).toBe("voyage");
  });

  it("nomme le choix et la limite quand un circuit suit les deux", () => {
    const parties = ACHATS_ET_SORTIES.tranches;
    expect(parties.map((_, rang) => nommerLaTranche(ACHATS_ET_SORTIES, parties, rang))).toEqual([
      "Achat, jusqu'à 100\u202f000",
      "Achat, au-delà",
      "Sortie",
    ]);
    // Réglé quand seule la somme comptait : ces limites valent pour chaque choix.
    expect(nommerLaTranche(ACHATS_ET_SORTIES, CIRCUIT.tranches, 1)).toBe("Au-delà");
  });

  it("n'explique la validation qu'à qui ouvre un module qui suit un circuit", () => {
    const suivi = {
      adresse: "/depenses/",
      titre: "Dépenses",
      droit: "depenses.lire",
      circuit: { regler: "depenses.regler" },
    };
    const clients = { adresse: "/clients/", titre: "Clients", droit: "clients.lire" };
    expect(aideDeLaValidation([clients], () => true)).toEqual([]);
    expect(aideDeLaValidation([suivi], () => false)).toEqual([]);
    const [lecteur] = aideDeLaValidation([suivi, clients], (droit) => droit === "depenses.lire");
    expect(lecteur?.resume).toBe("Ce qui attend votre accord : Dépenses.");
    expect(lecteur?.gestes).toHaveLength(1);
    expect(aideDeLaValidation([suivi], () => true)[0]?.gestes).toHaveLength(2);
  });
});

describe("la barre de menu", () => {
  /**
   * Affiche la barre.
   *
   * @returns Les textes de ses liens, une fois le nombre arrivé.
   */
  async function liens() {
    render(
      <Connecte>
        <BarreDuCompte />
      </Connecte>,
    );
    const barre = within(await screen.findByRole("navigation", { name: "Pages" }));
    return () => barre.getAllByRole("link").map(({ textContent }) => textContent);
  }

  it("montre combien de demandes attendent, et recompte après une décision", async () => {
    connecter("depenses.lire", "depenses.regler", "journal.lire");
    essai.reponses[NOMBRE] = [
      json({ total: 3, pages: 3, elements: [] }),
      json({ total: 250, pages: 250, elements: [] }),
      refus(503, "La base ne répond pas."),
      json({ total: 0, pages: 0, elements: [] }),
    ];
    const lus = await liens();
    await waitFor(() => {
      expect(lus()).toEqual(["Accueil", "Dépenses", "À valider (3)", "Journal", "Circuits"]);
    });
    const recompter = () => fireEvent(window, new Event("kora:demandes-changees"));
    recompter();
    await waitFor(() => {
      expect(lus()).toContain("À valider (99+)");
    });
    // Une panne garde le dernier nombre : la page « À valider » la dira.
    recompter();
    await waitFor(() => {
      expect(envoyes(NOMBRE)).toHaveLength(3);
    });
    // Le temps que la réponse arrive.
    await act(async () => {
      await new Promise((suite) => setTimeout(suite));
    });
    expect(lus()).toContain("À valider (99+)");
    recompter();
    await waitFor(() => {
      expect(lus()).toContain("À valider");
    });
  });

  it("ne demande rien si aucun module que la personne ouvre ne suit un circuit", async () => {
    connecter("clients.lire");
    const lus = await liens();
    expect(lus()).toEqual(["Accueil", "Clients"]);
    expect(envoyes(NOMBRE)).toEqual([]);
  });
});

describe("AValider", () => {
  /** Affiche la page, puis ouvre la demande. */
  async function examiner() {
    render(
      <Connecte>
        <AValider />
      </Connecte>,
    );
    await cliquer("Examiner Groupe électrogène");
    await screen.findByRole("list", { name: "Étapes" });
  }

  beforeEach(() => {
    connecter("depenses.lire");
    essai.reponses[LISTE] = page(ATTENDUE);
    essai.reponses[DEMANDE] = json(COMPLETE);
  });

  it("montre la demande, ses étapes et ce qui a été décidé, puis la valide", async () => {
    essai.reponses[LISTE] = [page(ATTENDUE), page()];
    essai.reponses[DECISION] = json({ ...COMPLETE, etat: "validee", gestes: [] });
    await examiner();
    const fenetre = within(screen.getByRole("dialog", { name: "Groupe électrogène" }));
    expect(fenetre.getByText("800 000")).toBeDefined();
    const enCours = fenetre.getByRole("listitem", { current: "step" });
    expect(enCours.textContent).toBe("Direction : attend Mariam");
    expect(fenetre.getByText(/Awa a validé l'étape 1/)).toBeDefined();
    expect(
      fenetre.getByRole("link", { name: "Tout voir dans « Dépenses »" }).getAttribute("href"),
    ).toMatch(/^\/depenses\/?\?voir=e1$/);
    const annonces = vi.fn();
    window.addEventListener("kora:demandes-changees", annonces, { once: true });
    await cliquer("Valider");
    const annonce = await screen.findByText(/Demande validée/);
    // Le bouton est parti avec sa ligne : le curseur ne se perd pas.
    await waitFor(() => {
      expect(document.activeElement).toBe(annonce);
    });
    expect(await screen.findByText(/Rien n'attend votre décision/)).toBeDefined();
    expect(envoyes(DECISION)).toEqual([{ geste: "valide", etape: 2, motif: null }]);
    expect(annonces).toHaveBeenCalledOnce();
  });

  it("demande pourquoi avant de renvoyer", async () => {
    essai.reponses[DECISION] = json({ ...COMPLETE, etat: "renvoyee", gestes: [] });
    await examiner();
    await cliquer("Refuser");
    expect(screen.getByLabelText("Pourquoi la refuser ?")).toBeDefined();
    await cliquer("Revenir");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Refuser" }));
    await cliquer("Renvoyer pour correction");
    remplir("Que faut-il corriger ?", "Joignez le devis.");
    await cliquer("Renvoyer pour correction");
    expect(await screen.findByText(/Demande renvoyée pour correction/)).toBeDefined();
    expect(envoyes(DECISION)).toEqual([{ geste: "renvoie", etape: 2, motif: "Joignez le devis." }]);
  });

  it("montre ce que quelqu'un d'autre vient de décider", async () => {
    essai.reponses[DECISION] = refus(409, "Mariam a déjà validé.");
    essai.reponses[DEMANDE] = [
      json(COMPLETE),
      json({ ...COMPLETE, etat: "validee", attend: [], nombre: 0, gestes: [] }),
    ];
    essai.reponses[LISTE] = [page(ATTENDUE), page()];
    await examiner();
    const annonces = vi.fn();
    window.addEventListener("kora:demandes-changees", annonces, { once: true });
    screen.getByRole("button", { name: "Valider" }).focus();
    await cliquer("Valider");
    expect((await screen.findByRole("alert")).textContent).toBe("Mariam a déjà validé.");
    expect(screen.getByText("Validée")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Valider" })).toBeNull();
    // Le nombre du menu a changé, même si ce n'est pas elle qui a décidé.
    expect(annonces).toHaveBeenCalledOnce();
    // Le bouton cliqué est parti : le curseur reste dans la fenêtre.
    // Il y revient juste après l'affichage, parfois une fois la phrase déjà lue ci-dessus.
    const fenetre = screen.getByRole("dialog");
    await waitFor(() => {
      expect(fenetre.contains(document.activeElement)).toBe(true);
    });
    await cliquer("Fermer");
    expect(screen.queryByRole("dialog")).toBeNull();
    // La ligne part aussi, avec le bouton qui a ouvert la fenêtre.
    const annonce = await screen.findByText(/Cette demande n'attend plus votre décision/);
    await waitFor(() => {
      expect(document.activeElement).toBe(annonce);
    });
  });

  it("n'envoie qu'une réponse, même si l'on clique deux fois", async () => {
    essai.reponses[LISTE] = [page(ATTENDUE), page()];
    essai.reponses[DECISION] = json({ ...COMPLETE, etat: "validee", gestes: [] });
    await examiner();
    const bouton = screen.getByRole("button", { name: "Valider" });
    fireEvent.click(bouton);
    fireEvent.click(bouton);
    expect(await screen.findByText(/Demande validée/)).toBeDefined();
    expect(envoyes(DECISION)).toHaveLength(1);
  });

  it("dit pourquoi la personne ne peut pas décider, et qu'une demande est bloquée", async () => {
    essai.reponses[DEMANDE] = json({
      ...COMPLETE,
      attend: [],
      nombre: 0,
      gestes: [],
      refus: "Vous avez saisi cet élément.",
    });
    await examiner();
    expect(screen.getByText("Vous avez saisi cet élément.")).toBeDefined();
    expect(screen.getByText(/la demande est bloquée\. Prévenez la personne/)).toBeDefined();
  });

  it("dit la panne dans la fenêtre", async () => {
    essai.reponses[DEMANDE] = refus(404, "Cette demande n'existe pas.");
    render(
      <Connecte>
        <AValider />
      </Connecte>,
    );
    await cliquer("Examiner Groupe électrogène");
    expect(await screen.findByText("Cette demande n'existe pas.")).toBeDefined();
  });

  it("dit à la place de qui l'on décide, et qui a décidé pour un autre", async () => {
    essai.reponses[LISTE] = page({ ...ATTENDUE, remplace: "Mariam" });
    const [premiere] = COMPLETE.decisions;
    essai.reponses[DEMANDE] = json({
      ...COMPLETE,
      remplace: "Mariam",
      decisions: [{ ...premiere, a_la_place_de: "Yao" }],
    });
    render(
      <Connecte>
        <AValider />
      </Connecte>,
    );
    expect(await screen.findByText(/à la place de Mariam/)).toBeDefined();
    await cliquer("Examiner Groupe électrogène");
    expect(await screen.findByText(/Vous décidez à la place de Mariam/)).toBeDefined();
    expect(screen.getByText(/Awa, à la place de Yao, a validé l'étape 1/)).toBeDefined();
  });
});

describe("FenetreDeValidation", () => {
  const PRETE: ElementDansSonCircuit = {
    etat: "en_preparation",
    version: 4,
    champ: "Montant",
    valeur: "800000.00",
    choix: false,
    somme: null,
    somme_a_remplir: false,
    manquants: [],
    peut_envoyer: true,
    demandes: [],
  };

  /**
   * Affiche la fenêtre d'une dépense.
   *
   * @returns Ce qui note sa fermeture.
   */
  function ouvrir() {
    const fermer = vi.fn();
    render(
      <Connecte>
        <FenetreDeValidation
          module="depenses"
          element="e1"
          nom="Groupe électrogène"
          feminin
          fermer={fermer}
        />
      </Connecte>,
    );
    return fermer;
  }

  it("envoie la version que la personne a sous les yeux", async () => {
    essai.reponses[`GET ${ELEMENT}`] = [
      json(PRETE),
      json({ ...PRETE, version: 5, valeur: "700000.00" }),
    ];
    essai.reponses[`POST ${ELEMENT}?version=4`] = refus(409, "Cette dépense a changé.");
    essai.reponses[`POST ${ELEMENT}?version=5`] = json(COMPLETE);
    const annonces = vi.fn();
    window.addEventListener("kora:demandes-changees", annonces);
    const fermer = ouvrir();
    expect(await screen.findByText(/^800.000$/)).toBeDefined();
    await cliquer("Envoyer pour validation");
    expect(await screen.findByText("Cette dépense a changé.")).toBeDefined();
    annonces.mockClear();
    expect(fermer).not.toHaveBeenCalled();
    // Le nouveau montant se montre avant de partir.
    expect(screen.getByText(/^700.000$/)).toBeDefined();
    await cliquer("Envoyer pour validation");
    await waitFor(() => {
      expect(fermer).toHaveBeenCalledWith("Demande envoyée.");
    });
    expect(annonces).toHaveBeenCalledOnce();
    window.removeEventListener("kora:demandes-changees", annonces);
  });

  it("n'arrête pas une sortie sans prix, et réclame celui d'un achat", async () => {
    const sortie = {
      ...PRETE,
      champ: "Genre",
      valeur: "Sortie",
      choix: true,
      somme: { champ: "Montant", valeur: null },
    };
    essai.reponses[`GET ${ELEMENT}`] = json(sortie);
    ouvrir();
    expect(await screen.findByText("Sortie")).toBeDefined();
    expect(screen.getByText("aucun")).toBeDefined();
    expect(screen.getByRole("button", { name: "Envoyer pour validation" })).toBeDefined();
    cleanup();
    essai.reponses[`GET ${ELEMENT}`] = json({
      ...sortie,
      valeur: "Achat",
      somme_a_remplir: true,
    });
    ouvrir();
    expect(await screen.findByText(/^pas rempli\. Il dit qui valide/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Envoyer pour validation" })).toBeNull();
  });

  it.each([
    [["depenses.lire", "depenses.regler"], true],
    [["depenses.lire"], false],
  ])(
    "dit quoi faire si personne n'a réglé le circuit (droits : %j)",
    async (droits, peutRegler) => {
      connecter(...droits);
      essai.reponses[`GET ${ELEMENT}`] = json(PRETE);
      essai.reponses[`POST ${ELEMENT}?version=4`] = refus(
        409,
        "Personne n'a encore dit qui valide ces éléments.",
        { type: "kora:sans-circuit" },
      );
      ouvrir();
      await cliquer("Envoyer pour validation");
      expect(await screen.findByText(/Personne n'a encore dit qui valide/)).toBeDefined();
      const lien = screen.queryByRole("link", { name: "Dire qui valide" });
      const conseil = screen.queryByText(/Prévenez la personne qui règle les circuits/);
      expect([lien !== null, conseil !== null]).toEqual([peutRegler, !peutRegler]);
      if (lien) expect(lien.getAttribute("href")).toMatch(/^\/validation\/circuits\/?$/);
    },
  );

  it("n'écrit pas sur une nouvelle demande le motif commencé pour la précédente", async () => {
    const attend = (id: string) => ({
      ...PRETE,
      etat: "a_valider",
      peut_envoyer: false,
      demandes: [{ ...COMPLETE, id, gestes: ["valide", "rouvre"] }],
    });
    essai.reponses[`GET ${ELEMENT}`] = [json(attend("d1")), json(attend("d2"))];
    essai.reponses["POST /api/validation/demandes/d1/reouverture"] = refus(409, "Trop tard.");
    ouvrir();
    await cliquer("Rouvrir");
    remplir("Pourquoi la rouvrir ?", "Montant faux.");
    await cliquer("Rouvrir");
    await waitFor(() => {
      expect(screen.queryByLabelText("Pourquoi la rouvrir ?")).toBeNull();
    });
    expect(screen.getByRole("button", { name: "Valider" })).toBeDefined();
  });

  it("n'envoie pas un élément dont le montant manque", async () => {
    essai.reponses[`GET ${ELEMENT}`] = json({ ...PRETE, valeur: null });
    ouvrir();
    expect(await screen.findByText(/remplissez-le avant l'envoi/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Envoyer pour validation" })).toBeNull();
  });

  it("dit quel document joindre, au lieu de proposer un envoi refusé", async () => {
    essai.reponses[`GET ${ELEMENT}`] = json({
      ...PRETE,
      manquants: [{ nom: "Devis", etape: "Direction" }],
    });
    ouvrir();
    const liste = await screen.findByRole("list", { name: "Documents à joindre" });
    expect(liste.textContent).toBe("Devis, exigé par l'étape « Direction »");
    expect(screen.queryByRole("button", { name: "Envoyer pour validation" })).toBeNull();
  });

  it("montre le motif d'un renvoi, et range les demandes d'avant", async () => {
    const renvoi: Demande = {
      ...COMPLETE,
      id: "d2",
      etat: "renvoyee",
      attend: [],
      nombre: 0,
      gestes: [],
      decisions: [
        {
          etape: 1,
          geste: "renvoie",
          motif: "Le devis manque.",
          le: COMPLETE.envoyee_le,
          par: null,
          a_la_place_de: null,
        },
      ],
    };
    essai.reponses[`GET ${ELEMENT}`] = json({
      ...PRETE,
      peut_envoyer: false,
      demandes: [renvoi, { ...COMPLETE, id: "d3", etat: "reprise", gestes: [] }],
    });
    ouvrir();
    expect(await screen.findByText("« Le devis manque. »")).toBeDefined();
    expect(screen.getByText(/L'application a renvoyé pour correction/)).toBeDefined();
    expect(screen.getByText(/Seules la personne/)).toBeDefined();
    expect(screen.getByRole("heading", { name: "Dernière demande" })).toBeDefined();
    expect(screen.getByText("Demandes d'avant (1)")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Envoyer pour validation" })).toBeNull();
  });

  it("reprend sa demande, et rouvre avec un motif", async () => {
    essai.reponses[`GET ${ELEMENT}`] = json({
      ...PRETE,
      etat: "a_valider",
      peut_envoyer: false,
      demandes: [{ ...COMPLETE, gestes: ["reprend", "rouvre"] }],
    });
    essai.reponses["POST /api/validation/demandes/d1/reprise"] = json(COMPLETE);
    essai.reponses["POST /api/validation/demandes/d1/reouverture"] = json(COMPLETE);
    const fermer = ouvrir();
    await cliquer("Reprendre ma demande");
    await waitFor(() => {
      expect(fermer).toHaveBeenCalledWith("Demande reprise.");
    });
    await cliquer("Rouvrir");
    remplir("Pourquoi la rouvrir ?", "Le montant était faux.");
    await cliquer("Rouvrir");
    await waitFor(() => {
      expect(fermer).toHaveBeenCalledWith("Demande rouverte.");
    });
    expect(envoyes("POST /api/validation/demandes/d1/reouverture")).toEqual([
      { etat: "a_valider", etape: 2, motif: "Le montant était faux." },
    ]);
  });
});

describe("Circuits", () => {
  /** Affiche la page. */
  async function ouvrir() {
    render(
      <Connecte>
        <Preuve>
          <Circuits />
        </Preuve>
      </Connecte>,
    );
    await screen.findByText("Dépenses");
  }

  beforeEach(() => {
    connecter("depenses.lire", "depenses.regler");
    essai.reponses[CIRCUITS] = circuits();
    essai.reponses["GET /api/validation/remplacements"] = json({
      peut_decider: false,
      tous: false,
      elements: [],
    });
  });

  it("résume chaque circuit, et règle celui qui ne l'est pas", async () => {
    essai.reponses[CIRCUITS] = [circuits({ version: 0, tranches: [], noms: [] }), circuits()];
    essai.reponses[REGLER] = json(CIRCUIT);
    await ouvrir();
    expect(screen.getByText(/Pas encore réglé/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Versions de Dépenses" })).toBeNull();
    await cliquer("Régler Dépenses");
    const seule = groupe("Dans tous les cas");
    fireEvent.change(seule.getByLabelText("Nom de l'étape"), { target: { value: "Caisse" } });
    fireEvent.click(seule.getByLabelText("Caisse"));
    await cliquer("Enregistrer");
    expect(await screen.findByText("Circuit enregistré.")).toBeDefined();
    expect(envoyes(REGLER)).toEqual([
      { version: 0, tranches: [{ jusqu_a: null, valeur: null, etapes: [CAISSE] }] },
    ]);
    const resume = await screen.findByText(/Jusqu'à/);
    expect(resume.textContent).toBe("Jusqu'à 100\u202f000 : Caisse");
    expect(screen.getByText("Caisse, puis Direction")).toBeDefined();
  });

  it("garde ce qui est écrit quand on ajoute et retire des limites et des étapes", async () => {
    essai.reponses[REGLER] = json(CIRCUIT);
    proposer("/api/validation/decideurs", "", [
      { id: "awa", nom: "Awa", email: "awa@exemple.ci" },
      { id: "koffi", nom: "", email: "koffi@exemple.ci" },
    ]);
    await ouvrir();
    await cliquer("Régler Dépenses");
    await cliquer("Ajouter une limite");
    // Avant la dernière, qui vaut pour tout ce qui dépasse. Le curseur y est.
    const limite = groupe("Limite 2").getByLabelText("Montant jusqu'à");
    expect(document.activeElement).toBe(limite);
    fireEvent.change(limite, { target: { value: "500 000" } });
    const nom = groupe("Limite 2").getByLabelText("Nom de l'étape");
    fireEvent.change(nom, { target: { value: "Chef" } });
    fireEvent.click(groupe("Limite 2").getByLabelText("Membre"));
    fireEvent.click(groupe("Limite 2").getByLabelText(/ne décident que pour leur équipe/));
    fireEvent.change(groupe("Limite 2").getByLabelText(/saisi soi-même/), {
      target: { value: "plafond" },
    });
    fireEvent.change(groupe("Limite 2").getByLabelText(/Montant le plus haut/), {
      target: { value: "20 000,50" },
    });
    // La première limite part : les suivantes changent de place, pas de contenu.
    fireEvent.click(groupe("Limite 1").getByRole("button", { name: "Retirer cette limite" }));
    const audela = groupe("Au-delà");
    // Le bouton cliqué est parti : le curseur va sur celui qui défait le geste.
    expect(document.activeElement?.textContent).toBe("Ajouter une limite");
    fireEvent.click(audela.getByRole("button", { name: "Retirer l'étape 1" }));
    expect(document.activeElement).toBe(audela.getByRole("button", { name: "Ajouter une étape" }));
    fireEvent.click(audela.getByRole("button", { name: "Retirer Mariam" }));
    const personne = audela.getByLabelText<HTMLInputElement>("Ajouter une personne qui décide");
    expect(document.activeElement).toBe(personne);
    expect(audela.getByText("Retiré : Mariam.")).toBeDefined();
    for (const choix of [/Awa/, /koffi/, /Awa/]) {
      fireEvent.click(personne);
      fireEvent.click(await audela.findByRole("option", { name: choix }));
    }
    // Vide et prêt pour la suivante. Choisie deux fois, Awa n'y est qu'une.
    expect(personne.value).toBe("");
    expect(audela.getByText("Déjà dans la liste : Awa.")).toBeDefined();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toHaveLength(1);
    });
    expect(envoyes(REGLER)[0]).toEqual({
      version: 3,
      tranches: [
        {
          jusqu_a: "500000",
          valeur: null,
          etapes: [
            {
              nom: "Chef",
              roles: ["membre"],
              comptes: [],
              meme_equipe: true,
              sa_saisie: "plafond",
              plafond: "20000.50",
              document: null,
            },
          ],
        },
        { jusqu_a: null, valeur: null, etapes: [{ ...DIRECTION, comptes: ["awa", "koffi"] }] },
      ],
    });
  });

  it("exige un document à une étape, si le module en reçoit", async () => {
    essai.reponses[CIRCUITS] = circuits({
      documents: DOCUMENTS,
      tranches: [{ jusqu_a: null, valeur: null, etapes: [CAISSE, DIRECTION] }],
    });
    essai.reponses[REGLER] = json(CIRCUIT);
    await ouvrir();
    await cliquer("Régler Dépenses");
    const seconde = within(screen.getByRole("group", { name: "Étape 2" }));
    fireEvent.change(seconde.getByLabelText("Document exigé"), { target: { value: "devis" } });
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toEqual([
        {
          version: 3,
          tranches: [
            {
              jusqu_a: null,
              valeur: null,
              etapes: [CAISSE, { ...DIRECTION, document: "devis" }],
            },
          ],
        },
      ]);
    });
  });

  it("ne parle de document que s'il y en a, et signale celui qui n'existe plus", async () => {
    const etapes = [CAISSE, { ...DIRECTION, document: "contrat" }];
    essai.reponses[CIRCUITS] = circuits({ tranches: [{ jusqu_a: null, valeur: null, etapes }] });
    essai.reponses[REGLER] = refus(422, "Un champ ne convient pas.");
    await ouvrir();
    await cliquer("Régler Dépenses");
    const [premiere, seconde] = ["Étape 1", "Étape 2"].map((name) =>
      within(screen.getByRole("group", { name })),
    );
    expect(premiere?.queryByLabelText("Document exigé")).toBeNull();
    expect(seconde?.getByText(/Ce document n'existe plus/)).toBeDefined();
    // Enregistrer autre chose ne retire pas l'exigence en silence : l'API la reçoit, et refuse.
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toEqual([
        { version: 3, tranches: [{ jusqu_a: null, valeur: null, etapes }] },
      ]);
    });
  });

  it("place chaque refus sur le champ de la bonne étape", async () => {
    essai.reponses[REGLER] = refus(422, "Un ou plusieurs champs ne conviennent pas.", {
      erreurs: [
        { champ: "body.tranches.1.etapes.1.comptes", message: "Mariam n'est plus là." },
        { champ: "body.tranches.0.jusqu_a", message: "Un montant plus grand." },
      ],
    });
    await ouvrir();
    await cliquer("Régler Dépenses");
    await cliquer("Enregistrer");
    expect(await groupe("Limite 1").findByText("Un montant plus grand.")).toBeDefined();
    const seconde = within(groupe("Au-delà").getByRole("group", { name: "Étape 2" }));
    expect(seconde.getByText("Mariam n'est plus là.")).toBeDefined();
    const personne = seconde.getByLabelText("Ajouter une personne qui décide");
    expect(personne.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getAllByText("Un montant plus grand.")).toHaveLength(1);
    fireEvent.change(groupe("Limite 1").getByLabelText("Montant jusqu'à"), {
      target: { value: "beaucoup" },
    });
    await cliquer("Enregistrer");
    expect(await groupe("Limite 1").findByText(/Écrivez une somme/)).toBeDefined();
    // Refusé par la page : rien de plus n'est parti.
    expect(envoyes(REGLER)).toHaveLength(1);
  });

  it("ne perd pas une personne tapée et pas encore choisie", async () => {
    essai.reponses[REGLER] = json(CIRCUIT);
    const awa = { id: "awa", nom: "Awa", email: "awa@exemple.ci" };
    const autre = { ...awa, id: "awa2", nom: "Awa Koné" };
    const mawe = { id: "mawe", nom: "Mawé", email: "mawe@exemple.ci" };
    proposer("/api/validation/decideurs", "Aw", [awa, autre, mawe]);
    proposer("/api/validation/decideurs", "Awa", [awa, autre]);
    await ouvrir();
    await cliquer("Régler Dépenses");
    const personne = groupe("Limite 1").getByLabelText("Ajouter une personne qui décide");
    fireEvent.click(personne);
    fireEvent.change(personne, { target: { value: "Aw" } });
    await cliquer("Enregistrer");
    expect(await groupe("Limite 1").findByText("Choisissez dans la liste.")).toBeDefined();
    expect(envoyes(REGLER)).toEqual([]);
    // La réponse à « Aw » est là, comme sur un poste chargé : Awa y est déjà, mais cette liste ne compte
    // plus dès qu'une lettre est ajoutée. Mawé n'est que dans celle-là.
    await screen.findByRole("option", { name: "Mawé" });
    // Son nom entier compte, même si le geste suivant est déjà « Enregistrer ».
    fireEvent.change(personne, { target: { value: "Awa" } });
    await waitFor(() => {
      expect(screen.queryByRole("option", { name: "Mawé" })).toBeNull();
    });
    expect(screen.getByRole("option", { name: "Awa" })).toBeDefined();
    const bouton = screen.getByRole("button", { name: "Enregistrer" });
    fireEvent.mouseDown(bouton);
    fireEvent.blur(personne);
    // Rien ne bouge sous la souris : la personne n'est ajoutée à la liste qu'après.
    expect(groupe("Limite 1").queryByRole("button", { name: "Retirer Awa" })).toBeNull();
    fireEvent.mouseUp(bouton);
    fireEvent.click(bouton);
    await waitFor(() => {
      expect(envoyes(REGLER)).toHaveLength(1);
    });
    const [envoye] = envoyes(REGLER) as [{ tranches: { etapes: Etape[] }[] }];
    expect(envoye.tranches[0]?.etapes[0]?.comptes).toEqual(["awa"]);
  });

  it("ajoute une personne tapée en entier dès que le clic est fini", async () => {
    essai.reponses[REGLER] = json(CIRCUIT);
    proposer("/api/validation/decideurs", "Awa", [{ id: "awa", nom: "Awa", email: "a@b.ci" }]);
    await ouvrir();
    await cliquer("Régler Dépenses");
    const personne = groupe("Limite 1").getByLabelText<HTMLInputElement>(
      "Ajouter une personne qui décide",
    );
    fireEvent.change(personne, { target: { value: "Awa" } });
    await screen.findByRole("option", { name: "Awa" });
    fireEvent.mouseDown(document.body);
    fireEvent.blur(personne);
    fireEvent.mouseUp(document.body);
    await cliquer("Retirer Awa");
    expect(personne.value).toBe("");
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toHaveLength(1);
    });
    // Retirée, elle ne revient pas par le champ d'ajout.
    const [envoye] = envoyes(REGLER) as [{ tranches: { etapes: Etape[] }[] }];
    expect(envoye.tranches[0]?.etapes[0]?.comptes).toEqual([]);
  });

  it("ne ferme pas sans demander si quelque chose a été changé", async () => {
    await ouvrir();
    await cliquer("Régler Dépenses");
    await cliquer("Annuler");
    expect(screen.queryByRole("dialog")).toBeNull();
    await cliquer("Régler Dépenses");
    fireEvent.change(groupe("Limite 1").getByLabelText("Nom de l'étape"), {
      target: { value: "Trésorerie" },
    });
    fireEvent(screen.getByRole("dialog"), new Event("cancel", { cancelable: true }));
    const question = within(screen.getByRole("dialog", { name: "Abandonner vos changements ?" }));
    fireEvent.click(question.getByRole("button", { name: "Annuler" }));
    expect(groupe("Limite 1").getByLabelText<HTMLInputElement>("Nom de l'étape").value).toBe(
      "Trésorerie",
    );
    await cliquer("Annuler");
    await cliquer("Abandonner");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("garde la saisie si une autre personne a réglé le circuit entre-temps", async () => {
    const sien = { version: 4, tranches: [{ jusqu_a: null, valeur: null, etapes: [DIRECTION] }] };
    essai.reponses[CIRCUITS] = [circuits(), circuits(sien), circuits()];
    essai.reponses[REGLER] = [
      refus(409, "Quelqu'un a modifié cet élément entre-temps.", {
        type: "kora:modifie-entre-temps",
      }),
      json(CIRCUIT),
    ];
    await ouvrir();
    await cliquer("Régler Dépenses");
    const nom = groupe("Limite 1").getByLabelText<HTMLInputElement>("Nom de l'étape");
    fireEvent.change(nom, { target: { value: "Trésorerie" } });
    await cliquer("Enregistrer");
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toMatch(/version 4/);
    const entreTemps = within(screen.getByRole("region", { name: "Enregistré entre-temps" }));
    expect(entreTemps.getByText("Direction")).toBeDefined();
    expect(nom.value).toBe("Trésorerie");
    await cliquer("Enregistrer");
    expect(await screen.findByText("Circuit enregistré.")).toBeDefined();
    expect(envoyes(REGLER).map((corps) => (corps as { version: number }).version)).toEqual([3, 4]);
  });

  it("dit où est le réglage qui empêche l'essai", async () => {
    essai.reponses[CIRCUITS] = circuits({
      champ: "Genre",
      choix: [{ valeur: "achat", nom: "Achat" }],
      tranches: [{ jusqu_a: null, valeur: "achat", etapes: [CAISSE] }],
    });
    essai.reponses[ESSAYER] = refus(422, "Un ou plusieurs champs ne conviennent pas.", {
      erreurs: [
        { champ: "body.tranches.0.valeur", message: "Déjà réglé." },
        { champ: "body.tranches.0.etapes.0.roles", message: "Choisissez qui décide." },
      ],
    });
    await ouvrir();
    await cliquer("Régler Dépenses");
    await cliquer("Essayer");
    const alerte = await within(screen.getByRole("region", { name: "Essayer" })).findByRole(
      "alert",
    );
    expect(alerte.textContent).toBe(
      "Corrigez d'abord le réglage. Cas 1, « Genre » : Déjà réglé. " +
        "Cas 1, étape 1, « Rôles qui décident » : Choisissez qui décide.",
    );
    // Le champ de l'essai, lui, convient.
    expect(screen.getByLabelText("Genre à essayer").getAttribute("aria-invalid")).toBe("false");
  });

  it("retire le résultat d'un essai dès que quelque chose change", async () => {
    essai.reponses[ESSAYER] = json([{ nom: "Caisse", personnes: ["Awa"], nombre: 1 }]);
    await ouvrir();
    await cliquer("Régler Dépenses");
    remplir("Montant à essayer", "150 000");
    const resultat = () => screen.queryByRole("list", { name: "Étapes de l'essai" });
    const changements = [
      () => {
        remplir("Montant à essayer", "160 000");
      },
      () => fireEvent.click(groupe("Limite 1").getByLabelText("Membre")),
      () => fireEvent.click(screen.getByRole("button", { name: "Retirer Mariam" })),
      () => fireEvent.click(screen.getByRole("button", { name: "Retirer cette limite" })),
      () =>
        fireEvent.click(
          groupe("Dans tous les cas").getByRole("button", { name: "Ajouter une étape" }),
        ),
    ];
    for (const changer of changements) {
      await cliquer("Essayer");
      await waitFor(() => {
        expect(resultat()).not.toBeNull();
      });
      changer();
      expect(resultat()).toBeNull();
    }
  });

  it("essaie ce qui est à l'écran, sans rien enregistrer", async () => {
    proposer("/api/validation/decideurs", "", [
      { id: "koffi", nom: "Koffi", email: "koffi@exemple.ci" },
    ]);
    essai.reponses[ESSAYER] = json([
      { nom: "Caisse", personnes: ["Awa", "Koffi"], nombre: 4 },
      { nom: "Direction", personnes: [], nombre: 0 },
    ]);
    await ouvrir();
    await cliquer("Régler Dépenses");
    fireEvent.change(groupe("Limite 1").getByLabelText("Montant jusqu'à"), {
      target: { value: "90000" },
    });
    remplir("Montant à essayer", "150 000");
    await choisirLien("Saisi par (vous, si rien n'est choisi)", /Koffi/);
    await cliquer("Essayer");
    const etapes = within(await screen.findByRole("list", { name: "Étapes de l'essai" }));
    expect(etapes.getAllByRole("listitem").map(({ textContent }) => textContent)).toEqual([
      "Caisse : Awa, Koffi et 2 autres",
      "Direction : personne. La demande resterait bloquée.",
    ]);
    const [premiere, ...suite] = CIRCUIT.tranches;
    expect(envoyes(ESSAYER)).toEqual([
      {
        tranches: [{ ...premiere, jusqu_a: "90000" }, ...suite],
        valeur: "150000",
        montant: null,
        compte: "koffi",
      },
    ]);
    await cliquer("Annuler");
    expect(envoyes(REGLER)).toEqual([]);
  });

  it("règle un circuit qui suit un choix et une somme", async () => {
    essai.reponses[CIRCUITS] = json({ circuits: [ACHATS_ET_SORTIES], roles: ROLES });
    essai.reponses[REGLER] = json(ACHATS_ET_SORTIES);
    await ouvrir();
    expect(screen.getByText("Personne ne valide encore : Travaux.")).toBeDefined();
    await cliquer("Régler Dépenses");
    expect(screen.getAllByRole("group").map((g) => g.querySelector("legend")?.textContent)).toEqual(
      expect.arrayContaining(["Cas 1, limite 1", "Cas 1, au-delà", "Cas 2"]),
    );
    // Le choix s'écrit une fois par cas. Celui d'un autre cas n'est plus à prendre.
    const choix = groupe("Cas 1, limite 1").getByLabelText<HTMLSelectElement>("Genre");
    expect([...choix.options].map(({ value }) => value)).toEqual(["", "achat", "travaux"]);
    expect(groupe("Cas 1, au-delà").queryByLabelText("Genre")).toBeNull();
    expect(groupe("Cas 1, au-delà").getByText("Genre : Achat")).toBeDefined();
    fireEvent.change(choix, { target: { value: "travaux" } });
    expect(groupe("Cas 1, au-delà").getByText("Genre : Travaux")).toBeDefined();
    // Une sortie a maintenant une limite, avant ses étapes de départ.
    fireEvent.click(groupe("Cas 2").getByRole("button", { name: "Ajouter une limite à ce cas" }));
    const limite = groupe("Cas 2, limite 1");
    fireEvent.change(limite.getByLabelText("Montant jusqu'à"), { target: { value: "5 000" } });
    fireEvent.change(limite.getByLabelText("Nom de l'étape"), { target: { value: "Caisse" } });
    fireEvent.click(limite.getByLabelText("Caisse"));
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toEqual([
        {
          version: 3,
          tranches: [
            { jusqu_a: "100000", valeur: "travaux", etapes: [CAISSE] },
            { jusqu_a: null, valeur: "travaux", etapes: [CAISSE, DIRECTION] },
            { jusqu_a: "5000", valeur: "sortie", etapes: [CAISSE] },
            { jusqu_a: null, valeur: "sortie", etapes: [DIRECTION] },
          ],
        },
      ]);
    });
  });

  it("essaie un choix avec sa somme, ou sans", async () => {
    essai.reponses[CIRCUITS] = json({ circuits: [ACHATS_ET_SORTIES], roles: ROLES });
    essai.reponses[ESSAYER] = [
      refus(422, "Un ou plusieurs champs ne conviennent pas.", {
        erreurs: [{ champ: "body.montant", message: "Remplissez-le." }],
      }),
      json([{ nom: "Direction", personnes: ["Mariam"], nombre: 1 }]),
    ];
    await ouvrir();
    await cliquer("Régler Dépenses");
    await cliquer("Essayer");
    expect(await screen.findByText("Remplissez-le.")).toBeDefined();
    const montant = screen.getByLabelText("Montant à essayer");
    expect(montant.getAttribute("aria-invalid")).toBe("true");
    remplir("Montant à essayer", "150 000");
    await cliquer("Essayer");
    await screen.findByRole("list", { name: "Étapes de l'essai" });
    const montants = envoyes(ESSAYER).map((corps) => (corps as { montant: unknown }).montant);
    expect(montants).toEqual([null, "150000"]);
  });

  it("règle un circuit qui suit une liste de choix", async () => {
    const choix = [
      { valeur: "achat", nom: "Achat" },
      { valeur: "voyage", nom: "Voyage" },
    ];
    essai.reponses[CIRCUITS] = circuits({
      champ: "Genre",
      choix,
      tranches: [{ jusqu_a: null, valeur: "achat", etapes: [CAISSE] }],
    });
    essai.reponses[REGLER] = json(CIRCUIT);
    await ouvrir();
    expect(screen.getByText("Personne ne valide encore : Voyage.")).toBeDefined();
    await cliquer("Régler Dépenses");
    // Un plafond n'a pas de sens sans montant.
    expect(screen.queryByRole("option", { name: "Jusqu'à un montant" })).toBeNull();
    await cliquer("Ajouter un cas");
    const cas = groupe("Cas 2");
    fireEvent.change(cas.getByLabelText("Genre"), { target: { value: "voyage" } });
    fireEvent.change(cas.getByLabelText("Nom de l'étape"), { target: { value: "Caisse" } });
    fireEvent.click(cas.getByLabelText("Caisse"));
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toEqual([
        {
          version: 3,
          tranches: ["achat", "voyage"].map((valeur) => ({
            jusqu_a: null,
            valeur,
            etapes: [CAISSE],
          })),
        },
      ]);
    });
  });

  it("repart d'une version d'avant, et le dit si un rôle n'existe plus", async () => {
    const ancienne: VersionDuCircuit = {
      numero: 2,
      tranches: [{ jusqu_a: null, valeur: null, etapes: [{ ...CAISSE, roles: ["parti"] }] }],
      noms: [{ id: "parti", nom: "Rôle supprimé" }],
      suivi: { ...SANS_SUIVI, ajoute_le: "2026-12-20T10:00:00Z", ajoute_par: "Mariam" },
    };
    essai.reponses["GET /api/validation/circuits/depenses/versions"] = json([
      { ...ancienne, numero: 4, tranches: CIRCUIT.tranches, noms: CIRCUIT.noms },
      ancienne,
    ]);
    essai.reponses[REGLER] = json(CIRCUIT);
    await ouvrir();
    await cliquer("Versions de Dépenses");
    expect(await screen.findByText(/Version 4, celle d'aujourd'hui/)).toBeDefined();
    expect(screen.getByText(/Caisse : Rôle supprimé\. Sa propre saisie : jamais/)).toBeDefined();
    await cliquer("Repartir de la version 2");
    const seule = groupe("Dans tous les cas");
    expect(seule.getByText(/n'existe plus/)).toBeDefined();
    fireEvent.click(seule.getByLabelText("Membre"));
    await cliquer("Enregistrer");
    await waitFor(() => {
      // La dernière version lue, et non celle que montrait la page.
      expect(envoyes(REGLER)).toEqual([
        {
          version: 4,
          tranches: [{ jusqu_a: null, valeur: null, etapes: [{ ...CAISSE, roles: ["membre"] }] }],
        },
      ]);
    });
  });

  it("compare les étapes proposées, puis les ouvre dans le réglage", async () => {
    const propose = {
      tranches: [
        {
          jusqu_a: null,
          valeur: null,
          etapes: [{ ...CAISSE, nom: "Contrôle", roles: ["membre"], comptes: [] }],
        },
      ],
      noms: [{ id: "membre", nom: "Membre" }],
      nouveau: true,
      absents: [],
    };
    essai.reponses[CIRCUITS] = circuits({ propose });
    essai.reponses[REGLER] = json(CIRCUIT);
    await ouvrir();
    expect(screen.getByText(/nouvelle version de l'application propose/)).toBeDefined();
    await cliquer("Comparer Dépenses");
    const region = (name: string) => within(screen.getByRole("region", { name }));
    expect(region("Chez vous aujourd'hui").getAllByRole("listitem").length).toBeGreaterThan(0);
    expect(region("Proposé par l'application").getByText(/^Contrôle : Membre\./)).toBeDefined();
    // Une personne choisie par le client ne serait plus dans les étapes proposées.
    expect(screen.getByText(/choisi des personnes vous-même : Mariam/)).toBeDefined();
    expect(screen.getByText(/déjà envoyé finit avec les étapes d'aujourd'hui/)).toBeDefined();
    await cliquer("Relire et reprendre ces étapes");
    expect(envoyes(REGLER)).toEqual([]);
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(envoyes(REGLER)).toEqual([{ version: CIRCUIT.version, tranches: propose.tranches }]);
    });
  });

  it("dit en petit ce que le client a déjà écarté, et quel rôle manque", async () => {
    const propose = { tranches: CIRCUIT.tranches, noms: [], nouveau: false, absents: [] };
    essai.reponses[CIRCUITS] = [
      circuits({ propose }),
      circuits({ propose: { ...propose, tranches: [], absents: ["Comptable"] } }),
    ];
    await ouvrir();
    expect(screen.getByText(/d'autres étapes que les vôtres/)).toBeDefined();
    await cliquer("Comparer Dépenses");
    await cliquer("Ne rien changer");
    expect(
      await screen.findByText(/avec le rôle « Comptable », que vous n'avez pas/),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Comparer Dépenses" })).toBeNull();
  });

  it("dit la panne, et que la personne ne règle aucun circuit", async () => {
    essai.reponses[CIRCUITS] = [
      refus(503, "La base ne répond pas."),
      json({ circuits: [], roles: [] }),
    ];
    render(
      <Connecte>
        <Preuve>
          <Circuits />
        </Preuve>
      </Connecte>,
    );
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Réessayer");
    expect(await screen.findByText(/le droit de régler aucun circuit/)).toBeDefined();
  });
});
