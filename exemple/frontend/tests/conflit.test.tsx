import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useModification } from "@/components/conflit";
import { Formulaire } from "@/components/ui/formulaire";
import { MODIFIE } from "@/lib/api";

import { cliquer, essai, json, refus } from "./fausse-api";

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
 * @returns Le formulaire, ou le conflit.
 */
function Essai() {
  const { modifier, conflit } = useModification<Saisie>({
    adresse: "/api/rendez-vous",
    element: LU,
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
    expect(document.activeElement).toBe(screen.getAllByRole("radio")[1]);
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
});
