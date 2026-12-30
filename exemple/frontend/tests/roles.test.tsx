import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Roles } from "@/components/roles/roles";
import type { DroitPerdu, ModuleDeDroits, RoleDuClient } from "@/contrats/roles";

import {
  cliquer,
  COMPTE,
  essai,
  json,
  plusTard,
  refus,
  remplir,
  vide,
  visiter,
} from "./fausse-api";

const MODULES: ModuleDeDroits[] = [
  {
    titre: "Utilisateurs",
    droits: [
      {
        nom: "roles.gerer",
        phrase: "Gérer les rôles",
        sensible: true,
        permis: true,
        portee: "fixe",
      },
    ],
  },
  {
    titre: "Factures",
    droits: [
      {
        nom: "factures.lire",
        phrase: "Voir les factures",
        sensible: false,
        permis: true,
        portee: "toutes",
      },
      {
        nom: "factures.regler",
        phrase: "Régler une facture",
        sensible: false,
        permis: false,
        portee: "toutes",
      },
    ],
  },
];
const ADMINISTRATEUR: RoleDuClient = {
  cle: "administrateur",
  nom: "Administrateur",
  fourni: true,
  droits: ["roles.gerer", "factures.lire", "factures.regler"],
  limites: [],
  comptes: 1,
  modifiable: false,
  version: 0,
  propose: null,
};
const CAISSE: RoleDuClient = {
  cle: "0198",
  nom: "Caisse",
  fourni: false,
  droits: ["factures.lire"],
  limites: [],
  comptes: 0,
  modifiable: true,
  version: 3,
  propose: null,
};

/** Trois personnes ne pourraient plus voir les factures. */
const PERTE: DroitPerdu = {
  phrase: "Voir les factures",
  reste: "rien",
  noms: ["Awa", "Koffi"],
  nombre: 3,
  moi: false,
  administrateurs_seuls: true,
};

const PRESENT = new Date().toISOString();

/** Affiche la page des rôles. */
function afficher() {
  visiter("/roles/");
  render(
    <Connecte>
      <BarreDuCompte />
      <Reserve droit="roles.gerer">
        <Preuve>
          <Roles />
        </Preuve>
      </Reserve>
    </Connecte>,
  );
}

/**
 * Trouve la ligne d'un rôle.
 *
 * @param nom - Nom du rôle.
 * @returns De quoi chercher dans la ligne.
 */
async function ligne(nom: string) {
  const titre = await screen.findByText(nom, { selector: "summary *" });
  const element = titre.closest("li");
  if (!element) throw new Error("ce rôle n'est pas dans la liste");
  return within(element);
}

/**
 * Dit quelles cases sont cochées.
 *
 * @returns Leurs textes.
 */
const cochees = () =>
  screen
    .getAllByRole<HTMLInputElement>("checkbox")
    .filter((coche) => coche.checked)
    .map((coche) => coche.value);

beforeEach(() => {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours: false,
    compte: { ...COMPTE, droits: ["roles.gerer"] },
  });
  essai.reponses["GET /api/roles"] = json([ADMINISTRATEUR, CAISSE]);
  essai.reponses["GET /api/droits"] = json(MODULES);
});

describe("Roles", () => {
  it("copie un rôle, sans les droits que l'on n'a pas", async () => {
    essai.reponses["POST /api/roles"] = [
      refus(409, "Un rôle porte déjà ce nom.", {
        erreurs: [{ champ: "body.nom", message: "Ce nom est pris." }],
      }),
      json({ cle: "0199" }),
    ];
    afficher();
    const fourni = await ligne("Administrateur");
    expect(fourni.queryByRole("button", { name: "Modifier" })).toBeNull();
    fourni.getByRole("button", { name: "Copier" }).click();

    const nom = await screen.findByLabelText<HTMLInputElement>("Nom du rôle");
    expect(nom.value).toBe("Administrateur (copie)");
    expect(cochees()).toEqual(["roles.gerer", "factures.lire"]);
    const interdite = screen.getByRole<HTMLInputElement>("checkbox", { name: /Régler/ });
    expect(interdite.disabled).toBe(true);
    expect(
      screen.getByRole("checkbox", { name: /Exige la double authentification/ }),
    ).toBeDefined();
    await cliquer("Enregistrer");
    expect(await screen.findByText("Ce nom est pris.")).toBeDefined();

    remplir("Nom du rôle", "Chef");
    screen.getByRole("checkbox", { name: /Gérer les rôles/ }).click();
    await cliquer("Enregistrer");
    expect(await screen.findByText("Rôle créé.")).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(essai.recues.findLast(([demande]) => demande === "POST /api/roles")?.[1]).toEqual({
      nom: "Chef",
      droits: ["factures.lire"],
      limites: [],
    });
  });

  it("modifie un rôle, et montre ce qui est vraiment enregistré", async () => {
    essai.reponses["POST /api/roles/0198/apercu"] = json([]);
    essai.reponses["PUT /api/roles/0198"] = vide;
    essai.reponses["GET /api/roles"] = [
      json([CAISSE]),
      // Un autre onglet a renommé le rôle juste après.
      json([{ ...CAISSE, nom: "Caisse du soir", droits: [] }]),
    ];
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    screen.getByRole("checkbox", { name: "Voir les factures" }).click();
    await cliquer("Enregistrer");
    const apres = await ligne("Caisse du soir");
    expect(apres.getByText("Ce rôle ne donne encore aucun droit.")).toBeDefined();
    expect(essai.recues.find(([demande]) => demande.startsWith("PUT"))?.[1]).toEqual({
      nom: "Caisse",
      droits: [],
      limites: [],
      version: 3,
    });
  });

  it("garde la fenêtre jusqu'à ce que la liste soit relue", async () => {
    essai.reponses["POST /api/roles/0198/apercu"] = json([]);
    essai.reponses["PUT /api/roles/0198"] = vide;
    const relue = plusTard(json([{ ...CAISSE, droits: [], version: 4 }]));
    essai.reponses["GET /api/roles"] = [json([CAISSE]), relue.reponse];
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    screen.getByRole("checkbox", { name: "Voir les factures" }).click();
    await cliquer("Enregistrer");
    await waitFor(() => {
      expect(essai.recues.filter(([demande]) => demande === "GET /api/roles")).toHaveLength(2);
    });
    // La liste montre encore les anciens droits : rouvrir le rôle maintenant les proposerait.
    expect(screen.queryByRole("dialog")).not.toBeNull();

    await relue.arriver();
    expect(await screen.findByText("Rôle modifié.")).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    expect(cochees()).toEqual([]);
  });

  it("dit qui perd quoi avant d'enregistrer, et garde la saisie si l'on renonce", async () => {
    essai.reponses["POST /api/roles/0198/apercu"] = json([PERTE]);
    essai.reponses["GET /api/roles"] = [
      json([CAISSE]),
      // Un collègue a enregistré entre-temps : la page le lit après le refus.
      json([{ ...CAISSE, version: 4 }]),
      json([{ ...CAISSE, version: 5 }]),
    ];
    essai.reponses["PUT /api/roles/0198"] = [
      refus(409, "Quelqu'un vient de changer ce rôle."),
      vide,
    ];
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    remplir("Nom du rôle", "Caisse du soir");
    screen.getByRole("checkbox", { name: "Voir les factures" }).click();
    await cliquer("Enregistrer");

    expect(
      await screen.findByText(
        /Awa, Koffi et 1 autre personne ne pourront plus\. Seuls les administrateurs/,
      ),
    ).toBeDefined();
    expect(essai.recues.some(([demande]) => demande.startsWith("PUT"))).toBe(false);
    await cliquer("Annuler");
    expect((await screen.findByLabelText<HTMLInputElement>("Nom du rôle")).value).toBe(
      "Caisse du soir",
    );
    expect(cochees()).toEqual([]);

    await cliquer("Enregistrer");
    await cliquer("Changer le rôle");
    expect((await screen.findByRole("alert")).textContent).toMatch("vient de changer");
    // On vérifie le rôle, puis on recommence.
    await cliquer("Annuler");
    await cliquer("Annuler");
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    await cliquer("Enregistrer");
    await cliquer("Changer le rôle");
    expect(await screen.findByText("Rôle modifié.")).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(essai.recues.findLast(([demande]) => demande.startsWith("PUT"))?.[1]).toMatchObject({
      version: 4,
    });
  });

  it.each(["sans perte", "avec une perte"])(
    "renonce au changement si l'on ferme pendant l'aperçu, %s",
    async (cas) => {
      const apercu = plusTard(json(cas === "sans perte" ? [] : [PERTE]));
      essai.reponses["POST /api/roles/0198/apercu"] = apercu.reponse;
      afficher();
      (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
      await screen.findByLabelText("Nom du rôle");
      await cliquer("Enregistrer");
      await cliquer("Annuler");
      await cliquer("Créer un rôle");
      remplir("Nom du rôle", "Guichet");
      await apercu.arriver();
      // Rien ne part, et la nouvelle saisie reste.
      expect(essai.recues.some(([demande]) => demande.startsWith("PUT"))).toBe(false);
      expect(screen.getByLabelText<HTMLInputElement>("Nom du rôle").value).toBe("Guichet");
    },
  );

  it("relit la liste quand l'aperçu est refusé", async () => {
    essai.reponses["GET /api/roles"] = [json([CAISSE]), json([])];
    essai.reponses["POST /api/roles/0198/apercu"] = refus(404, "Ce rôle n'existe pas, ou plus.");
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Modifier" }).click();
    await screen.findByLabelText("Nom du rôle");
    await cliquer("Enregistrer");
    expect((await screen.findByRole("alert")).textContent).toMatch("n'existe pas");
    await cliquer("Annuler");
    await waitFor(() => {
      expect(screen.queryByText("Caisse")).toBeNull();
    });
  });

  it("montre les versions d'un rôle, et revient à l'une d'elles", async () => {
    // La liste, elle, montre encore la version 3 : un collègue vient de faire la 4.
    essai.reponses["GET /api/roles/0198/versions"] = json([
      {
        numero: 4,
        nom: "Caisse",
        droits: ["factures.lire"],
        limites: [],
        le: PRESENT,
        auteur: "Awa",
      },
      { numero: 3, nom: "Guichet", droits: [], limites: [], le: PRESENT, auteur: null },
      {
        numero: 2,
        nom: "Guichet",
        droits: ["ancien", "roles.gerer"],
        limites: [],
        le: PRESENT,
        auteur: null,
      },
      { numero: 1, nom: "Caisse", droits: ["factures.lire"], limites: [], le: null, auteur: null },
    ]);
    essai.reponses["POST /api/roles/0198/apercu"] = [refus(403, "Un droit vous manque."), json([])];
    essai.reponses["PUT /api/roles/0198"] = vide;
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Versions" }).click();

    const versions = within(await screen.findByRole("list", { name: "Versions" }));
    const [derniere, milieu, , premiere] = versions
      .getAllByText(/^Version \d/)
      .map((titre) => titre.closest("li")?.textContent);
    expect(derniere).toMatch(
      /aujourd'hui.* par Awa.*Nom : Caisse, au lieu de Guichet.*Ajouté : Voir/,
    );
    expect(milieu).toMatch(/par l'application.*Retiré : ancien \(n'existe plus.*Retiré : Gérer/);
    // Y revenir ne changerait rien.
    expect(premiere).toMatch(/Déjà là.*Identique à celle d'aujourd'hui/);
    expect(versions.getAllByRole("button").map((bouton) => bouton.textContent)).toEqual([
      "Revenir à la version 3",
      "Revenir à la version 2",
    ]);
    await cliquer("Revenir à la version 2");
    // À côté du bouton, et non en haut d'une longue liste.
    expect((await versions.findByRole("alert")).textContent).toBe("Un droit vous manque.");
    await cliquer("Revenir à la version 2");
    expect(await screen.findByText("Rôle modifié.")).toBeDefined();
    // Le droit disparu de l'application ne peut pas revenir.
    expect(essai.recues.find(([demande]) => demande.startsWith("PUT"))?.[1]).toEqual({
      nom: "Guichet",
      droits: ["roles.gerer"],
      limites: [],
      version: 4,
    });
  });

  it("compare les droits proposés, et prévient si quelqu'un y perd", async () => {
    const propose = {
      droits: ["factures.regler", "roles.gerer"],
      limites: [{ droit: "factures.regler", portee: "siennes" as const }],
      nouveau: true,
    };
    essai.reponses["GET /api/roles"] = json([
      { ...CAISSE, droits: ["factures.lire", "roles.gerer"], propose },
    ]);
    essai.reponses["POST /api/roles/0198/apercu"] = [
      refus(403, "Un droit vous manque."),
      json([PERTE]),
    ];
    essai.reponses["PUT /api/roles/0198"] = vide;
    afficher();
    const caisse = await ligne("Caisse");
    expect(caisse.getByText(/· l'application propose d'autres droits/)).toBeDefined();
    caisse.getByRole("button", { name: "Comparer" }).click();
    const fenetre = within(await screen.findByRole("dialog"));
    expect(fenetre.getAllByRole("listitem").map((ligne) => ligne.textContent)).toEqual([
      "Ajouté : Régler une facture, seulement les siens",
      "Retiré : Voir les factures",
    ]);
    // Le navigateur met le curseur sur le premier : une touche Entrée de trop ne donne aucun droit.
    expect(fenetre.getAllByRole("button")[0]?.textContent).toBe("Ne rien changer");
    await cliquer("Prendre ces droits");
    expect((await fenetre.findByRole("alert")).textContent).toBe("Un droit vous manque.");
    await cliquer("Prendre ces droits");
    // Trois personnes y perdraient : la page le dit avant d'enregistrer.
    await cliquer("Changer le rôle");
    expect(await screen.findByText("Rôle modifié.")).toBeDefined();
    const { droits, limites } = propose;
    expect(essai.recues.find(([demande]) => demande.startsWith("PUT"))?.[1]).toEqual({
      nom: "Caisse",
      droits,
      limites,
      version: 3,
    });
  });

  it("dit en petit les droits que le client a déjà écartés", async () => {
    const propose = { droits: [], limites: [], nouveau: false };
    essai.reponses["GET /api/roles"] = json([{ ...CAISSE, propose }]);
    afficher();
    const caisse = await ligne("Caisse");
    expect(caisse.getByText(/d'autres droits que les vôtres/)).toBeDefined();
    expect(caisse.queryByText(/· l'application propose/)).toBeNull();
  });

  it("limite un droit à certains éléments, sous sa case", async () => {
    essai.reponses["GET /api/roles"] = json([
      { ...CAISSE, limites: [{ droit: "factures.lire", portee: "equipe" }] },
    ]);
    essai.reponses["POST /api/roles/0198/apercu"] = json([
      { ...PERTE, reste: "siennes", noms: ["Awa"], nombre: 1, administrateurs_seuls: false },
      { ...PERTE, reste: "equipe", administrateurs_seuls: false },
    ]);
    afficher();
    const caisse = await ligne("Caisse");
    expect(caisse.getByText("Voir les factures").textContent).toBe(
      "Voir les factures · ceux de son équipe",
    );
    caisse.getByRole("button", { name: "Modifier" }).click();
    const portee = await screen.findByLabelText<HTMLSelectElement>(
      "Pour quels éléments : Voir les factures",
    );
    expect(portee.value).toBe("equipe");
    // « Gérer les rôles » vaut toujours pour tout, et « Régler » n'est pas à soi.
    expect(screen.getAllByRole("combobox")).toHaveLength(1);
    fireEvent.change(portee, { target: { value: "siennes" } });
    await cliquer("Enregistrer");
    expect(
      await screen.findByText("Awa ne le pourra plus que pour ses propres éléments."),
    ).toBeDefined();
    expect(
      screen.getByText(
        "Awa, Koffi et 1 autre personne ne le pourront plus que pour les éléments de leur équipe.",
      ),
    ).toBeDefined();
    // Revenir à la saisie garde la portée choisie.
    await cliquer("Annuler");
    expect(
      (await screen.findByLabelText<HTMLSelectElement>("Pour quels éléments : Voir les factures"))
        .value,
    ).toBe("siennes");
    expect(essai.recues.findLast(([demande]) => demande.startsWith("POST"))?.[1]).toEqual({
      nom: "Caisse",
      droits: ["factures.lire"],
      limites: [{ droit: "factures.lire", portee: "siennes" }],
    });
  });

  it("copie un rôle sans donner plus que ce que l'on a", async () => {
    const [comptes, factures] = MODULES;
    essai.reponses["GET /api/droits"] = json([
      comptes,
      { ...factures, droits: factures?.droits.map((droit) => ({ ...droit, portee: "equipe" })) },
    ]);
    essai.reponses["POST /api/roles"] = json({ cle: "0199" });
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Copier" }).click();
    const portee = await screen.findByLabelText<HTMLSelectElement>(
      "Pour quels éléments : Voir les factures",
    );
    expect([...portee.options].map(({ value }) => value)).toEqual(["equipe", "siennes"]);
    await cliquer("Enregistrer");
    expect(await screen.findByText("Rôle créé.")).toBeDefined();
    expect(essai.recues.findLast(([demande]) => demande === "POST /api/roles")?.[1]).toMatchObject({
      limites: [{ droit: "factures.lire", portee: "equipe" }],
    });
  });

  it("revient aux limites d'une version", async () => {
    const version = { nom: "Caisse", droits: ["factures.lire"], le: PRESENT, auteur: "Awa" };
    essai.reponses["GET /api/roles/0198/versions"] = json([
      { ...version, numero: 3, limites: [] },
      { ...version, numero: 2, limites: [{ droit: "factures.lire", portee: "equipe" }] },
      {
        ...version,
        numero: 1,
        // Ce droit se limitait, et ne se limite plus.
        droits: ["factures.lire", "roles.gerer"],
        limites: [{ droit: "roles.gerer", portee: "siennes" }],
      },
    ]);
    essai.reponses["POST /api/roles/0198/apercu"] = json([]);
    essai.reponses["PUT /api/roles/0198"] = vide;
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Versions" }).click();
    const versions = within(await screen.findByRole("list", { name: "Versions" }));
    expect(
      versions.getByText("Voir les factures : tous les éléments, au lieu de ceux de son équipe"),
    ).toBeDefined();
    expect(versions.getByText("Gérer les rôles, seulement les siens")).toBeDefined();
    for (const [bouton, limites] of [
      ["Revenir à la version 2", [{ droit: "factures.lire", portee: "equipe" }]],
      ["Revenir à la version 1", []],
    ] as const) {
      if (!screen.queryByRole("dialog"))
        (await ligne("Caisse")).getByRole("button", { name: "Versions" }).click();
      await screen.findByRole("button", { name: bouton });
      await cliquer(bouton);
      await screen.findByText("Rôle modifié.");
      expect(essai.recues.findLast(([demande]) => demande.startsWith("PUT"))?.[1]).toMatchObject({
        limites,
      });
    }
  });

  it("supprime un rôle que personne n'a", async () => {
    essai.reponses["DELETE /api/roles/0198"] = [refus(409, "Une personne a encore ce rôle."), vide];
    essai.reponses["GET /api/roles"] = [json([CAISSE]), json([CAISSE]), json([])];
    afficher();
    (await ligne("Caisse")).getByRole("button", { name: "Supprimer" }).click();
    const fenetre = within(await screen.findByRole("dialog"));
    fenetre.getByRole("button", { name: "Supprimer" }).click();
    expect((await fenetre.findByRole("alert")).textContent).toMatch("encore ce rôle");
    fenetre.getByRole("button", { name: "Supprimer" }).click();
    expect(await screen.findByText("Rôle supprimé.")).toBeDefined();
    await waitFor(() => {
      expect(screen.queryByText("Caisse")).toBeNull();
      expect(document.activeElement?.textContent).toBe("Créer un rôle");
    });
  });

  it("dit pourquoi un rôle ne se supprime ou ne se modifie pas", async () => {
    essai.reponses["GET /api/roles"] = json([
      { ...CAISSE, comptes: 2 },
      { ...CAISSE, cle: "0199", nom: "Direction", modifiable: false },
    ]);
    afficher();
    const caisse = await ligne("Caisse");
    expect(caisse.getByText("2 personnes")).toBeDefined();
    expect(caisse.queryByRole("button", { name: "Supprimer" })).toBeNull();
    const direction = await ligne("Direction");
    expect(direction.getByText(/vous ne pouvez pas le modifier/)).toBeDefined();
    expect(direction.queryByRole("button", { name: "Modifier" })).toBeNull();
  });

  it("dit la panne, et permet de réessayer", async () => {
    essai.reponses["GET /api/roles"] = [refus(503, "La base ne répond pas."), json([CAISSE])];
    afficher();
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Réessayer");
    expect(await ligne("Caisse")).toBeDefined();
  });

  it("ne montre dans la barre que les pages permises", async () => {
    afficher();
    const barre = within(await screen.findByRole("navigation", { name: "Pages" }));
    expect(barre.getAllByRole("link").map((lien) => lien.textContent)).toEqual([
      "Accueil",
      "Rôles",
    ]);
  });
});
