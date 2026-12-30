import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BarreDuCompte } from "@/components/barre-du-compte";
import { Installation } from "@/components/compte/installation";
import { Connecte } from "@/components/connecte";
import { MenuDuBas } from "@/components/menu-du-bas";
import type { Telephone } from "@/contrats/comptes";

import { COMPTE, essai, json, TELEPHONE, visiter } from "./fausse-api";

// À la place des modules du projet : ces tests passent quels qu'ils soient.
vi.mock("@/modules/registre", () => ({
  MODULES: [
    { adresse: "/clients/", titre: "Clients", droit: "clients.lire" },
    { adresse: "/coupes/", titre: "Coupes", droit: "coupes.lire", rubrique: "Salon" },
    { adresse: "/produits/", titre: "Produits", droit: "produits.lire", rubrique: "Réserve" },
    { adresse: "/rendez-vous/", titre: "Rendez-vous", droit: "rendez-vous.lire" },
    {
      adresse: "/ventes/",
      titre: "Ventes",
      droit: "ventes.lire",
      circuit: { regler: "ventes.regler" },
    },
  ],
}));

const TOUS = ["clients.lire", "coupes.lire", "produits.lire", "rendez-vous.lire", "ventes.lire"];

/**
 * Joue un appareil.
 *
 * @param appareil - Ce qu'il est.
 * @param appareil.etroit - Vrai pour un téléphone.
 * @param appareil.fenetre - Vrai si la page est dans la fenêtre de l'application installée.
 * @param appareil.nom - Ce que le navigateur dit de lui-même.
 * @param appareil.doigts - Nombre de doigts que l'écran suit.
 * @param appareil.chiffree - Faux si la page est en HTTP.
 */
function poser({ etroit = false, fenetre = false, nom = "", doigts = 0, chiffree = true }) {
  vi.stubGlobal("matchMedia", (question: string) => ({
    matches: question.includes("display-mode") ? fenetre : etroit,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
  vi.stubGlobal("isSecureContext", chiffree);
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(nom);
  Object.defineProperty(navigator, "maxTouchPoints", { value: doigts, configurable: true });
}

/**
 * Affiche des composants à une personne connectée.
 *
 * @param droits - Ses droits.
 * @param telephone - Les réglages du développeur.
 */
async function afficher(droits: string[] = [], telephone: Telephone | undefined = TELEPHONE) {
  essai.reponses["GET /api/session"] = json({
    manque: "rien",
    secours: false,
    compte: { ...COMPTE, droits },
    telephone,
  });
  visiter("/clients/");
  render(
    <Connecte>
      <BarreDuCompte />
      <Installation />
    </Connecte>,
  );
  await screen.findByRole("button", { name: "Se déconnecter" });
}

/**
 * Lit le menu.
 *
 * @returns Le texte de chaque lien et de chaque bouton.
 */
function menu(): (string | null)[] {
  const barre = screen.getByRole("navigation", { name: "Pages" });
  return [...barre.querySelectorAll("a, button")].map((lien) => lien.textContent);
}

beforeEach(() => {
  essai.reponses["GET /api/validation/demandes?nombre=1"] = json({
    total: 3,
    pages: 0,
    elements: [],
  });
});

describe("les menus d'un téléphone", () => {
  it("met les quatre premières pages du menu en bas, et le reste sous « Plus »", async () => {
    poser({ etroit: true });
    await afficher(TOUS);

    // Le nombre arrive après le menu. jsdom colle les mots de deux balises.
    await screen.findByRole("button", { name: /^Plus ?\(3\)$/ });
    expect(menu()).toEqual(["Accueil", "Clients", "Rendez-vous", "Ventes", "Plus (3)"]);
    expect(screen.getByRole("link", { name: "Clients" }).getAttribute("aria-current")).toBe("page");
    fireEvent.click(screen.getByRole("button", { name: /^Plus/ }));
    const fenetre = within(screen.getByRole("dialog", { name: "Autres pages" }));
    expect(fenetre.getAllByRole("link").map((lien) => lien.textContent)).toEqual([
      "Produits",
      "Coupes",
      "À valider (3)",
    ]);
  });

  it("suit le choix du développeur, puis complète", async () => {
    poser({ etroit: true });
    await afficher(TOUS, { installable: true, menus: ["/rendez-vous/", "/compte/"] });

    await screen.findByRole("button", { name: /^Plus ?\(3\)$/ });
    expect(menu()).toEqual(["Rendez-vous", "Mon compte", "Accueil", "Clients", "Plus (3)"]);
  });

  it("ne montre jamais une page interdite, même choisie", async () => {
    poser({ etroit: true });
    await afficher(["clients.lire"], { installable: true, menus: ["/ventes/", "/clients/"] });

    // Deux pages : rien à mettre sous « Plus ».
    expect(menu()).toEqual(["Clients", "Accueil"]);
  });

  it("garde le menu du haut sur un ordinateur, et partout si la fonction est éteinte", async () => {
    const entier = ["Accueil", "Clients", "Rendez-vous", "Ventes", "Produits", "Coupes"];
    poser({ etroit: false });
    await afficher(TOUS);
    await screen.findByRole("link", { name: /^À valider ?\(3\)$/ });
    expect(menu()).toEqual([...entier, "À valider (3)"]);
    expect(document.querySelector("[data-menu-du-bas]")).toBeNull();
  });

  it.each([{ installable: false, menus: [] }, undefined])("éteinte : %o", async (reglages) => {
    poser({ etroit: true });
    await afficher(TOUS, reglages ?? (null as unknown as Telephone));
    expect(document.querySelector("[data-menu-du-bas]")).toBeNull();
    expect(menu()).toContain("Ventes");
    expect(screen.queryByText("Installer l'application")).toBeNull();
  });

  it("dit au développeur qu'une adresse n'est à aucune page du menu", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const dire = vi.spyOn(console, "error").mockReturnValue();
    poser({});
    await afficher([], { installable: true, menus: ["/ventes/", "/vente/", "/aide/"] });
    // React l'écrit un peu après l'affichage, et peut y écrire aussi ses propres remarques.
    await waitFor(() => {
      const dites = dire.mock.calls.flat().map(String);
      expect(dites.filter((texte) => texte.startsWith("MENUS_DU_TELEPHONE"))).toEqual([
        expect.stringContaining("« /vente/ »"),
      ]);
    });
  });

  it.each(["Réservations de la salle des fêtes", "Ventes"])(
    "garde le nombre hors du nom que l'écran peut couper : %s",
    (titre) => {
      const longue = { adresse: "/salle/", titre };
      render(<MenuDuBas bas={[longue]} plus={[]} ici="/" nombre={() => 3} />);

      // Un lecteur d'écran dit le nom entier, puis le nombre.
      const lien = screen.getByRole("link", { name: new RegExp(`^${titre} ?\\(3\\)$`) });
      const nombre = within(lien).getByText("(3)");
      expect(within(lien).getByText(titre).contains(nombre)).toBe(false);
    },
  );

  it("ferme « Plus » avec Échap", async () => {
    poser({ etroit: true });
    await afficher(TOUS);
    fireEvent.click(screen.getByRole("button", { name: /^Plus/ }));
    fireEvent(screen.getByRole("dialog"), new Event("cancel", { cancelable: true }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

const ANDROID =
  "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/145.0 Mobile Safari/537.36";
const IPHONE =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) Version/19.1 Mobile Safari/604.1";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/19.1 Safari/605.1.15";
const FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:148.0) Gecko/20100101 Firefox/148.0";

describe("la carte « Installer l'application »", () => {
  it.each([
    ["un iPhone", { nom: IPHONE, doigts: 5 }, "Sur l'écran d'accueil"],
    ["un iPad, qui se dit Mac", { nom: MAC, doigts: 5 }, "Sur l'écran d'accueil"],
    ["un Mac", { nom: MAC }, "Ajouter au Dock"],
    ["un autre navigateur", { nom: FIREFOX }, "dans Chrome ou Edge"],
    ["une page en HTTP", { nom: ANDROID, chiffree: false }, "(HTTPS)"],
    ["Chrome, sans invitation", { nom: ANDROID }, "Déjà installée ?"],
    ["l'application elle-même", { nom: ANDROID, fenetre: true }, "est installée sur cet appareil"],
  ])("dit quoi faire : %s", async (_, appareil, dit) => {
    poser(appareil);
    await afficher();
    expect(screen.getByText((texte) => texte.includes(dit))).toBeDefined();
    expect(screen.queryByRole("button", { name: "Installer l'application" })).toBeNull();
  });

  it("ouvre la question du navigateur, puis dit que c'est fait", async () => {
    poser({ nom: ANDROID });
    const prompt = vi.fn(() => Promise.resolve());
    const invitation = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
      prompt,
      userChoice: Promise.resolve({ outcome: "accepted" }),
    });
    // Dès la première page, bien avant « Mon compte ».
    window.dispatchEvent(invitation);
    expect(invitation.defaultPrevented).toBe(true);
    await afficher();

    // eslint-disable-next-line @typescript-eslint/require-await -- act attend la suite
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Installer l'application" }));
    });

    expect(prompt).toHaveBeenCalledOnce();
    expect(await screen.findByText("L'application est installée sur cet appareil.")).toBeDefined();
  });
});
