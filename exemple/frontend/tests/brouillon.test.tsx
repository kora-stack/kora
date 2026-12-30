import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { Champ, ChampLong, Choix, Coche, Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";

import { cliquer, COMPTE, CONNECTEE, essai, json, remplir } from "./fausse-api";

const LU = { id: "un", version: 1, patient: "Awa" };
/** Éléments sur lesquels la saisie a commencé, à chaque envoi. */
const departs: unknown[] = [];

/**
 * Formulaire d'un rendez-vous, avec tous les genres de champs.
 *
 * @param props - Propriétés.
 * @param props.element - Le rendez-vous à modifier. Absent pour un ajout.
 * @returns Le formulaire.
 */
function RendezVous({ element }: { element?: typeof LU }) {
  const { brouillon, depart, effacer } = useBrouillon("rendez-vous", element);
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs, _donnees, cle) => {
        departs.push(depart);
        await envoyer("POST", "/api/rendez-vous", valeurs, cle);
        effacer();
      }}
    >
      <Champ nom="patient" libelle="Patient" defaultValue={element?.patient} />
      <Champ nom="secret" libelle="Secret" type="password" />
      <Champ nom="code" libelle="Code" autoComplete="one-time-code" />
      <Choix
        nom="salle"
        libelle="Salle"
        options={[
          ["a", "A"],
          ["b", "B"],
        ]}
      />
      <ChampLong nom="remarque" libelle="Remarque" aide="Sur plusieurs lignes." />
      <Coche nom="urgent" libelle="Urgent" />
    </Formulaire>
  );
}

/**
 * Ouvre le formulaire, comme si la personne arrivait sur la page.
 *
 * @param element - Le rendez-vous à modifier.
 * @returns De quoi quitter la page.
 */
async function ouvrir(element?: typeof LU) {
  const { unmount } = render(
    <Connecte>
      <RendezVous {...(element && { element })} />
    </Connecte>,
  );
  await screen.findByLabelText("Patient");
  return unmount;
}

/**
 * Lit la valeur d'un champ.
 *
 * @param libelle - Son libellé.
 * @returns Sa valeur.
 */
const valeur = (libelle: string) => screen.getByLabelText<HTMLInputElement>(libelle).value;
/**
 * Dit si le formulaire annonce une saisie retrouvée.
 *
 * @returns Vrai si oui.
 */
const annoncee = () => screen.queryByText("Votre saisie a été retrouvée.") !== null;

beforeEach(() => {
  departs.length = 0;
});

describe("useBrouillon", () => {
  it("remet ce qui était tapé, sauf un mot de passe ou un code", async () => {
    const quitter = await ouvrir();
    expect(annoncee()).toBe(false);
    remplir("Patient", "Koffi");
    remplir("Secret", "bissap");
    remplir("Code", "123456");
    remplir("Salle", "b");
    remplir("Remarque", "Toux\nFièvre");
    fireEvent.click(screen.getByLabelText("Urgent"));
    quitter();
    expect(JSON.stringify(sessionStorage)).not.toMatch(/bissap|123456/);

    await ouvrir();
    expect(annoncee()).toBe(true);
    expect([valeur("Patient"), valeur("Secret"), valeur("Code"), valeur("Salle")]).toEqual([
      "Koffi",
      "",
      "",
      "b",
    ]);
    expect(valeur("Remarque")).toBe("Toux\nFièvre");
    expect(screen.getByLabelText<HTMLInputElement>("Urgent").checked).toBe(true);
  });

  it("repart de zéro quand on le demande, sans perdre le curseur", async () => {
    const quitter = await ouvrir(LU);
    remplir("Patient", "Koffi");
    quitter();
    const partir = await ouvrir({ ...LU, version: 2, patient: "Issa" });
    await cliquer("Repartir de zéro");
    expect(valeur("Patient")).toBe("Issa");
    expect(annoncee()).toBe(false);
    expect(document.activeElement).toBe(screen.getByLabelText("Patient"));
    essai.reponses["POST /api/rendez-vous"] = json({});
    await cliquer("Enregistrer");
    expect(departs).toEqual([{ ...LU, version: 2, patient: "Issa" }]);
    partir();
    await ouvrir();
    expect(annoncee()).toBe(false);
  });

  it("n'annonce rien si la personne a tout remis comme avant", async () => {
    const quitter = await ouvrir(LU);
    remplir("Patient", "Koffi");
    remplir("Patient", "Awa");
    quitter();
    await ouvrir(LU);
    expect(annoncee()).toBe(false);
  });

  it("garde l'élément lu au départ, pour qu'un changement fait entre-temps se voie", async () => {
    const quitter = await ouvrir(LU);
    remplir("Patient", "Koffi");
    quitter();
    await ouvrir({ ...LU, version: 2, patient: "Issa" });
    expect(valeur("Patient")).toBe("Koffi");
    essai.reponses["POST /api/rendez-vous"] = json({});
    await cliquer("Enregistrer");
    expect(departs).toEqual([LU]);
  });

  it("garde le numéro d'un envoi sans réponse : le répéter ne fait pas de doublon", async () => {
    essai.reponses["POST /api/rendez-vous"] = [
      () => {
        throw new TypeError("Failed to fetch");
      },
      json({}),
    ];
    const quitter = await ouvrir();
    remplir("Patient", "Koffi");
    await cliquer("Enregistrer");
    await screen.findByText("Le serveur ne répond pas.");
    quitter();
    const partir = await ouvrir();
    await cliquer("Enregistrer");
    await vi.waitFor(() => {
      expect(sessionStorage).toHaveLength(0);
    });
    const numeros = vi
      .mocked(fetch)
      .mock.calls.map(([, options]) => new Headers(options?.headers).get("idempotency-key"))
      .filter(Boolean);
    expect(numeros).toHaveLength(2);
    expect(numeros[0]).toBe(numeros[1]);
    partir();
    await ouvrir();
    expect(annoncee()).toBe(false);
  });

  it("efface la saisie d'une personne quand une autre se connecte", async () => {
    const quitter = await ouvrir();
    remplir("Patient", "Koffi");
    quitter();
    essai.reponses["GET /api/session"] = json({
      ...CONNECTEE,
      compte: { ...COMPTE, id: "019b6e00-0000-7000-8000-000000000002", email: "issa@exemple.ci" },
    });
    await ouvrir();
    expect(annoncee()).toBe(false);
    expect(sessionStorage).toHaveLength(0);
  });

  it.each([
    ["interdit d'y écrire", () => vi.spyOn(Storage.prototype, "setItem")],
    ["interdit d'y lire", () => vi.spyOn(Storage.prototype, "getItem")],
  ])("marche sans brouillon si le navigateur %s", async (_cas, espionner) => {
    const espion = espionner().mockImplementation(() => {
      throw new DOMException("refusé", "QuotaExceededError");
    });
    essai.reponses["POST /api/rendez-vous"] = json({});
    await ouvrir();
    remplir("Patient", "Koffi");
    await cliquer("Enregistrer");
    await vi.waitFor(() => {
      expect(departs).toHaveLength(1);
    });
    espion.mockRestore();
  });

  it("ignore une saisie illisible", async () => {
    sessionStorage.setItem("kora:brouillon:rendez-vous", "{abîmée");
    await ouvrir();
    expect(annoncee()).toBe(false);
  });
});
