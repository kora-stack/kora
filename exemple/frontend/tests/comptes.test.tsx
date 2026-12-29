import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Activation } from "@/components/activation";
import { BarreDuCompte } from "@/components/barre-du-compte";
import { MonCompte } from "@/components/compte/mon-compte";
import { Connecte } from "@/components/connecte";
import { Connexion } from "@/components/connexion";
import type { SessionCourante } from "@/contrats/comptes";

import {
  cliquer,
  COMPTE,
  CONNECTEE,
  essai,
  json,
  PERSONNE,
  refus,
  remplir,
  vide,
  visiter,
} from "./fausse-api";

describe("Connexion", () => {
  beforeEach(() => {
    visiter("/connexion/?retour=%2Ffactures%2F");
    essai.reponses["GET /api/session"] = json(PERSONNE);
  });

  it("demande le mot de passe, puis le code, et ramène à la page demandée", async () => {
    essai.reponses["POST /api/session"] = json({ manque: "code", compte: null, secours: false });
    essai.reponses["POST /api/session/code"] = [
      refus(401, "Ce code n'est pas bon."),
      json(CONNECTEE),
    ];
    render(<Connexion />);
    remplir("Adresse e-mail", "awa@exemple.ci");
    remplir("Mot de passe", "une phrase assez longue");
    await cliquer("Se connecter");

    const champ = await screen.findByLabelText("Code du téléphone");
    expect(document.activeElement).toBe(champ);
    remplir("Code du téléphone", "000000");
    await cliquer("Continuer");
    expect((await screen.findByRole("alert")).textContent).toBe("Ce code n'est pas bon.");
    expect(essai.departs).toEqual([]);

    await cliquer("Téléphone perdu ?");
    remplir("Code de secours", "abcd-efgh-jkmn-pqrs");
    await cliquer("Continuer");
    await waitFor(() => {
      expect(essai.departs).toEqual(["/factures/"]);
    });
    expect(essai.recues.filter(([demande]) => demande.startsWith("POST"))).toEqual([
      ["POST /api/session", { email: "awa@exemple.ci", mot_de_passe: "une phrase assez longue" }],
      ["POST /api/session/code", { code: "000000" }],
      ["POST /api/session/code", { code: "abcd-efgh-jkmn-pqrs" }],
    ]);
  });

  it("revient au mot de passe si le code arrive trop tard", async () => {
    essai.reponses["GET /api/session"] = json({ manque: "code", compte: null, secours: false });
    essai.reponses["POST /api/session/code"] = refus(401, "Expirée.", {
      type: "kora:connexion-necessaire",
    });
    render(<Connexion />);
    await screen.findByLabelText("Code du téléphone");
    remplir("Code du téléphone", "123456");
    await cliquer("Continuer");
    expect(await screen.findByLabelText("Mot de passe")).toBeDefined();
    // Le formulaire du code a disparu : c'est la page qui dit pourquoi.
    expect(screen.getByRole("alert").textContent).toBe("Expirée.");
    expect(essai.departs).toEqual([]);
  });

  it("n'envoie qu'une fois, même cliqué deux fois", async () => {
    let repondre: (reponse: Response) => void = () => undefined;
    essai.reponses["POST /api/session"] = [];
    const reseau = vi.mocked(fetch);
    render(<Connexion />);
    await act(() => Promise.resolve());
    reseau.mockImplementation(() => new Promise((resoudre) => (repondre = resoudre)));
    reseau.mockClear();
    remplir("Adresse e-mail", "awa@exemple.ci");
    remplir("Mot de passe", "x");
    await cliquer("Se connecter");
    await cliquer("Se connecter");
    expect(reseau).toHaveBeenCalledTimes(1);
    await act(() => {
      repondre(refus(401, "Adresse e-mail ou mot de passe incorrect.")());
      return Promise.resolve();
    });
    expect((await screen.findByRole("alert")).textContent).toMatch("incorrect");
  });

  it("envoie un lien à qui a oublié son mot de passe", async () => {
    essai.reponses["GET /api/liens/oubli"] = json({ par_courriel: true });
    essai.reponses["POST /api/liens/oubli"] = [
      refus(429, "Trop d'essais. Réessayez dans 60 minutes."),
      vide,
    ];
    render(<Connexion />);
    remplir("Adresse e-mail", "awa@exemple.ci");
    await cliquer("Mot de passe oublié ?");
    const champ = await screen.findByLabelText<HTMLInputElement>("Adresse e-mail");
    expect(champ.value).toBe("awa@exemple.ci");
    await cliquer("Recevoir le lien");
    expect((await screen.findByRole("alert")).textContent).toMatch("60 minutes");
    await cliquer("Recevoir le lien");
    const suite = await screen.findByText(/a un compte ici/);
    // Rien n'y dit que le compte existe.
    expect(suite.textContent).toMatch(/^Si awa@exemple\.ci a un compte ici/);
    expect(document.activeElement?.contains(suite)).toBe(true);
    expect(essai.recues.at(-1)).toEqual(["POST /api/liens/oubli", { email: "awa@exemple.ci" }]);
    await cliquer("Revenir à la connexion");
    const retrouvee = screen.getByLabelText<HTMLInputElement>("Adresse e-mail");
    expect(retrouvee.value).toBe("awa@exemple.ci");
    expect(document.activeElement).toBe(retrouvee);
  });

  it("dit à qui demander le lien si l'application n'envoie pas d'e-mails", async () => {
    essai.reponses["GET /api/liens/oubli"] = json({ par_courriel: false });
    render(<Connexion />);
    await cliquer("Mot de passe oublié ?");
    // Le bouton a disparu : le curseur va au texte, qu'un lecteur d'écran lit alors.
    const conseil = await screen.findByText(/à votre administrateur/);
    expect(document.activeElement?.contains(conseil)).toBe(true);
    expect(screen.queryByRole("button", { name: "Recevoir le lien" })).toBeNull();
  });

  it("dit la panne si l'on ne sait pas comment envoyer le lien", async () => {
    essai.reponses["GET /api/liens/oubli"] = refus(503, "La base de données est arrêtée.");
    render(<Connexion />);
    await cliquer("Mot de passe oublié ?");
    expect((await screen.findByRole("alert")).textContent).toMatch("arrêtée");
  });

  it("prévient si la page n'est pas chiffrée", () => {
    vi.stubGlobal("isSecureContext", false);
    render(<Connexion />);
    expect(screen.getByRole("note").textContent).toMatch("pas chiffrée");
  });
});

describe("Activation", () => {
  it("retire le jeton de l'adresse, puis enregistre le mot de passe", async () => {
    visiter("/activer/#jeton-secret");
    essai.reponses["POST /api/liens/lecture"] = json({ email: "awa@exemple.ci", nom: "" });
    essai.reponses["POST /api/liens/emploi"] = [
      refus(422, "Un champ ne convient pas.", {
        erreurs: [{ champ: "body.mot_de_passe", message: "12 caractères au moins." }],
      }),
      json({ manque: "protection", compte: COMPTE, secours: false }),
    ];
    render(<Activation />);
    const email = await screen.findByLabelText("Adresse e-mail");
    expect((email as HTMLInputElement).value).toBe("awa@exemple.ci");
    expect(location.hash).toBe("");
    expect(screen.queryByText(/Vos clés d'accès/)).toBeNull();

    remplir("Votre nom", "Awa");
    remplir("Nouveau mot de passe", "court");
    await cliquer("Enregistrer et se connecter");
    const champ = screen.getByLabelText("Nouveau mot de passe");
    // Le refus est relié à son champ, qui reprend le curseur.
    await waitFor(() => {
      expect(document.activeElement).toBe(champ);
    });
    const decrit = champ.getAttribute("aria-describedby")?.split(" ")[0] ?? "";
    expect(document.getElementById(decrit)?.textContent).toBe("12 caractères au moins.");

    remplir("Nouveau mot de passe", "une phrase assez longue");
    await cliquer("Enregistrer et se connecter");
    await waitFor(() => {
      expect(essai.departs).toEqual(["/compte/"]);
    });
    expect(essai.recues.at(-1)?.[1]).toEqual({
      jeton: "jeton-secret",
      nom: "Awa",
      mot_de_passe: "une phrase assez longue",
    });
  });

  it("rappelle que les clés d'accès restent, à qui refait son mot de passe", async () => {
    visiter("/activer/#jeton");
    essai.reponses["POST /api/liens/lecture"] = json({ email: "awa@exemple.ci", nom: "Awa" });
    render(<Activation />);
    expect(await screen.findByText(/Vos clés d'accès, si vous en avez, restent/)).toBeDefined();
  });

  it("dit pourquoi un lien ne sert plus, et n'interroge pas l'API sans jeton", async () => {
    visiter("/activer/#vieux");
    essai.reponses["POST /api/liens/lecture"] = refus(404, "Ce lien ne sert plus.");
    const { unmount } = render(<Activation />);
    expect((await screen.findByRole("alert")).textContent).toBe("Ce lien ne sert plus.");
    unmount();

    essai.recues = [];
    visiter("/activer/");
    render(<Activation />);
    expect((await screen.findByRole("alert")).textContent).toMatch("Ouvrez à nouveau");
    expect(essai.recues).toEqual([]);
  });
});

describe("Connecte", () => {
  it("montre la personne, et la déconnecte", async () => {
    essai.reponses["DELETE /api/session"] = vide;
    render(
      <Connecte>
        <BarreDuCompte />
      </Connecte>,
    );
    expect(await screen.findByRole("link", { name: "Awa" })).toBeDefined();
    sessionStorage.setItem("kora:brouillon:factures", "{}");
    await cliquer("Se déconnecter");
    // Sans attendre la réponse : sur un poste partagé, la saisie inachevée ne reste pas.
    expect(sessionStorage).toHaveLength(0);
    await waitFor(() => {
      expect(essai.departs).toEqual(["/connexion/"]);
    });
  });

  it.each([
    [PERSONNE, "/connexion/"],
    [
      { manque: "protection", compte: COMPTE, secours: false } satisfies SessionCourante,
      "/compte/",
    ],
  ])("ne montre rien à qui n'a pas fini : %o", async (session, page) => {
    essai.reponses["GET /api/session"] = json(session);
    render(<Connecte>secret</Connecte>);
    await waitFor(() => {
      expect(essai.departs).toEqual([page]);
    });
    expect(screen.queryByText("secret")).toBeNull();
  });

  it("dit la panne, et permet de réessayer", async () => {
    essai.reponses["GET /api/session"] = [refus(503, "La base ne répond pas."), json(CONNECTEE)];
    render(<Connecte>contenu</Connecte>);
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Réessayer");
    expect(await screen.findByText("contenu")).toBeDefined();
    expect(essai.departs).toEqual([]);
  });
});

describe("MonCompte", () => {
  const PREUVE = refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" });
  const REGLAGE = { image: "data:image/svg+xml,<svg/>", secret: "ABCDEFGHIJ" };

  /** Affiche la page « Mon compte ». */
  function afficher() {
    visiter("/compte/");
    render(
      <Connecte>
        <MonCompte />
      </Connecte>,
    );
  }

  it("redemande le mot de passe, puis active la double authentification", async () => {
    const protegee = { ...COMPTE, double_active: true, codes_restants: 2 };
    essai.reponses["GET /api/session"] = [
      json({
        manque: "protection",
        compte: { ...COMPTE, double_obligatoire: true },
        secours: false,
      }),
      json({ manque: "rien", compte: { ...protegee, double_obligatoire: true }, secours: false }),
    ];
    essai.reponses["POST /api/compte/double-authentification"] = [PREUVE, json(REGLAGE)];
    essai.reponses["POST /api/session/preuve"] = [refus(403, "Mot de passe incorrect."), vide];
    essai.reponses["POST /api/compte/double-authentification/activation"] = json({
      codes: ["aaaa-bbbb", "cccc-dddd"],
    });
    afficher();
    expect((await screen.findByRole("note")).textContent).toMatch("exige");
    await cliquer("Activer");

    const fenetre = await screen.findByRole("dialog");
    const champ = fenetre.querySelector("input[name=mot_de_passe]");
    if (!champ) throw new Error("la fenêtre ne demande pas le mot de passe");
    fireEvent.change(champ, { target: { value: "faux" } });
    await cliquer("Continuer");
    expect((await screen.findByRole("alert")).textContent).toBe("Mot de passe incorrect.");
    fireEvent.change(champ, { target: { value: "bon" } });
    await cliquer("Continuer");

    expect(await screen.findByText("ABCD EFGH IJ")).toBeDefined();
    expect(screen.getByText(/vos clés d'accès retirées/)).toBeDefined();
    // Le mot de passe ne reste pas dans la page.
    expect(document.querySelector("dialog input")).toBeNull();
    remplir("Code du téléphone", "123456");
    await cliquer("Activer");
    expect(await screen.findByText("aaaa-bbbb")).toBeDefined();
    await cliquer("J'ai gardé mes codes");
    expect(await screen.findByText("Codes de secours restants : 2.")).toBeDefined();
    expect(screen.queryByText("aaaa-bbbb")).toBeNull();
    // Obligatoire : elle ne se retire pas.
    expect(screen.queryByRole("button", { name: "Retirer" })).toBeNull();
  });

  it("ne change rien si l'on renonce à redonner le mot de passe", async () => {
    essai.reponses["GET /api/session"] = json({
      manque: "rien",
      secours: false,
      compte: { ...COMPTE, double_active: true },
    });
    essai.reponses["DELETE /api/compte/double-authentification"] = [PREUVE];
    afficher();
    await cliquer("Retirer");
    await cliquer("Annuler");
    expect((await screen.findByRole("alert")).textContent).toMatch("Rien n'a changé");
    expect(screen.getByText("Active")).toBeDefined();
  });

  it("change le mot de passe, et relit les navigateurs", async () => {
    const autre = {
      id: "0198",
      adresse: "192.0.2.7",
      navigateur: "Firefox Linux",
      cree_le: "2026-12-23T08:00:00Z",
      vue_le: "2026-12-23T09:00:00Z",
      courant: false,
    };
    const courant = { ...autre, id: "0199", courant: true };
    essai.reponses["GET /api/compte/sessions"] = [
      json([courant, autre]),
      json([courant, autre]),
      json([courant]),
    ];
    essai.reponses["DELETE /api/compte/sessions/0198"] = vide;
    essai.reponses["PUT /api/compte/mot-de-passe"] = vide;
    afficher();
    expect(await screen.findByText("Firefox sur Linux (celui-ci)")).toBeDefined();

    remplir("Nouveau mot de passe", "une phrase assez longue");
    await cliquer("Changer le mot de passe");
    expect(await screen.findByText(/^Mot de passe changé/)).toBeDefined();
    const champ = screen.getByLabelText<HTMLInputElement>("Nouveau mot de passe");
    expect(champ.value).toBe("");

    await cliquer("Déconnecter Firefox sur Linux, 192.0.2.7");
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: /^Déconnecter/ })).toBeNull();
    });
  });
});
