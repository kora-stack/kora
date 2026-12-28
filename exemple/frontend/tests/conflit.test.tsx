import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useModification } from "@/components/conflit";
import { Formulaire } from "@/components/ui/formulaire";
import type { Suivi } from "@/contrats/commun";
import { MODIFIE } from "@/lib/api";

import { cliquer, essai, json, refus, SANS_SUIVI } from "./fausse-api";

/** Un rendez-vous d'une clinique, comme un module le recevrait. */
interface Saisie {
  patient: string;
  salle: string;
  note: string | null;
}

const LU = { id: "un", version: 1, patient: "Awa", salle: "A", note: null };
const ADRESSE = "/api/rendez-vous/un";
/** Ce que la personne envoie : elle a changé la salle et la note, pas le patient. */
const MIENNE: Saisie = { patient: "Awa", salle: "B", note: "À jeun" };
const fini = vi.fn();

/**
 * Fenêtre de saisie réduite à son bouton : elle envoie toujours `MIENNE`.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.element - Ce que la personne a ouvert.
 * @returns Le formulaire, ou le conflit.
 */
function Essai({ element = LU }: { element?: typeof LU & { suivi?: Suivi } }) {
  const { modifier, conflit } = useModification<Saisie>({
    adresse: "/api/rendez-vous",
    element,
    montrer: ({ patient, salle, note }) => [
      ["patient", "Patient", patient],
      ["salle", "Salle", salle],
      ["note", "Note", note ?? "(vide)"],
    ],
    fini,
  });
  return (
    conflit ?? (
      <Formulaire bouton="Enregistrer" envoyer={() => modifier(MIENNE)}>
        Champs
      </Formulaire>
    )
  );
}

/**
 * Facture dont le client a changé pour un autre de même nom.
 *
 * @returns Le formulaire, ou le conflit.
 */
function HomonymesEnConflit() {
  const { modifier, conflit } = useModification<{ client: string }>({
    adresse: "/api/factures",
    element: { id: "un", version: 1, client: "k3" },
    montrer: ({ client }) => [["client", "Client", "Kouassi", client]],
    fini,
  });
  return (
    conflit ?? (
      <Formulaire bouton="Enregistrer" envoyer={() => modifier({ client: "k1" })}>
        Champs
      </Formulaire>
    )
  );
}

/**
 * Lit ce qui est coché dans un champ.
 *
 * @param libelle - Libellé du champ.
 * @returns « mienne » ou « actuelle ».
 */
const coche = (libelle: string) =>
  screen.getByRole("group", { name: libelle }).querySelector<HTMLInputElement>("input:checked")
    ?.value;

/**
 * Donne les corps envoyés pour modifier.
 *
 * @returns Les adresses et les saisies, dans l'ordre.
 */
const envois = () => essai.recues.filter(([demande]) => demande.startsWith("PUT"));

beforeEach(() => {
  fini.mockClear();
  essai.reponses[`PUT ${ADRESSE}?version=1`] = refus(409, "Modifié.", { type: MODIFIE });
  render(<Essai />);
});

describe("useModification", () => {
  it("enregistre tout de suite quand personne n'a rien changé", async () => {
    essai.reponses[`PUT ${ADRESSE}?version=1`] = json(LU);
    await cliquer("Enregistrer");
    await vi.waitFor(() => {
      expect(fini).toHaveBeenCalledOnce();
    });
    expect(envois()).toEqual([[`PUT ${ADRESSE}?version=1`, MIENNE]]);
  });

  it("montre les seuls champs différents, et propose de garder le travail de chacun", async () => {
    // L'autre a changé le patient et la salle.
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, version: 2, patient: "Issa", salle: "C" });
    essai.reponses[`PUT ${ADRESSE}?version=2`] = json(LU);
    await cliquer("Enregistrer");
    await screen.findByText(/Quelqu'un a modifié/);
    // Sinon, deux textes qui ne diffèrent que par leurs lignes paraîtraient égaux.
    expect(screen.getByText("À jeun").className).toContain("whitespace-pre-wrap");
    expect(coche("Patient")).toBe("actuelle");
    expect(coche("Salle")).toBe("mienne");
    expect(coche("Note")).toBe("mienne");
    // Le curseur bouge juste après l'affichage.
    await vi.waitFor(() => {
      expect(document.activeElement).toBe(screen.getAllByRole("radio")[1]);
    });
    expect(fini).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("radio", { name: /Enregistré entre-temps\s*C/ }));
    await cliquer("Enregistrer ces choix");
    await vi.waitFor(() => {
      expect(fini).toHaveBeenCalledOnce();
    });
    expect(envois().at(-1)).toEqual([
      `PUT ${ADRESSE}?version=2`,
      { patient: "Issa", salle: "C", note: "À jeun" },
    ]);
  });

  it.each([
    ["Koffi", /^Koffi a modifié cet élément le 3 janvier 2020 à .+, pendant que vous l'écriviez/],
    [null, /^L'application a modifié cet élément le 3 janvier 2020/],
  ])("dit qui l'a changé : %s", async (nom, phrase) => {
    const suivi = {
      ...SANS_SUIVI,
      modifie_le: "2020-01-03T10:00:00Z",
      modifie_par: nom,
    };
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, version: 2, salle: "C", suivi });
    await cliquer("Enregistrer");
    expect((await screen.findByRole("alert")).textContent).toMatch(phrase);
  });

  it("n'accuse pas le dernier auteur d'un changement fait par une migration", async () => {
    const suivi = {
      ...SANS_SUIVI,
      modifie_le: "2020-01-03T10:00:00Z",
      modifie_par: "Koffi",
    };
    cleanup();
    render(<Essai element={{ ...LU, suivi }} />);
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, version: 2, salle: "C", suivi });
    await cliquer("Enregistrer");
    const annonce = (await screen.findByRole("alert")).textContent;
    expect(annonce).toMatch(/^Quelqu'un a modifié cet élément/);
    expect(annonce).not.toContain("Koffi");
  });

  it("recommence si l'élément change encore pendant le choix", async () => {
    essai.reponses[`GET ${ADRESSE}`] = [
      json({ ...LU, version: 2, salle: "C" }),
      json({ ...LU, version: 3, salle: "D", note: "À jeun" }),
    ];
    essai.reponses[`PUT ${ADRESSE}?version=2`] = refus(409, "Modifié.", { type: MODIFIE });
    essai.reponses[`PUT ${ADRESSE}?version=3`] = json(LU);
    await cliquer("Enregistrer");
    await screen.findByText("C");
    await cliquer("Enregistrer ces choix");
    await screen.findByText("D");
    expect(screen.queryByRole("group", { name: "Note" })).toBeNull();
    expect(coche("Salle")).toBe("mienne");
    await cliquer("Enregistrer ces choix");
    await vi.waitFor(() => {
      expect(fini).toHaveBeenCalledOnce();
    });
    expect(envois().at(-1)).toEqual([`PUT ${ADRESSE}?version=3`, MIENNE]);
  });

  it("ne demande rien si c'est son propre envoi, dont la réponse s'était perdue", async () => {
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, ...MIENNE, version: 2 });
    await cliquer("Enregistrer");
    await vi.waitFor(() => {
      expect(fini).toHaveBeenCalledOnce();
    });
    expect(screen.queryByRole("radio")).toBeNull();
  });

  it("montre deux valeurs différentes qui se lisent pareil", async () => {
    // Deux clients de même nom : comparer ce qui se lit effacerait un changement en silence.
    cleanup();
    essai.reponses["PUT /api/factures/un?version=1"] = refus(409, "Modifié.", { type: MODIFIE });
    essai.reponses["GET /api/factures/un"] = json({ id: "un", version: 2, client: "k2" });
    render(<HomonymesEnConflit />);
    await cliquer("Enregistrer");
    expect(await screen.findByRole("group", { name: "Client" })).toBeDefined();
    expect(fini).not.toHaveBeenCalled();
  });

  it("garde la saisie et dit la panne ou la suppression", async () => {
    essai.reponses[`GET ${ADRESSE}`] = refus(404, "Cet élément n'existe pas, ou plus.");
    await cliquer("Enregistrer");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Cet élément n'existe pas, ou plus.",
    );
    expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDefined();
    expect(fini).not.toHaveBeenCalled();
  });

  it("montre sous son champ la raison d'un refus des choix", async () => {
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, version: 2, salle: "C" });
    essai.reponses[`PUT ${ADRESSE}?version=2`] = refus(422, "Un champ ne convient pas.", {
      erreurs: [{ champ: "body.salle", message: "Déjà prise." }],
    });
    await cliquer("Enregistrer");
    await cliquer("Enregistrer ces choix");
    expect(await screen.findByText("Déjà prise.")).toBeDefined();
    expect(screen.getByRole("group", { name: "Salle" }).textContent).toContain("Déjà prise.");
  });

  it("dit quelle ligne d'une liste est refusée", async () => {
    // Les billets d'une réservation se choisissent d'un bloc : aucun champ ne porte « salle.1.film ».
    essai.reponses[`GET ${ADRESSE}`] = json({ ...LU, version: 2, salle: "C" });
    essai.reponses[`PUT ${ADRESSE}?version=2`] = refus(422, "Un champ ne convient pas.", {
      erreurs: [
        { champ: "body.salle.1.film", message: "Ce film n'existe plus." },
        { champ: "body.salles.0.film", message: "Rien à voir." },
      ],
    });
    await cliquer("Enregistrer");
    await cliquer("Enregistrer ces choix");
    expect(await screen.findByText("Ligne 2 : Ce film n'existe plus.")).toBeDefined();
    expect(screen.queryByText(/Rien à voir/)).toBeNull();
  });
});
