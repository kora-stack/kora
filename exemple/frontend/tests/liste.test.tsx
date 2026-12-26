import { act, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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
} from "./fausse-api";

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
    expect(await screen.findByText("Page 1 sur 2")).toBeDefined();
    expect(screen.getByRole("status").textContent).toBe("51 éléments");
    await cliquer("Précédente");
    await cliquer("Suivante");
    expect(await screen.findByText("deux")).toBeDefined();
    await cliquer("Suivante");
    await cliquer("Précédente");
    expect(await screen.findByText("un")).toBeDefined();
    expect(demandes()).toEqual([PREMIERE, SECONDE, PREMIERE]);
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
    expect(screen.getByText("Page 1 sur 2")).toBeDefined();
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
 * @returns Les fenêtres, telles que le dernier affichage les donne.
 */
async function avecFenetres() {
  essai.reponses[PREMIERE] = page(["un"]);
  essai.reponses[`${PREMIERE}&recherche=u`] = page(["un"]);
  const rendues: Fenetres[] = [];
  /**
   * Liste et ses fenêtres, réduites à leur nom.
   *
   * @returns L'essai.
   */
  function Essai() {
    const fenetres = useFenetres<string>();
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
        {ouverte && <p role="note">{`${ouverte.genre} ${ouverte.element ?? "nouveau"}`}</p>}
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
  const etat = () => screen.getByRole("status").textContent;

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
        <Coche nom="payee" libelle="Payée" cochee />
      </Formulaire>,
    );
    const coche = screen.getByLabelText<HTMLInputElement>("Payée");
    await cliquer("Enregistrer");
    expect(await screen.findByText("Pas encore.")).toBeDefined();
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
