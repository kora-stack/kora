/** Fausse API et fausse adresse, communes aux tests des pages. */
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

import type { Suivi } from "@/contrats/commun";
import type { MonCompte as Compte, SessionCourante, Telephone } from "@/contrats/comptes";

export const COMPTE: Compte = {
  id: "019b6e00-0000-7000-8000-000000000001",
  email: "awa@exemple.ci",
  nom: "Awa",
  roles: ["Membre"],
  droits: [],
  limites: [],
  double_active: false,
  double_obligatoire: false,
  codes_restants: 0,
};
/** Ce que le développeur a réglé pour l'application installée : rien. */
export const TELEPHONE: Telephone = { installable: true, menus: [] };
export const CONNECTEE: SessionCourante = {
  manque: "rien",
  compte: COMPTE,
  secours: false,
  telephone: TELEPHONE,
};
export const PERSONNE: SessionCourante = {
  manque: "connexion",
  compte: null,
  secours: false,
  telephone: TELEPHONE,
};

/** Suivi d'un élément dont la base ne sait rien : à compléter par ce que le test montre. */
export const SANS_SUIVI: Suivi = {
  ajoute_le: null,
  ajoute_par: null,
  modifie_le: null,
  modifie_par: null,
  supprime_le: null,
  supprime_par: null,
  efface_le: null,
  a_qui: "autre",
};

/** De quoi fabriquer une réponse, tout de suite ou plus tard. */
type Reponse = () => Response | Promise<Response>;

/** Ce que la fausse API doit répondre, et ce qu'elle a vu. Remis à neuf avant chaque test. */
export const essai = {
  /** Réponses, par « MÉTHODE adresse ». Une liste se vide dans l'ordre. */
  reponses: {} as Record<string, Reponse | Reponse[]>,
  /** Demandes reçues, avec leur corps. */
  recues: [] as [string, unknown][],
  /** Numéros donnés aux envois de fichiers. */
  cles: [] as string[],
  /** Pages où l'on a été mené. */
  departs: [] as string[],
};

/**
 * Prépare une réponse d'erreur de l'API.
 *
 * @param status - Code HTTP.
 * @param detail - Message.
 * @param plus - Autres champs du problème.
 * @returns De quoi fabriquer la réponse.
 */
export const refus =
  (status: number, detail: string, plus: object = {}) =>
  () =>
    new Response(JSON.stringify({ type: "about:blank", title: "", status, detail, ...plus }), {
      status,
      headers: { "content-type": "application/problem+json" },
    });
/**
 * Prépare une réponse vide.
 *
 * @returns La réponse.
 */
export const vide = () => new Response(null, { status: 204 });
/**
 * Prépare une réponse en JSON.
 *
 * @param corps - Son contenu.
 * @returns De quoi fabriquer la réponse.
 */
export const json = (corps: unknown) => () => Response.json(corps);

/**
 * Prépare une réponse qui n'arrive que lorsqu'on le demande.
 *
 * @param reponse - La réponse.
 * @returns De quoi la fabriquer, et `arriver`, qui l'envoie.
 */
export function plusTard(reponse: Reponse) {
  const { promise, resolve } = Promise.withResolvers<Response>();
  return {
    reponse: () => promise,
    arriver: () =>
      act(async () => {
        resolve(await reponse());
        // La page la lit en plusieurs temps.
        await new Promise((suite) => setTimeout(suite, 10));
      }),
  };
}

/**
 * Place la page à une adresse.
 *
 * @param adresse - Chemin de la page.
 */
export function visiter(adresse: string) {
  const url = new URL(adresse, "http://essai.test");
  vi.stubGlobal("location", {
    origin: url.origin,
    hostname: url.hostname,
    pathname: url.pathname,
    search: url.search,
    hash: url.hash,
    assign: (suivante: string) => essai.departs.push(suivante),
  });
  const historique = {
    state: null as unknown,
    replaceState: (etat: unknown, _titre: string, suivante?: string) => {
      historique.state = etat;
      // Sans adresse, celle de la page reste, comme dans un navigateur.
      if (suivante === undefined) return;
      const { pathname, search, hash } = new URL(suivante, url);
      Object.assign(location, { pathname, search, hash });
    },
  };
  vi.stubGlobal("history", historique);
}

/**
 * Donne l'endroit où chercher un champ.
 *
 * @param dans - Titre de la ligne qui le contient, comme « Billet 1 ». Absent : toute la page.
 * @returns De quoi y chercher.
 */
const cadre = (dans?: string) =>
  dans === undefined ? screen : within(screen.getByRole("group", { name: dans }));

/**
 * À donner à `getByLabelText` pour ne pas y chercher les cases réunies sous un titre. L'une d'elles peut porter le nom d'un
 * champ : « Autre » parmi les allergies, et « Autre » à côté, où écrire laquelle. Le nom d'une telle case a un « = »,
 * comme « allergies=autre ».
 */
export const HORS_DES_CASES = { selector: ':not([name*="="])' };

/**
 * Remplit un champ.
 *
 * @param libelle - Texte de son libellé.
 * @param valeur - Ce qu'on y tape.
 * @param dans - Titre de la ligne qui le contient, comme « Billet 1 » : chaque ligne a les mêmes champs.
 */
export function remplir(libelle: string, valeur: string, dans?: string) {
  fireEvent.change(cadre(dans).getByLabelText(libelle, HORS_DES_CASES), {
    target: { value: valeur },
  });
}

/**
 * Coche ou décoche une case seule. Pour des cases réunies sous un titre, voir {@link cocherParmi}.
 *
 * @param libelle - Texte de son libellé.
 * @param dans - Comme pour {@link remplir}.
 */
export function cocher(libelle: string, dans?: string) {
  fireEvent.click(cadre(dans).getByLabelText(libelle, HORS_DES_CASES));
}

/**
 * Coche des cases réunies sous un titre.
 *
 * @param titre - Leur titre, comme « Allergies ».
 * @param textes - Le texte de chaque case à cocher.
 * @param dans - Comme pour {@link remplir}.
 */
export function cocherParmi(titre: string, textes: readonly string[], dans?: string) {
  const cases = within(cadre(dans).getByRole("group", { name: titre }));
  for (const texte of textes) fireEvent.click(cases.getByLabelText(texte));
}

/**
 * Prépare ce qu'un `ChampLien` trouve quand on y tape un nom.
 *
 * @param adresse - Liste de l'autre module, comme « /api/clients ».
 * @param recherche - Ce qui est tapé. Vide : ce que la liste montre dès qu'on l'ouvre.
 * @param elements - Les éléments trouvés.
 */
export function proposer(adresse: string, recherche: string, elements: object[]) {
  const demande = new URLSearchParams({ page: "1", ...(recherche && { recherche }) });
  essai.reponses[`GET ${adresse}?${demande.toString()}`] = json({
    total: elements.length,
    pages: 1,
    elements,
  });
}

/**
 * Ouvre la liste d'un `ChampLien`, puis choisit un élément.
 *
 * @param libelle - Texte de son libellé.
 * @param nom - Nom de l'élément, ou son début. {@link proposer} l'a préparé, sans recherche.
 * @param dans - Comme pour {@link remplir}.
 */
export async function choisirLien(libelle: string, nom: string | RegExp, dans?: string) {
  fireEvent.click(cadre(dans).getByLabelText(libelle));
  fireEvent.click(await screen.findByRole("option", { name: nom }));
}

/**
 * Envoi d'un fichier : il reçoit les mêmes réponses que « fetch ». Le contenu n'est pas lu ; le test
 * retrouve le nom du fichier parmi les demandes reçues.
 */
class FauxEnvoi {
  upload: { onprogress?: (avancee: { loaded: number; total: number }) => void } = {};
  onload?: () => void;
  onerror?: () => void;
  onabort?: () => void;
  status = 0;
  responseText = "";
  #demande = "";
  #type = "";
  #abandonne = false;

  /**
   * Retient l'adresse.
   *
   * @param methode - Méthode HTTP.
   * @param chemin - Adresse.
   */
  open(methode: string, chemin: string) {
    this.#demande = `${methode} ${chemin}`;
  }

  /**
   * Retient le numéro d'un envoi, et rien d'autre.
   *
   * @param nom - Nom de l'en-tête.
   * @param valeur - Sa valeur.
   */
  setRequestHeader(nom: string, valeur: string) {
    if (nom === "idempotency-key") essai.cles.push(valeur);
  }

  /**
   * Donne le genre de la réponse.
   *
   * @returns Son « content-type ».
   */
  getResponseHeader() {
    return this.#type;
  }

  /**
   * Envoie le fichier, puis reçoit la réponse prévue. Une réponse qui échoue vaut une coupure.
   *
   * @param fichier - Le fichier.
   */
  send(fichier: File) {
    essai.recues.push([this.#demande, fichier.name]);
    const prevue = essai.reponses[this.#demande];
    const reponse = Array.isArray(prevue) ? prevue.shift() : prevue;
    if (!reponse) throw new Error(`envoi imprévu : ${this.#demande}`);
    this.upload.onprogress?.({ loaded: fichier.size / 2, total: fichier.size });
    void Promise.resolve()
      .then(reponse)
      .then(async (rendue) => {
        this.status = rendue.status;
        this.#type = rendue.headers.get("content-type") ?? "";
        this.responseText = await rendue.text();
        if (!this.#abandonne) this.onload?.();
      })
      .catch(() => {
        if (!this.#abandonne) this.onerror?.();
      });
  }

  /** Abandonne l'envoi. */
  abort() {
    this.#abandonne = true;
    this.onabort?.();
  }
}

/**
 * Choisit des fichiers dans un `ChampFichiers`, une fois qu'il est prêt.
 *
 * @param libelle - Texte de son libellé.
 * @param fichiers - Les fichiers.
 */
export async function choisirFichiers(libelle: string, ...fichiers: File[]) {
  const champ = screen.getByLabelText<HTMLInputElement>(new RegExp(`^${RegExp.escape(libelle)}`));
  await waitFor(() => {
    if (champ.ariaDisabled !== "false") throw new Error("le champ n'est pas prêt");
  });
  fireEvent.change(champ, { target: { files: fichiers } });
}

/**
 * Clique sur un bouton, une fois qu'il est là.
 *
 * @param nom - Son texte.
 */
export async function cliquer(nom: string) {
  fireEvent.click(await screen.findByRole("button", { name: nom }));
}

beforeEach(() => {
  sessionStorage.clear();
  essai.recues = [];
  essai.departs = [];
  essai.cles = [];
  essai.reponses = {
    "GET /api/session": json(CONNECTEE),
    "GET /api/compte/sessions": json([]),
    "GET /api/compte/cles": json([]),
    // Des pages du socle les demandent dès qu'un module du projet suit un circuit de validation.
    "GET /api/validation/remplacements": json({ peut_decider: false, tous: false, elements: [] }),
    "GET /api/validation/blocages": json({ etapes: [], demandes: [], nombre: 0 }),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((chemin: string, options: RequestInit = {}) => {
      const demande = `${options.method ?? "GET"} ${chemin}`;
      essai.recues.push([demande, options.body ? JSON.parse(options.body as string) : undefined]);
      const prevue = essai.reponses[demande];
      const reponse = Array.isArray(prevue) ? prevue.shift() : prevue;
      if (!reponse) throw new Error(`demande imprévue : ${demande}`);
      return Promise.resolve(reponse());
    }),
  );
  vi.stubGlobal("XMLHttpRequest", FauxEnvoi);
  vi.stubGlobal("isSecureContext", true);
  // jsdom n'ouvre pas les fenêtres : les parcours de e2e/ essaient les vraies.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
    this.dispatchEvent(new Event("close"));
  };
  // jsdom ne fait pas défiler non plus.
  Element.prototype.scrollIntoView = () => undefined;
  visiter("/");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
