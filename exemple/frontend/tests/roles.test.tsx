import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Roles } from "@/components/roles/roles";
import type { ModuleDeDroits, RoleDuClient } from "@/contrats/roles";

import { cliquer, COMPTE, essai, json, refus, remplir, vide, visiter } from "./fausse-api";

const MODULES: ModuleDeDroits[] = [
  {
    titre: "Utilisateurs",
    droits: [{ nom: "roles.gerer", phrase: "Gérer les rôles", sensible: true, permis: true }],
  },
  {
    titre: "Factures",
    droits: [
      { nom: "factures.lire", phrase: "Voir les factures", sensible: false, permis: true },
      { nom: "factures.regler", phrase: "Régler une facture", sensible: false, permis: false },
    ],
  },
];
const ADMINISTRATEUR: RoleDuClient = {
  cle: "administrateur",
  nom: "Administrateur",
  fourni: true,
  droits: ["roles.gerer", "factures.lire", "factures.regler"],
  comptes: 1,
  modifiable: false,
};
const CAISSE: RoleDuClient = {
  cle: "0198",
  nom: "Caisse",
  fourni: false,
  droits: ["factures.lire"],
  comptes: 0,
  modifiable: true,
};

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
    });
  });

  it("modifie un rôle, et montre ce qui est vraiment enregistré", async () => {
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
    });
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
