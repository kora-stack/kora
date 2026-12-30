import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { useBrouillon } from "@/components/brouillon";
import { Connecte } from "@/components/connecte";
import { SessionPartagee } from "@/components/session-partagee";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useNombreAValider } from "@/components/validation/nombre";
import { alertesMasquees, masquerLesAlertes } from "@/lib/alertes";
import { DROITS_CHANGES, envoyer } from "@/lib/api";

import { cliquer, COMPTE, CONNECTEE, essai, json, plusTard, remplir } from "./fausse-api";

/** Où l'onglet garde la saisie de {@link Course}, et les alertes masquées. */
const COURSE = "kora:brouillon:course";
const MASQUEES = "kora:alertes-masquees";
/** La sœur d'Awa, sur le même téléphone. Elle a aussi la même adresse : seul son compte diffère. */
const MARIAM = { ...COMPTE, id: "019b6e00-0000-7000-8000-000000000002", nom: "Mariam" };
/** Ce qu'un onglet ouvert avant la mise à jour a gardé : la personne y est son adresse. */
const ANCIENNE = { personne: COMPTE.email, valeurs: [["client", "Koffi"]] };

/**
 * Formulaire d'une course de taxi.
 *
 * @returns Le formulaire.
 */
function Course() {
  const { brouillon, effacer } = useBrouillon("course");
  return (
    <Formulaire
      bouton="Enregistrer"
      brouillon={brouillon}
      envoyer={async (valeurs, _donnees, cle) => {
        await envoyer("POST", "/api/courses", valeurs, cle);
        effacer();
      }}
    >
      <Champ nom="client" libelle="Client" />
    </Formulaire>
  );
}

/**
 * Application réduite à une page, qui change quand son nom change.
 *
 * @param props - Propriétés du composant.
 * @param props.page - Nom de la page.
 * @returns L'application.
 */
function Application({ page }: { page: string }) {
  return (
    <SessionPartagee>
      <Connecte key={page}>
        <Course />
      </Connecte>
    </SessionPartagee>
  );
}

/**
 * Ouvre la page pour une personne.
 *
 * @param compte - Son compte.
 * @returns De quoi changer de page, ou quitter l'application.
 */
async function ouvrir(compte = COMPTE) {
  essai.reponses["GET /api/session"] = json({ ...CONNECTEE, compte });
  const { rerender, unmount } = render(<Application page="Courses" />);
  await screen.findByLabelText("Client");
  return {
    changerDePage: () => {
      rerender(<Application page="Clients" />);
    },
    quitter: unmount,
  };
}

/**
 * Lit le client de la course.
 *
 * @returns Ce que montre le champ.
 */
const client = () => screen.getByLabelText<HTMLInputElement>("Client").value;

beforeEach(() => {
  sessionStorage.clear();
});

describe("Deux personnes sur le même navigateur", () => {
  it("une saisie se range sous le compte, jamais sous l'adresse", async () => {
    await ouvrir();
    remplir("Client", "Koffi");
    expect(sessionStorage.getItem(COURSE)).toContain(COMPTE.id);
    expect(JSON.stringify(sessionStorage)).not.toContain(COMPTE.email);
  });

  it("la seconde ne retrouve pas la saisie de la première, même avec la même adresse", async () => {
    const { quitter } = await ouvrir();
    remplir("Client", "Koffi");
    quitter();
    await ouvrir(MARIAM);
    expect(client()).toBe("");
    expect(sessionStorage).toHaveLength(0);
  });

  it("la première garde sa saisie si son adresse change", async () => {
    const { quitter } = await ouvrir();
    remplir("Client", "Koffi");
    quitter();
    await ouvrir({ ...COMPTE, email: "awa@nouvelle.ci" });
    expect(client()).toBe("Koffi");
  });

  it("la seconde ne voit pas la page déjà remplie, quand elle entre dans un autre onglet", async () => {
    await ouvrir();
    remplir("Client", "Koffi");
    const relecture = plusTard(json({ ...CONNECTEE, compte: MARIAM }));
    essai.reponses["GET /api/session"] = relecture.reponse;
    act(() => {
      window.dispatchEvent(new Event(DROITS_CHANGES));
    });
    await relecture.arriver();
    expect(client()).toBe("");
    remplir("Client", "Fatou");
    expect(sessionStorage.getItem(COURSE)).toContain(MARIAM.id);
  });

  it("la seconde perd de vue la saisie que la page suivante montrait avant de relire la session", async () => {
    const { changerDePage } = await ouvrir();
    remplir("Client", "Koffi");
    const relecture = plusTard(json({ ...CONNECTEE, compte: MARIAM }));
    essai.reponses["GET /api/session"] = relecture.reponse;
    changerDePage();
    expect(client()).toBe("Koffi");
    await relecture.arriver();
    expect(client()).toBe("");
    expect(sessionStorage).toHaveLength(0);
  });
});

describe("Ce qui arrive trop tard", () => {
  it("un envoi de la première n'efface pas la saisie de la seconde", async () => {
    const { quitter } = await ouvrir();
    remplir("Client", "Koffi");
    const envoi = plusTard(json({}));
    essai.reponses["POST /api/courses"] = envoi.reponse;
    await cliquer("Enregistrer");
    quitter();
    await ouvrir(MARIAM);
    remplir("Client", "Fatou");
    await envoi.arriver();
    expect(sessionStorage.getItem(COURSE)).toContain("Fatou");
  });

  it("le nombre à valider de la première ne se montre pas à la seconde", async () => {
    /**
     * Montre le nombre, comme le menu.
     *
     * @returns Le nombre.
     */
    function Menu() {
      return <p>À valider : {useNombreAValider(true)}</p>;
    }
    const demandes = "GET /api/validation/demandes?nombre=1";
    essai.reponses[demandes] = json({ total: 7, pages: 7, elements: [] });
    essai.reponses["GET /api/session"] = json(CONNECTEE);
    const { unmount } = render(
      <Connecte>
        <Menu />
      </Connecte>,
    );
    await screen.findByText("À valider : 7");
    unmount();
    essai.reponses[demandes] = plusTard(json({})).reponse;
    essai.reponses["GET /api/session"] = json({ ...CONNECTEE, compte: MARIAM });
    render(
      <Connecte>
        <Menu />
      </Connecte>,
    );
    expect((await screen.findByText(/À valider/)).textContent).toBe("À valider : 0");
  });
});

describe("Une saisie d'avant la mise à jour", () => {
  it("est retrouvée par la même personne, puis rangée sous son compte", async () => {
    sessionStorage.setItem(COURSE, JSON.stringify(ANCIENNE));
    await ouvrir();
    expect(client()).toBe("Koffi");
    expect(JSON.parse(sessionStorage.getItem(COURSE) ?? "")).toEqual({
      ...ANCIENNE,
      personne: COMPTE.id,
    });
  });

  it("n'est reprise qu'une fois : une autre qui a la même adresse ne la voit plus", async () => {
    sessionStorage.setItem(COURSE, JSON.stringify(ANCIENNE));
    const { quitter } = await ouvrir();
    quitter();
    await ouvrir(MARIAM);
    expect(client()).toBe("");
    expect(sessionStorage).toHaveLength(0);
  });

  it("disparaît sans être montrée si une autre personne entre", async () => {
    sessionStorage.setItem(COURSE, JSON.stringify(ANCIENNE));
    await ouvrir({ ...MARIAM, email: "mariam@exemple.ci" });
    expect(client()).toBe("");
    expect(sessionStorage).toHaveLength(0);
  });
});

describe("Les alertes masquées", () => {
  const LUE = { cle: "disque:presque", nom: "", constat: "", depuis: "" };

  it("se rangent sous le compte, et ne valent pas pour une autre à la même adresse", () => {
    masquerLesAlertes(COMPTE, [LUE]);
    expect(sessionStorage.getItem(MASQUEES)).not.toContain(COMPTE.email);
    expect(alertesMasquees(COMPTE)).toEqual([LUE.cle]);
    expect(alertesMasquees(MARIAM)).toEqual([]);
  });

  it("restent masquées après la mise à jour, pour la même personne seulement", () => {
    sessionStorage.setItem(MASQUEES, `${COMPTE.email} ${LUE.cle}`);
    expect(alertesMasquees({ ...MARIAM, email: "mariam@exemple.ci" })).toEqual([]);
    expect(alertesMasquees(COMPTE)).toEqual([LUE.cle]);
    expect(sessionStorage.getItem(MASQUEES)).toBe(`${COMPTE.id} ${LUE.cle}`);
  });
});
