import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Preuve } from "@/components/compte/preuve";
import { Connecte, Reserve } from "@/components/connecte";
import { Utilisateurs } from "@/components/utilisateurs/utilisateurs";
import type { Utilisateur } from "@/contrats/utilisateurs";

import { cliquer, COMPTE, essai, json, refus, remplir, vide, visiter } from "./fausse-api";

const LISTE = "GET /api/utilisateurs?page=1";
const KOFFI: Utilisateur = {
  id: "0198-koffi",
  email: "koffi@exemple.ci",
  nom: "Koffi",
  roles: [{ cle: "membre", nom: "Membre" }],
  etat: "actif",
  double_active: true,
  moi: false,
  modifiable: true,
};
const MOI = { ...KOFFI, id: "0198-moi", email: "awa@exemple.ci", nom: "Awa", moi: true };
const GERANTE = {
  manque: "rien",
  compte: { ...COMPTE, droits: ["comptes.gerer"] },
  secours: false,
};
const LIEN = {
  email: "koffi@exemple.ci",
  chemin: "/activer/#jeton-secret",
  expire_le: "2026-12-24T09:16:00Z",
  envoye: false,
};

/**
 * Prépare une liste d'utilisateurs.
 *
 * @param utilisateurs - Les personnes.
 * @param total - Leur nombre, s'il dépasse la liste.
 * @returns De quoi fabriquer la réponse.
 */
const liste = (utilisateurs: Utilisateur[], total = utilisateurs.length) =>
  json({ total, pages: Math.ceil(total / 50), elements: utilisateurs });

/** Affiche la page des utilisateurs. */
function afficher() {
  visiter("/utilisateurs/");
  render(
    <Connecte>
      <Reserve droit="comptes.gerer">
        <Preuve>
          <Utilisateurs />
        </Preuve>
      </Reserve>
    </Connecte>,
  );
}

/**
 * Donne les demandes qui changent quelque chose.
 *
 * @returns Les demandes, avec leur corps.
 */
const gestes = () => essai.recues.filter(([demande]) => !demande.startsWith("GET"));

beforeEach(() => {
  essai.reponses["GET /api/session"] = json(GERANTE);
  essai.reponses["GET /api/utilisateurs/roles"] = json([
    { cle: "membre", nom: "Membre" },
    { cle: "lecteur", nom: "Lecteur" },
  ]);
  essai.reponses[LISTE] = liste([KOFFI]);
});

describe("Utilisateurs", () => {
  it("invite une personne, et montre son lien une seule fois", async () => {
    const copier = vi.fn(() => Promise.resolve());
    vi.stubGlobal("navigator", { clipboard: { writeText: copier } });
    essai.reponses["POST /api/utilisateurs"] = [
      refus(422, "Un champ ne convient pas.", {
        erreurs: [{ champ: "body.email", message: "Cette adresse n'est pas correcte." }],
      }),
      refus(422, "Un champ ne convient pas.", {
        erreurs: [{ champ: "body.roles", message: "Choisissez-en au moins 1." }],
      }),
      json(LIEN),
    ];
    afficher();
    await screen.findByText("1 personne");
    await cliquer("Inviter une personne");
    // Aucun rôle choisi d'avance : donner celui d'administrateur doit être voulu.
    const fenetre = within(await screen.findByRole("dialog"));
    expect(fenetre.queryAllByRole("checkbox", { checked: true })).toEqual([]);
    remplir("Adresse e-mail", "koffi@exemple");
    await cliquer("Créer le lien");
    expect(await screen.findByText("Cette adresse n'est pas correcte.")).toBeDefined();
    remplir("Adresse e-mail", "koffi@exemple.ci");
    await cliquer("Créer le lien");
    // Le refus se lit avec les cases, et le curseur y va juste après l'affichage.
    expect(await fenetre.findByText("Choisissez-en au moins 1.")).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(fenetre.getByRole("checkbox", { name: "Membre" }));
    });
    fenetre.getByRole("checkbox", { name: "Membre" }).click();
    fenetre.getByRole("checkbox", { name: "Lecteur" }).click();
    await cliquer("Créer le lien");

    const champ = await screen.findByLabelText<HTMLInputElement>("Lien à envoyer");
    expect(champ.value).toBe("http://essai.test/activer/#jeton-secret");
    expect(gestes().at(-1)?.[1]).toEqual({
      email: "koffi@exemple.ci",
      roles: ["membre", "lecteur"],
    });
    await cliquer("Copier le lien");
    expect(await screen.findByText("Lien copié.")).toBeDefined();
    expect(copier).toHaveBeenCalledWith("http://essai.test/activer/#jeton-secret");
    await cliquer("Fermer");
    expect(document.body.innerHTML).not.toMatch("jeton-secret");
  });

  it("propose WhatsApp, et dit si le lien part aussi par e-mail", async () => {
    essai.reponses[`POST /api/utilisateurs/${KOFFI.id}/lien`] = [
      json(LIEN),
      json({ ...LIEN, envoye: true }),
    ];
    afficher();
    await cliquer("Nouveau lien");
    const partager = await screen.findByRole<HTMLAnchorElement>("link", { name: /WhatsApp/ });
    const { origin, pathname, searchParams } = new URL(partager.href);
    expect(origin + pathname).toBe("https://wa.me/");
    // Le lien entier, jeton compris : ce qui suit « # » ne doit pas se perdre en route.
    expect(searchParams.get("text")).toContain("http://essai.test/activer/#jeton-secret");
    expect(partager.rel).toBe("noreferrer");
    expect(screen.getByRole("dialog").textContent).toContain("Envoyez ce lien à cette personne");
    await cliquer("Fermer");
    await cliquer("Nouveau lien");
    const fenetre = await screen.findByRole("dialog");
    expect(fenetre.textContent).toContain("Ce lien part aussi par e-mail");
  });

  it("n'offre pas de copier sans HTTPS, mais laisse le lien à la main", async () => {
    vi.stubGlobal("isSecureContext", false);
    essai.reponses[`POST /api/utilisateurs/${KOFFI.id}/lien`] = json(LIEN);
    afficher();
    await cliquer("Nouveau lien");
    expect(await screen.findByLabelText("Lien à envoyer")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Copier le lien" })).toBeNull();
  });

  it("demande confirmation avant de désactiver, puis relit la liste", async () => {
    const adresse = `PUT /api/utilisateurs/${KOFFI.id}/actif`;
    essai.reponses[adresse] = [refus(409, "C'est le dernier administrateur."), vide, vide];
    essai.reponses[LISTE] = [
      liste([KOFFI]),
      liste([KOFFI]),
      liste([{ ...KOFFI, etat: "desactive" }]),
      liste([KOFFI]),
    ];
    afficher();
    await cliquer("Désactiver");
    const fenetre = await screen.findByRole("dialog");
    expect(fenetre.textContent).toMatch("Désactiver Koffi ?");
    expect(gestes()).toEqual([]);
    within(fenetre).getByRole("button", { name: "Désactiver" }).click();
    // Le refus se lit dans la fenêtre, restée ouverte.
    expect((await within(fenetre).findByRole("alert")).textContent).toMatch("dernier");
    within(fenetre).getByRole("button", { name: "Désactiver" }).click();

    expect(await screen.findByText(/Désactivé$|Désactivé ·/)).toBeDefined();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("button", { name: "Nouveau lien" })).toBeNull();
    await cliquer("Réactiver");
    expect(await screen.findByRole("button", { name: "Désactiver" })).toBeDefined();
    expect(gestes().at(-1)?.[1]).toEqual({ actif: true });
  });

  it("dépanne un téléphone perdu, après avoir prévenu", async () => {
    essai.reponses[`POST /api/utilisateurs/${KOFFI.id}/depannage`] = json(LIEN);
    afficher();
    await cliquer("Téléphone perdu");
    expect((await screen.findByRole("dialog")).textContent).toMatch("vient bien de cette personne");
    await cliquer("Annuler");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(gestes()).toEqual([]);
    await cliquer("Téléphone perdu");
    await cliquer("Dépanner");
    expect(await screen.findByLabelText("Lien à envoyer")).toBeDefined();
  });

  it("redemande le mot de passe, puis finit le geste", async () => {
    essai.reponses[`POST /api/utilisateurs/${KOFFI.id}/lien`] = [
      refus(403, "Redonnez votre mot de passe.", { type: "kora:preuve-necessaire" }),
      json(LIEN),
    ];
    essai.reponses["POST /api/session/preuve"] = vide;
    afficher();
    await cliquer("Nouveau lien");
    await screen.findByLabelText("Mot de passe");
    remplir("Mot de passe", "une phrase assez longue");
    await cliquer("Continuer");
    expect(await screen.findByLabelText("Lien à envoyer")).toBeDefined();
  });

  it("ferme la page à qui se retire le droit", async () => {
    essai.reponses["GET /api/session"] = [
      json(GERANTE),
      json({ manque: "rien", compte: COMPTE, secours: false }),
    ];
    essai.reponses[LISTE] = liste([MOI]);
    essai.reponses[`PUT /api/utilisateurs/${MOI.id}/roles`] = vide;
    afficher();
    await screen.findByText("Awa (vous)");
    // Son propre compte ne se désactive pas ici.
    expect(screen.queryByRole("button", { name: "Désactiver" })).toBeNull();
    screen.getByRole("checkbox", { name: "Membre" }).click();
    screen.getByRole("checkbox", { name: "Lecteur" }).click();
    await cliquer("Changer les rôles");
    expect((await screen.findByRole("note")).textContent).toMatch("ne donne pas accès");
    expect(gestes()).toEqual([
      [`PUT /api/utilisateurs/${MOI.id}/roles`, { roles: ["lecteur"], avant: ["membre"] }],
    ]);
  });

  it("remontre les vrais rôles après un refus, et l'erreur près de la personne", async () => {
    essai.reponses[LISTE] = liste([{ ...KOFFI, etat: "bloque" }]);
    essai.reponses[`PUT /api/utilisateurs/${KOFFI.id}/roles`] = refus(409, "C'est le dernier.");
    essai.reponses[`POST /api/utilisateurs/${KOFFI.id}/lien`] = [refus(503, "Panne."), json(LIEN)];
    afficher();
    const ligne = within((await screen.findByText("Koffi")).closest("li") as HTMLElement);
    ligne.getByRole("checkbox", { name: "Lecteur" }).click();
    await cliquer("Changer les rôles");
    expect((await ligne.findByRole("alert")).textContent).toBe("C'est le dernier.");
    expect(ligne.getAllByRole<HTMLInputElement>("checkbox").map((c) => c.checked)).toEqual([
      true,
      false,
    ]);

    await cliquer("Nouveau lien");
    expect(await ligne.findByText("Panne.")).toBeDefined();
    await cliquer("Nouveau lien");
    await screen.findByLabelText("Lien à envoyer");
    expect(screen.queryByText("Panne.")).toBeNull();
  });

  it("ferme la page à qui un autre a retiré le droit", async () => {
    essai.reponses["GET /api/session"] = [
      json(GERANTE),
      json({ manque: "rien", compte: COMPTE, secours: false }),
    ];
    essai.reponses[LISTE] = refus(403, "Il vous manque un droit.", {
      type: "kora:droit-necessaire",
    });
    afficher();
    expect((await screen.findByRole("note")).textContent).toMatch("« Membre »");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(essai.departs).toEqual([]);
  });

  it("montre tous les rôles d'une personne", async () => {
    const roles = [...KOFFI.roles, { cle: "lecteur", nom: "Lecteur" }];
    essai.reponses[LISTE] = liste([{ ...KOFFI, roles }]);
    afficher();
    expect(await screen.findByText(/^Membre, Lecteur · Actif/)).toBeDefined();
    expect(screen.getAllByRole("checkbox", { checked: true })).toHaveLength(2);
  });

  it("garde un rôle trop neuf pour la liste des rôles", async () => {
    essai.reponses[LISTE] = liste([
      { ...KOFFI, roles: [...KOFFI.roles, { cle: "neuf", nom: "Caisse" }] },
    ]);
    essai.reponses[`PUT /api/utilisateurs/${KOFFI.id}/roles`] = vide;
    afficher();
    (await screen.findByRole("checkbox", { name: "Lecteur" })).click();
    await cliquer("Changer les rôles");
    const attendu = { roles: ["membre", "lecteur", "neuf"], avant: ["membre", "neuf"] };
    await waitFor(() => {
      expect(gestes().at(-1)?.[1]).toEqual(attendu);
    });
  });

  it("dit tous les rôles à qui n'a pas accès", async () => {
    const compte = { ...COMPTE, roles: ["Membre", "Caissière"] };
    essai.reponses["GET /api/session"] = json({ manque: "rien", compte, secours: false });
    afficher();
    expect((await screen.findByRole("note")).textContent).toMatch(
      "Vos rôles, « Membre », « Caissière », ne donnent pas accès",
    );
  });

  it("ne propose rien sur une personne plus puissante", async () => {
    essai.reponses[LISTE] = liste([{ ...KOFFI, modifiable: false }]);
    afficher();
    expect(await screen.findByText(/vous ne pouvez pas la gérer/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Nouveau lien" })).toBeNull();
  });

  it("va par pages, et cherche parmi toutes les personnes", async () => {
    essai.reponses[LISTE] = liste([MOI], 103);
    essai.reponses["GET /api/utilisateurs?page=3"] = liste([KOFFI], 103);
    essai.reponses[`${LISTE}&recherche=koffi`] = liste([KOFFI]);
    afficher();
    expect(await screen.findByText("103 personnes, page 1 sur 3")).toBeDefined();
    remplir("Page", "3");
    fireEvent.blur(screen.getByLabelText("Page"));
    expect(await screen.findByText("Koffi")).toBeDefined();
    remplir("Chercher un nom ou une adresse", "koffi");
    expect(await screen.findByText("1 personne")).toBeDefined();
  });

  it("dit la panne, et permet de réessayer", async () => {
    essai.reponses[LISTE] = [refus(503, "La base ne répond pas."), liste([KOFFI])];
    afficher();
    expect((await screen.findByRole("alert")).textContent).toBe("La base ne répond pas.");
    await cliquer("Réessayer");
    expect(await screen.findByText("Koffi")).toBeDefined();
    await waitFor(() => {
      expect(screen.queryByRole("alert")).toBeNull();
    });
    await act(() => Promise.resolve());
  });
});
