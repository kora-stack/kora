import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Connecte } from "@/components/connecte";
import { Ligne, Liste, useFenetres } from "@/components/liste";
import { Button } from "@/components/ui/button";
import { Coche, Formulaire } from "@/components/ui/formulaire";
import { ErreurApi } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";

import {
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  plusTard,
  refus,
  remplir,
  SANS_SUIVI,
  visiter,
} from "./fausse-api";

// Comme Next : l'adresse telle qu'elle est au moment de l'affichage.
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(location.search),
}));

const PREMIERE = "GET /api/essais?page=1";
const SECONDE = "GET /api/essais?page=2";

/**
 * Prépare une page de la liste.
 *
 * @param elements - Les éléments de cette page.
 * @param total - Nombre d'éléments, toutes pages comprises.
 * @param pages - Nombre de pages.
 * @returns De quoi fabriquer la réponse.
 */
const page = (elements: string[], total = elements.length, pages = total && 1) =>
  json({ total, pages, elements });

/**
 * Donne la liste à afficher.
 *
 * @param lectures - Nombre à changer pour la relire.
 * @returns La liste, sous une personne connectée.
 */
const liste = (lectures = 0) => (
  <Connecte>
    <Liste<string>
      adresse="/api/essais"
      titre="Essais"
      vide="Aucun essai."
      recherche="Chercher un nom"
      actions={<Button>Ajouter un essai</Button>}
      lectures={lectures}
    >
      {(nom) => <li key={nom}>{nom}</li>}
    </Liste>
  </Connecte>
);

/**
 * Donne les pages demandées à l'API.
 *
 * @returns Les demandes, dans l'ordre.
 */
const demandes = () =>
  essai.recues.map(([demande]) => demande).filter((demande) => demande.includes("/api/essais"));

/**
 * Donne la phrase qui dit ce que la liste contient.
 *
 * @returns La phrase.
 */
const etat = () => screen.getByRole("status").textContent;

describe("L'export d'une liste", () => {
  // Le filtre de la page part avec : sinon, le fichier donnerait aussi ce qu'elle cache.
  const EXPORT = "POST /api/essais/export?etat=ouvert";
  const enregistres: string[] = [];

  /** Affiche une liste que la personne peut exporter. */
  function afficher() {
    enregistres.length = 0;
    // jsdom n'enregistre pas de fichier.
    URL.createObjectURL = () => "blob:essai";
    URL.revokeObjectURL = () => undefined;
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      enregistres.push(this.download);
    });
    vi.setSystemTime(new Date(2026, 0, 5, 23, 30));
    render(
      <Connecte>
        <Liste<string>
          adresse="/api/essais?etat=ouvert"
          titre="Essais"
          vide="Aucun essai."
          recherche="Chercher un nom"
          exporter
          lectures={0}
        >
          {(nom) => <li key={nom}>{nom}</li>}
        </Liste>
      </Connecte>,
    );
  }

  afterEach(() => {
    vi.useRealTimers();
  });

  it("donne ce que la recherche a trouvé, dans un fichier daté", async () => {
    essai.reponses["GET /api/essais?etat=ouvert&page=1"] = page(["Awa", "Koffi"]);
    essai.reponses["GET /api/essais?etat=ouvert&page=1&recherche=Awa"] = page(["Awa"]);
    essai.reponses[EXPORT] = () => new Response("fichier");
    afficher();
    await screen.findByText("Koffi");
    remplir("Chercher un nom", "Awa");
    await cliquer("Exporter");
    await waitFor(() => {
      expect(etat()).toContain("dans vos téléchargements");
    });
    expect(enregistres).toEqual(["Essais 2026-01-05.xlsx"]);
    expect(essai.recues.filter(([demande]) => demande === EXPORT)).toEqual([
      [EXPORT, { recherche: "Awa" }],
    ]);
    // Le message ne vaut plus pour une autre recherche.
    remplir("Chercher un nom", "");
    expect(etat()).not.toContain("téléchargements");
  });

  it("dit pourquoi le fichier n'a pas pu se faire", async () => {
    essai.reponses["GET /api/essais?etat=ouvert&page=1"] = page(["Awa"]);
    essai.reponses[EXPORT] = refus(422, "Cette liste a 12 430 éléments.");
    afficher();
    await cliquer("Exporter");
    expect((await screen.findByRole("alert")).textContent).toBe("Cette liste a 12 430 éléments.");
    expect(enregistres).toEqual([]);
    // Elle a cherché : l'erreur ne parle plus de ce qui est à l'écran.
    essai.reponses["GET /api/essais?etat=ouvert&page=1&recherche=Awa"] = page(["Awa"]);
    remplir("Chercher un nom", "Awa");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("n'est proposé qu'à qui en a le droit", async () => {
    essai.reponses[PREMIERE] = page(["Awa"]);
    render(liste());
    await screen.findByText("Awa");
    expect(screen.queryByRole("button", { name: "Exporter" })).toBeNull();
  });
});

describe("Liste", () => {
  it("dit qu'elle est vide, sans proposer de pages", async () => {
    essai.reponses[PREMIERE] = page([]);
    render(liste());
    expect(await screen.findByText("Aucun essai.")).toBeDefined();
    expect(screen.getByRole("button", { name: "Ajouter un essai" })).toBeDefined();
    expect(screen.queryByRole("list")).toBeNull();
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("passe d'une page à l'autre, sans sortir de la liste", async () => {
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = page(["deux"], 51, 2);
    render(liste());
    expect(await screen.findByText("51 éléments, page 1 sur 2")).toBeDefined();
    await cliquer("Précédente");
    await cliquer("Suivante");
    expect(await screen.findByText("deux")).toBeDefined();
    await cliquer("Suivante");
    await cliquer("Précédente");
    expect(await screen.findByText("un")).toBeDefined();
    expect(demandes()).toEqual([PREMIERE, SECONDE, PREMIERE]);
  });

  it("va à la page écrite, et à la dernière si elle est plus loin", async () => {
    essai.reponses[PREMIERE] = page(["un"], 201, 5);
    for (const numero of [4, 5])
      essai.reponses[`GET /api/essais?page=${String(numero)}`] = page([String(numero)], 201, 5);
    render(liste());
    await screen.findByText("un");
    const champ = screen.getByLabelText<HTMLInputElement>("Page");
    remplir("Page", "4");
    fireEvent.submit(champ);
    expect(await screen.findByText("4")).toBeDefined();
    remplir("Page", "900");
    fireEvent.blur(champ);
    expect(await screen.findByText("5")).toBeDefined();
    // Pas de deuxième lecture pour la page où l'on est.
    for (const faux of ["", "0", "-2", "deux", "5"]) {
      remplir("Page", faux);
      fireEvent.blur(champ);
      expect(champ.value).toBe("5");
    }
    expect(demandes()).toHaveLength(3);
    expect(location.search).toBe("?page=5");
  });

  it("ne saute pas la page écrite, si l'on clique ensuite sur un bouton", async () => {
    essai.reponses[PREMIERE] = page(["un"], 201, 5);
    essai.reponses["GET /api/essais?page=3"] = page(["trois"], 201, 5);
    render(liste());
    await screen.findByText("un");
    remplir("Page", "3");
    // Ce que fait un vrai clic : le bouton est touché, le champ perd le curseur, puis le clic arrive.
    const suivante = screen.getByRole("button", { name: "Suivante" });
    fireEvent.pointerDown(suivante);
    fireEvent.blur(screen.getByLabelText("Page"));
    fireEvent.click(suivante);
    expect(await screen.findByText("trois")).toBeDefined();
    expect(demandes()).toEqual([PREMIERE, "GET /api/essais?page=3"]);
  });

  it("annule la saisie d'un numéro avec Échap", async () => {
    essai.reponses[PREMIERE] = page(["un"], 201, 5);
    render(liste());
    await screen.findByText("un");
    const champ = screen.getByLabelText<HTMLInputElement>("Page");
    remplir("Page", "3");
    fireEvent.keyDown(champ, { key: "Escape" });
    fireEvent.blur(champ);
    expect(champ.value).toBe("1");
    expect(demandes()).toEqual([PREMIERE]);
  });

  it("montre tout de suite la page demandée, et la redemande après une panne", async () => {
    const lente = plusTard(page(["deux"], 51, 2));
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = [refus(503, "La base ne répond pas."), lente.reponse];
    render(liste());
    await screen.findByText("un");
    const champ = screen.getByLabelText<HTMLInputElement>("Page");
    await cliquer("Suivante");
    await screen.findByRole("alert");
    expect(champ.value).toBe("1");
    remplir("Page", "2");
    fireEvent.submit(champ);
    await lente.arriver();
    expect(await screen.findByText("deux")).toBeDefined();
    expect(champ.value).toBe("2");
  });

  it("garde la première ligne à l'écran quand leur nombre change", async () => {
    visiter("/essais/?page=3&vue=mois#bas");
    essai.reponses["GET /api/essais?page=3"] = page(["cent un"], 201, 5);
    essai.reponses["GET /api/essais?page=6&nombre=20"] = page(["cent un", "suite"], 201, 11);
    essai.reponses["GET /api/essais?page=2&nombre=100"] = page(["cent un", "fin"], 201, 3);
    render(liste());
    await screen.findByText("cent un");
    const choix = screen.getByLabelText<HTMLSelectElement>("Lignes par page");
    expect(choix.value).toBe("50");
    fireEvent.change(choix, { target: { value: "20" } });
    await screen.findByText("suite");
    fireEvent.change(choix, { target: { value: "100" } });
    await screen.findByText("fin");
    // Le reste de l'adresse n'est pas à la liste.
    expect(location.search).toBe("?page=2&vue=mois&lignes=100");
    expect(location.hash).toBe("#bas");
  });

  it("ne propose le nombre de lignes que s'il change quelque chose", async () => {
    essai.reponses[PREMIERE] = [page(["un"], 20), page(["un"], 21)];
    const { rerender } = render(liste());
    await screen.findByText("20 éléments");
    expect(screen.queryByLabelText("Lignes par page")).toBeNull();
    rerender(liste(1));
    await screen.findByText("21 éléments");
    expect(screen.getByLabelText("Lignes par page")).toBeDefined();
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("n'écrit pas la recherche dans l'adresse, et revient à sa page en l'effaçant", async () => {
    visiter("/essais/?page=2");
    essai.reponses[SECONDE] = page(["deux"], 51, 2);
    essai.reponses[`${PREMIERE}&recherche=awa`] = page(["awa"], 60, 2);
    essai.reponses[`${SECONDE}&recherche=awa`] = page(["awa bis"], 60, 2);
    render(liste());
    await screen.findByText("deux");
    remplir("Chercher un nom", "awa");
    await screen.findByText("awa");
    await cliquer("Suivante");
    await screen.findByText("awa bis");
    expect(location.search).toBe("?page=2");
    remplir("Chercher un nom", "");
    expect(await screen.findByText("deux")).toBeDefined();
  });

  it("suit l'adresse, quand le menu mène à la même page", async () => {
    visiter("/essais/?page=2");
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = page(["deux"], 51, 2);
    const { rerender } = render(liste());
    await screen.findByText("deux");
    location.search = "";
    rerender(liste());
    expect(await screen.findByText("un")).toBeDefined();
  });

  it("revient à la dernière page qui reste, quand la sienne s'est vidée", async () => {
    essai.reponses[PREMIERE] = [page(["un"], 51, 2), page(["un"], 50, 1)];
    essai.reponses[SECONDE] = [page(["deux"], 51, 2), page([], 50, 1)];
    const { rerender } = render(liste());
    await cliquer("Suivante");
    await screen.findByText("deux");
    rerender(liste(1));
    expect(await screen.findByText("un")).toBeDefined();
    expect(screen.getByRole("status").textContent).toBe("50 éléments");
    expect(screen.queryByRole("navigation")).toBeNull();
  });

  it("cherche une fois la frappe finie, depuis la première page", async () => {
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = page(["deux"], 51, 2);
    essai.reponses[`${PREMIERE}&recherche=zo%C3%A9+%26`] = page([]);
    render(liste());
    await cliquer("Suivante");
    await screen.findByText("deux");
    for (const tape of ["z", "zo", "zoé &"]) remplir("Chercher un nom", tape);
    expect(await screen.findByText("Rien ne correspond à cette recherche.")).toBeDefined();
    expect(demandes()).toEqual([PREMIERE, SECONDE, `${PREMIERE}&recherche=zo%C3%A9+%26`]);
  });

  it("ne se dit jamais vide pendant que la recherche s'efface", async () => {
    const lente = plusTard(page(["un"]));
    essai.reponses[PREMIERE] = [page(["un"]), lente.reponse];
    essai.reponses[`${PREMIERE}&recherche=z`] = page([]);
    render(liste());
    await screen.findByText("un");
    remplir("Chercher un nom", "z");
    await screen.findByText("Rien ne correspond à cette recherche.");
    remplir("Chercher un nom", "");
    expect(screen.getByRole("status").textContent).toBe("Rien ne correspond à cette recherche.");
    await lente.arriver();
    expect(screen.getByRole("status").textContent).toBe("1 élément");
  });

  it("ne se dit plus vide dès qu'un élément vient d'être ajouté", async () => {
    const lente = plusTard(page(["un"]));
    essai.reponses[PREMIERE] = [page([]), lente.reponse];
    const { rerender } = render(liste());
    await screen.findByText("Aucun essai.");
    rerender(liste(1));
    expect(screen.queryByText("Aucun essai.")).toBeNull();
    await lente.arriver();
    expect(screen.getByRole("status").textContent).toBe("1 élément");
  });

  it("nomme la page qu'elle montre, pas celle qui n'arrive pas", async () => {
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = refus(503, "La base ne répond pas.");
    render(liste());
    await cliquer("Suivante");
    await screen.findByRole("alert");
    expect(screen.getByText("un")).toBeDefined();
    expect(screen.getByLabelText<HTMLInputElement>("Page").value).toBe("1");
    expect(etat()).toBe("51 éléments, page 1 sur 2");
  });

  it("garde la dernière demande, même si une plus ancienne répond après", async () => {
    const lente = plusTard(page(["ancien"]));
    essai.reponses[PREMIERE] = page(["un"]);
    essai.reponses[`${PREMIERE}&recherche=a`] = lente.reponse;
    essai.reponses[`${PREMIERE}&recherche=b`] = page(["nouveau"]);
    render(liste());
    await screen.findByText("un");
    remplir("Chercher un nom", "a");
    await waitFor(() => {
      expect(demandes()).toHaveLength(2);
    });
    remplir("Chercher un nom", "b");
    await screen.findByText("nouveau");
    await lente.arriver();
    expect(screen.getByText("nouveau")).toBeDefined();
    expect(screen.queryByText("ancien")).toBeNull();
  });

  it("dit la panne, et permet de réessayer", async () => {
    essai.reponses[PREMIERE] = [refus(503, "La base ne répond pas."), page(["un"])];
    render(liste());
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Réessayer");
    expect(await screen.findByText("un")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("1 élément");
    await act(() => Promise.resolve());
  });
});

/** Gestes que l'essai de `useFenetres` fait aboutir quand il veut. */
type Fenetres = ReturnType<typeof useFenetres<string>>;

/**
 * Affiche une liste et ses fenêtres.
 *
 * @param reglages - Réglages de `useFenetres`.
 * @returns Les fenêtres, telles que le dernier affichage les donne.
 */
async function avecFenetres(reglages?: Parameters<typeof useFenetres>[0]) {
  essai.reponses[PREMIERE] = page(["un"]);
  essai.reponses[`${PREMIERE}&recherche=u`] = page(["un"]);
  const rendues: Fenetres[] = [];
  /**
   * Liste et ses fenêtres, réduites à leur nom.
   *
   * @returns L'essai.
   */
  function Essai() {
    const fenetres = useFenetres<string>(reglages);
    rendues.push(fenetres);
    const { ouverte, liste: suite } = fenetres;
    return (
      <Connecte>
        <Liste<string>
          adresse="/api/essais"
          titre="Essais"
          vide="Aucun essai."
          recherche="Chercher un nom"
          {...suite}
        >
          {(nom) => <li key={nom}>{nom}</li>}
        </Liste>
        {ouverte && (
          <p role="note">{`${ouverte.genre} ${("element" in ouverte && ouverte.element) || "nouveau"}`}</p>
        )}
      </Connecte>
    );
  }
  render(<Essai />);
  await screen.findByText("un");
  return () => {
    const derniere = rendues.at(-1);
    if (!derniere) throw new Error("rien n'est affiché");
    return derniere;
  };
}

describe("useFenetres", () => {
  it("ouvre la saisie que l'adresse demande, une seule fois", async () => {
    visiter("/essais/?vue=mois&ajouter#bas");
    const fenetres = await avecFenetres({ ajouter: true });
    expect(screen.getByRole("note").textContent).toBe("saisie nouveau");
    // Le reste de l'adresse n'est pas à elle.
    expect(location.search + location.hash).toBe("?vue=mois#bas");
    act(() => {
      fenetres().fermer();
    });
    expect(screen.queryByRole("note")).toBeNull();
    // Le bouton de l'accueil n'est plus là pour reprendre le curseur.
    expect(document.activeElement).toBe(screen.getByRole("status"));
    // Un lien de cette même page peut la demander encore.
    visiter("/essais/?ajouter");
    act(() => {
      fenetres().fermer();
    });
    expect(screen.getByRole("note").textContent).toBe("saisie nouveau");
  });

  it("montre toute la liste après un ajout, pas après une modification ou un abandon", async () => {
    const seul = "?voir=0198c0de-0000-7000-8000-000000000001";
    for (const [ouverte, annonce, attendu] of [
      [{ genre: "saisie" }, undefined, seul],
      [{ genre: "saisie", element: "un" }, "C'est enregistré.", seul],
      [{ genre: "saisie" }, "C'est enregistré.", ""],
    ] as const) {
      visiter("/essais/");
      const fenetres = await avecFenetres();
      history.replaceState(null, "", `/essais/${seul}`);
      act(() => {
        fenetres().ouvrir(ouverte);
      });
      act(() => {
        fenetres().fermer(annonce);
      });
      expect(location.search).toBe(attendu);
      cleanup();
    }
  });

  it("ignore cette demande sans le droit d'ajouter", async () => {
    visiter("/essais/?ajouter");
    await avecFenetres({ ajouter: false });
    expect(screen.queryByRole("note")).toBeNull();
    expect(location.search).toBe("");
  });

  it("ne remplace pas une fenêtre ouverte par un élément lu trop tard", async () => {
    const fenetres = await avecFenetres();
    act(() => {
      fenetres().ouvrir({ genre: "saisie", element: "beta" });
    });
    act(() => {
      fenetres().ouvrir({ genre: "saisie", element: "alpha" });
    });
    expect(screen.getByRole("note").textContent).toBe("saisie beta");
  });

  it("ne ferme que la sienne, quand un envoi finit trop tard", async () => {
    const fenetres = await avecFenetres();
    act(() => {
      fenetres().ouvrir({ genre: "saisie" });
    });
    const premiere = fenetres();
    act(() => {
      premiere.fermer();
    });
    act(() => {
      fenetres().ouvrir({ genre: "saisie", element: "beta" });
    });
    act(() => {
      premiere.fermer("C'est enregistré.");
    });
    expect(screen.getByRole("note").textContent).toBe("saisie beta");
  });

  it("annonce chaque geste une fois, jusqu'au suivant", async () => {
    const fenetres = await avecFenetres();
    for (const annonce of ["C'est enregistré.", "C'est enregistré."]) {
      act(() => {
        fenetres().ouvrir({ genre: "saisie" });
      });
      expect(etat()).toBe("1 élément");
      act(() => {
        fenetres().fermer(annonce);
      });
      expect(etat()).toBe("C'est enregistré. 1 élément");
    }
    remplir("Chercher un nom", "u");
    expect(etat()).toBe("1 élément");
    await waitFor(() => {
      expect(demandes().at(-1)).toContain("recherche=u");
    });
  });

  it("n'annonce plus un geste passé quand la personne change de page", async () => {
    const fenetres = await avecFenetres();
    essai.reponses[PREMIERE] = page(["un"], 51, 2);
    essai.reponses[SECONDE] = page(["deux"], 51, 2);
    act(() => {
      fenetres().fermer("C'est enregistré.");
    });
    await screen.findByText("C'est enregistré. 51 éléments, page 1 sur 2");
    await cliquer("Suivante");
    expect(await screen.findByText("51 éléments, page 2 sur 2")).toBeDefined();
  });

  it("place le curseur sur l'annonce, quand le bouton est parti avec la ligne", async () => {
    const fenetres = await avecFenetres();
    act(() => {
      fenetres().ouvrir({ genre: "suppression", element: "un" });
    });
    act(() => {
      fenetres().retirer("C'est supprimé.");
    });
    expect(screen.queryByRole("note")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("status"));
    await act(() => Promise.resolve());
  });
});

describe("Ligne", () => {
  it("montre les champs remplis, et aucun bouton sans le droit", () => {
    render(
      <Ligne
        nom="F-1"
        details={[
          ["Client", null],
          ["Montant", "0"],
        ]}
      />,
    );
    expect(screen.getByText("F-1")).toBeDefined();
    expect(screen.getAllByRole("term").map((terme) => terme.textContent)).toEqual(["Montant :"]);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("ne montre que le début d'un texte long, puis tout à la demande", async () => {
    const texte = "un\ndeux\ntrois\nquatre";
    render(<Ligne nom="F-1" details={[["Remarque", texte, "long"]]} />);
    const montre = () => screen.getByText(/quatre/);
    expect(montre().textContent).toBe(texte);
    expect(montre().className).toContain("line-clamp-3");
    await cliquer("Lire la suite : Remarque");
    expect(montre().className).not.toContain("line-clamp-3");
    const bouton = screen.getByRole("button", { name: "Réduire : Remarque" });
    expect(bouton.getAttribute("aria-expanded")).toBe("true");
    await cliquer("Réduire : Remarque");
    expect(montre().className).toContain("line-clamp-3");
  });

  it("ne propose pas de lire la suite d'un texte long qui tient", () => {
    render(
      <Ligne
        nom="F-1"
        details={[
          ["Remarque", "un\ndeux\ntrois", "long"],
          ["Suite", null, "long"],
        ]}
      />,
    );
    expect(screen.getAllByRole("term").map((terme) => terme.textContent)).toEqual(["Remarque :"]);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("dit où en est l'élément d'un module qui suit un circuit", async () => {
    const ouvrir = vi.fn();
    const details = [["Montant", "0"]] as const;
    render(<Ligne nom="F-1" details={[...details]} validation={{ etat: "À valider", ouvrir }} />);
    const lus = screen.getAllByRole("definition").map(({ textContent }) => textContent);
    expect(lus).toEqual(["0", "À valider"]);
    await cliquer("Validation de F-1");
    expect(ouvrir).toHaveBeenCalledOnce();
  });

  it("ouvre le document à imprimer dans un autre onglet", () => {
    const { rerender } = render(
      <Ligne nom="Awa Koné" details={[]} imprimer="/api/patients/7/pdf" />,
    );
    const lien = screen.getByRole("link", { name: "Imprimer Awa Koné (nouvel onglet)" });
    expect(lien.getAttribute("href")).toBe("/api/patients/7/pdf");
    expect(lien.getAttribute("target")).toBe("_blank");
    rerender(<Ligne nom="Awa Koné" details={[]} />);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("dit qui a ajouté l'élément, s'il le sait", () => {
    const suivi = { ...SANS_SUIVI, ajoute_le: "2020-01-03T10:00:00Z", ajoute_par: "Awa" };
    const { rerender } = render(<Ligne nom="F-1" details={[]} suivi={suivi} feminin />);
    expect(screen.getByText(/^Ajoutée par Awa le 3 janvier 2020 à /)).toBeDefined();
    rerender(<Ligne nom="F-1" details={[]} suivi={{ ...suivi, ajoute_le: null }} />);
    expect(screen.queryByText(/Ajouté/)).toBeNull();
  });

  it.each([
    [["journal.lire"], true],
    [["roles.gerer"], false],
  ])("mène à l'histoire de l'élément qui a le droit %o : %o", async (droits, attendu) => {
    essai.reponses["GET /api/session"] = json({ ...CONNECTEE, compte: { ...COMPTE, droits } });
    render(
      <Connecte>
        <ul>
          <Ligne id="a b" nom="F-1" details={[]} />
          <Ligne nom="F-2" details={[]} />
        </ul>
      </Connecte>,
    );
    await screen.findByText("F-1");
    const liens = screen.queryAllByRole("link").map((lien) => lien.getAttribute("href"));
    // Next n'ajoute la barre finale qu'une fois le front compilé.
    expect(liens).toEqual(attendu ? [expect.stringMatching(/^\/journal\/?\?fiche=a%20b$/)] : []);
    expect(screen.queryByRole("link", { name: "Histoire de F-1" }) !== null).toBe(attendu);
  });

  it("dit pourquoi l'élément ne s'ouvre pas", async () => {
    const supprimer = vi.fn();
    const modifier = () => Promise.reject(new ErreurApi("Il n'existe plus."));
    render(<Ligne nom="F-1" details={[]} modifier={modifier} supprimer={supprimer} />);
    await cliquer("Modifier F-1");
    expect((await screen.findByRole("alert")).textContent).toBe("Il n'existe plus.");
    await cliquer("Supprimer F-1");
    expect(supprimer).toHaveBeenCalledOnce();
  });
});

describe("un élément choisi dans la recherche rapide", () => {
  const ID = "0198c0de-0000-7000-8000-000000000001";
  const SEUL = `GET /api/essais/${ID}`;
  const PHRASE = "Seul l'élément choisi est montré.";

  it("est montré seul, avec le curseur, puis laisse place à la liste entière", async () => {
    essai.reponses[SEUL] = json("Thérèse");
    essai.reponses[PREMIERE] = page(["Koffi", "Thérèse"]);
    visiter(`/essais/?voir=${ID}`);
    render(liste());
    expect(await screen.findByText(PHRASE)).toBeDefined();
    expect(screen.getAllByRole("listitem").map((ligne) => ligne.textContent)).toEqual(["Thérèse"]);
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByRole("status"));
    });
    expect(demandes()).toEqual([SEUL]);
    await cliquer("Voir toute la liste");
    expect(await screen.findByText("2 éléments")).toBeDefined();
    expect(document.activeElement).toBe(screen.getByRole("status"));
    expect(screen.queryByRole("button", { name: "Voir toute la liste" })).toBeNull();
    // Recharger la page montre la liste.
    expect(location.search).toBe("");
  });

  it("laisse place à la liste dès que l'on y cherche", async () => {
    essai.reponses[SEUL] = json("Thérèse");
    essai.reponses[`${PREMIERE}&recherche=ko`] = page(["Koffi"]);
    visiter(`/essais/?voir=${ID}`);
    render(liste());
    await screen.findByText(PHRASE);
    remplir("Chercher un nom", "ko");
    expect(await screen.findByText("Koffi")).toBeDefined();
    expect(demandes()).toEqual([SEUL, `${PREMIERE}&recherche=ko`]);
  });

  it("remplace ce que l'on cherchait, et ne laisse rien d'autre à l'écran", async () => {
    const AUTRE = ID.replace(/1$/, "2");
    essai.reponses[PREMIERE] = page(["Koffi", "Thérèse"]);
    essai.reponses[`${PREMIERE}&recherche=ko`] = page(["Koffi"]);
    essai.reponses[SEUL] = json("Thérèse");
    essai.reponses[`GET /api/essais/${AUTRE}`] = refus(404, "Il n'existe plus.");
    const { rerender } = render(liste());
    await screen.findByText("2 éléments");
    remplir("Chercher un nom", "ko");
    await screen.findByText("1 élément");
    visiter(`/essais/?voir=${ID}`);
    rerender(liste());
    expect(await screen.findByText(PHRASE)).toBeDefined();
    expect(screen.getByLabelText<HTMLInputElement>("Chercher un nom").value).toBe("");
    // Un autre, supprimé depuis : Thérèse ne doit pas passer pour lui.
    visiter(`/essais/?voir=${AUTRE}`);
    rerender(liste());
    expect((await screen.findByRole("alert")).textContent).toBe("Il n'existe plus.");
    expect(screen.queryByText("Thérèse")).toBeNull();
    await cliquer("Voir toute la liste");
    expect(await screen.findByText("2 éléments")).toBeDefined();
  });

  it("ramène à la liste une fois supprimé", async () => {
    essai.reponses[SEUL] = [json("Thérèse"), refus(404, "Il n'existe plus.")];
    essai.reponses[PREMIERE] = page(["Koffi"]);
    visiter(`/essais/?voir=${ID}`);
    const { rerender } = render(liste());
    await screen.findByText(PHRASE);
    rerender(liste(1));
    expect(await screen.findByText("Koffi")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("dit qu'il n'existe plus, avec de quoi voir les autres", async () => {
    essai.reponses[SEUL] = refus(404, "Il n'existe plus.");
    essai.reponses[PREMIERE] = page(["Koffi"]);
    visiter(`/essais/?voir=${ID}`);
    render(liste());
    expect((await screen.findByRole("alert")).textContent).toBe("Il n'existe plus.");
    await cliquer("Voir toute la liste");
    expect(await screen.findByText("Koffi")).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Coche", () => {
  it("se lit par oui ou non, et montre son refus", async () => {
    const recues: boolean[] = [];
    render(
      <Formulaire
        bouton="Enregistrer"
        envoyer={(valeurs) => {
          recues.push(lireSaisie(valeurs, { payee: "oui-non" }).payee);
          const erreurs = [{ champ: "body.payee", message: "Pas encore." }];
          const probleme = { type: "about:blank", title: "", status: 422, detail: "Non.", erreurs };
          return Promise.reject(new ErreurApi("Non.", probleme));
        }}
      >
        <Coche nom="payee" libelle="Payée" aide="Une fois l'argent reçu." cochee />
      </Formulaire>,
    );
    const coche = screen.getByLabelText<HTMLInputElement>("Payée");
    /**
     * Donne ce qu'un lecteur d'écran lit après le nom de la case.
     *
     * @returns Les phrases.
     */
    const lus = () =>
      (coche.getAttribute("aria-describedby") ?? "")
        .split(" ")
        .map((id) => document.getElementById(id)?.textContent);
    expect(lus()).toEqual(["Une fois l'argent reçu."]);
    await cliquer("Enregistrer");
    expect(await screen.findByText("Pas encore.")).toBeDefined();
    expect(lus()).toEqual(["Pas encore.", "Une fois l'argent reçu."]);
    // Le curseur bouge juste après l'affichage du refus.
    await waitFor(() => {
      expect(document.activeElement).toBe(coche);
    });
    coche.click();
    await cliquer("Enregistrer");
    expect(recues).toEqual([true, false]);
    await screen.findByText("Pas encore.");
  });
});
