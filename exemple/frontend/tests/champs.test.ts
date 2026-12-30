import { describe, expect, it } from "vitest";

import { ErreurApi } from "@/lib/api";
import {
  aPartirDe,
  apres,
  borne,
  deLaForme,
  duPays,
  lignes,
  lireSaisie,
  montrerArgent,
  montrerDate,
  montrerDateHeure,
  montrerEntier,
  montrerNombre,
  montrerHeure,
  montrerMoment,
  montrerPlusieurs,
  montrerSuivi,
  plusieurs,
} from "@/lib/champs";
import { ecrireLignes } from "@/lib/lignes";

import { SANS_SUIVI } from "./fausse-api";

/**
 * Lit une saisie qui doit être refusée.
 *
 * @param lecture - La lecture.
 * @returns Les champs refusés, avec la raison de chacun.
 */
function refuses(lecture: () => unknown): Record<string, string> {
  try {
    lecture();
  } catch (erreur) {
    if (!(erreur instanceof ErreurApi)) throw erreur;
    return Object.fromEntries(
      (erreur.probleme?.erreurs ?? []).map(({ champ, message }) => [champ, message]),
    );
  }
  throw new Error("la saisie est acceptée");
}

describe("lireSaisie", () => {
  it("met chaque champ dans la forme du contrat", () => {
    const valeurs = {
      numero: "F-1",
      quantite: "1 250",
      montant: "1 250,5",
      echeance: "2026-12-31",
      payee: "on",
    };
    expect(
      lireSaisie(valeurs, {
        numero: "texte",
        quantite: "entier",
        montant: "argent",
        echeance: "date",
        payee: "oui-non",
      }),
    ).toEqual({
      numero: "F-1",
      quantite: 1250,
      montant: "1250.5",
      echeance: "2026-12-31",
      payee: true,
    });
  });

  it("lit une case vide comme « non », et un champ facultatif vide comme null", () => {
    expect(
      lireSaisie(
        { client: " ", quantite: "", montant: "", echeance: "" },
        {
          client: "texte?",
          quantite: "entier?",
          montant: "argent?",
          echeance: "date?",
          payee: "oui-non",
        },
      ),
    ).toEqual({ client: null, quantite: null, montant: null, echeance: null, payee: false });
  });

  it("lit un choix par son code, et le vide comme null s'il est facultatif", () => {
    const STATUT = { brouillon: "Brouillon", v_2024: "2024" } as const;
    const lue = lireSaisie(
      { statut: "v_2024", motif: "", suite: "brouillon" },
      { statut: STATUT, motif: [STATUT, "?"], suite: [STATUT, "?"] },
    );
    expect(lue).toEqual({ statut: "v_2024", motif: null, suite: "brouillon" });
    // Le type est celui du contrat : une liste qui en oublie une valeur ne se compile pas.
    const statut: "brouillon" | "v_2024" = lue.statut;
    const motif: "brouillon" | "v_2024" | null = lue.motif;
    expect([statut, motif]).toEqual(["v_2024", null]);
  });

  it("refuse un choix vide, ou une valeur qui n'est pas dans la liste", () => {
    const STATUT = { brouillon: "Brouillon" };
    const forme = { statut: STATUT, motif: STATUT, suite: [STATUT, "?"] } as const;
    // « constructor » existe dans tout objet, sans être dans la liste.
    expect(
      refuses(() => lireSaisie({ statut: "", motif: "retiree", suite: "constructor" }, forme)),
    ).toEqual({
      "body.statut": "Ce champ est obligatoire.",
      "body.motif": "Choisissez dans la liste.",
      "body.suite": "Choisissez dans la liste.",
    });
  });

  it.each([
    ["0", "0"],
    ["-12,50", "-12.50"],
    ["1250.75", "1250.75"],
    ["1\u202f250,50", "1250.50"],
    ["1\u00a0250", "1250"],
    ["999 999 999 999,99", "999999999999.99"],
  ])("lit la somme « %s »", (texte, somme) => {
    expect(lireSaisie({ montant: texte }, { montant: "argent" })).toEqual({ montant: somme });
  });

  it.each(["", "douze", "1.250", "1,250.50", "1.250,50", "1e3", "12,", ",5", "--1", "0x10"])(
    "refuse la somme « %s »",
    (texte) => {
      // « 1.250 » vaut mille deux cent cinquante pour l'un, un et quart pour l'autre.
      expect(
        Object.keys(refuses(() => lireSaisie({ montant: texte }, { montant: "argent" }))),
      ).toEqual(["body.montant"]);
    },
  );

  it.each([
    ["37,8", "37.8"],
    ["-18", "-18"],
    ["1\u202f250,125", "1250.125"],
    ["0.125", "0.125"],
    ["1,250", "1.250"],
  ])("lit le nombre « %s »", (texte, nombre) => {
    expect(lireSaisie({ poids: texte }, { poids: "nombre" })).toEqual({ poids: nombre });
  });

  // « 1.250 » : mille deux cent cinquante, ou un et quart.
  it.each(["", "douze", "1.250", "12,5 kg", "1e3", "12,"])("refuse le nombre « %s »", (texte) => {
    expect(Object.keys(refuses(() => lireSaisie({ poids: texte }, { poids: "nombre" })))).toEqual([
      "body.poids",
    ]);
  });

  it("laisse vide un nombre facultatif", () => {
    expect(lireSaisie({ poids: "" }, { poids: "nombre?" })).toEqual({ poids: null });
  });

  it.each(["", "1,5", "1.5", "douze", "1e3", "9007199254740993"])(
    "refuse le nombre « %s »",
    (texte) => {
      expect(
        Object.keys(refuses(() => lireSaisie({ quantite: texte }, { quantite: "entier" }))),
      ).toEqual(["body.quantite"]);
    },
  );

  it.each([
    ["entier", { min: "0", max: "50" }, ["0", "12", "50"], ["-1", "51"], "Entre 0 et 50."],
    ["entier", { max: "-10" }, ["-10", "-400"], ["-9", "0"], "-10 au plus."],
    [
      "nombre",
      { min: "36.5", max: "42" },
      ["36,5", "42.0"],
      ["36,49", "42,1"],
      "Entre 36,5 et 42.",
    ],
    ["nombre", { min: "-0.5" }, ["-0,5", "0", "-0,25"], ["-0,6", "-1"], "-0,5 au moins."],
    ["argent", { min: "1250.50" }, ["1250,5"], ["1250,49"], "1\u202f250,50 au moins."],
    // Un nombre de JavaScript confondrait les deux.
    ["nombre", { max: "9007199254740992" }, [], ["9007199254740993"], /au plus\.$/],
  ] as const)(
    "garde un champ « %s » entre ses bornes %j",
    (genre, bornes, admis, refusees, dit) => {
      const lire = (texte: string) =>
        lireSaisie({ remise: texte }, { remise: borne(genre, bornes) });
      for (const texte of admis) expect(lire(texte)).toBeDefined();
      for (const texte of refusees) {
        expect(refuses(() => lire(texte))["body.remise"]).toEqual(
          typeof dit === "string" ? dit : expect.stringMatching(dit),
        );
      }
    },
  );

  it("dit d'abord qu'un champ borné est vide ou mal écrit", () => {
    const forme = { remise: borne("entier", { min: "0" }), rabais: borne("argent?", { min: "0" }) };
    expect(lireSaisie({ remise: "5", rabais: "" }, forme)).toEqual({ remise: 5, rabais: null });
    expect(refuses(() => lireSaisie({ remise: "", rabais: "x" }, forme))).toEqual({
      "body.remise": "Ce champ est obligatoire.",
      "body.rabais": "Écrivez une somme comme 1250,50 : 2 chiffres au plus après la virgule.",
    });
  });

  it("garde aussi les bornes d'une ligne", () => {
    const forme = { billets: lignes({ places: borne("entier", { min: "1", max: "9" }) }) };
    const valeurs = { billets: ecrireLignes([""]), "billets.0.places": "10" };
    expect(refuses(() => lireSaisie(valeurs, forme))).toEqual({
      "body.billets.0.places": "Entre 1 et 9.",
    });
  });

  it("lit les cases cochées d'un champ, dans l'ordre de la liste", () => {
    const allergies = { lait: "Lait", arachide: "Arachide", oeuf: "Œuf" };
    const forme = { allergies: plusieurs(allergies), autres: plusieurs(allergies, "?") };
    const cochees = { "allergies=oeuf": "oeuf", "allergies=lait": "lait", "allergies=sel": "sel" };
    const lue = lireSaisie(cochees, forme);
    expect(lue).toEqual({ allergies: ["lait", "oeuf"], autres: null });
    expect(montrerPlusieurs(lue.allergies, allergies)).toBe("Lait, Œuf");
    expect(refuses(() => lireSaisie({}, forme))).toEqual({
      "body.allergies": "Cochez au moins un choix.",
    });
    const repas = { repas: lignes({ regimes: plusieurs(allergies) }) };
    const valeurs = { repas: ecrireLignes([""]), "repas.0.regimes=lait": "lait" };
    expect(lireSaisie(valeurs, repas)).toEqual({ repas: [{ id: null, regimes: ["lait"] }] });
  });

  it("refuse tous les mauvais champs à la fois, facultatifs compris", () => {
    expect(
      refuses(() =>
        lireSaisie(
          { quantite: "x", montant: "1,234", numero: "" },
          { quantite: "entier", montant: "argent?", numero: "texte" },
        ),
      ),
    ).toEqual({
      "body.quantite": "Écrivez un nombre entier, comme 1250.",
      "body.montant": "Écrivez une somme comme 1250,50 : 2 chiffres au plus après la virgule.",
      "body.numero": "Ce champ est obligatoire.",
    });
  });
});

describe("une heure", () => {
  it("se lit à la minute, à l'heure du lieu", () => {
    const forme = { ouvre: "heure", seance: "date-heure" } as const;
    expect(lireSaisie({ ouvre: "14:30", seance: "2026-03-12T20:30" }, forme)).toEqual({
      ouvre: "14:30",
      seance: "2026-03-12T20:30",
    });
    // Certains navigateurs ajoutent les secondes.
    expect(lireSaisie({ ouvre: "14:30:00", seance: "2026-03-12T20:30:00" }, forme)).toEqual({
      ouvre: "14:30",
      seance: "2026-03-12T20:30",
    });
  });

  it("peut rester vide si elle est facultative, et se tape à la main sans sélecteur", () => {
    expect(
      lireSaisie({ ouvre: "", seance: " " }, { ouvre: "heure?", seance: "date-heure?" }),
    ).toEqual({ ouvre: null, seance: null });
    expect(
      refuses(() => lireSaisie({ ouvre: "" }, { ouvre: "heure", seance: "date-heure" })),
    ).toEqual({
      "body.ouvre": "Ce champ est obligatoire.",
      "body.seance": "Ce champ est obligatoire.",
    });
    expect(
      refuses(() =>
        lireSaisie({ ouvre: "midi", seance: "demain" }, { ouvre: "heure", seance: "date-heure" }),
      ),
    ).toEqual({
      "body.ouvre": "Écrivez une heure, comme 14:30.",
      "body.seance": "Écrivez une date et son heure, comme 2026-12-31T20:30.",
    });
  });
});

describe("montrer", () => {
  it.each([
    ["0.00", "0"],
    ["999.00", "999"],
    ["1250.50", "1\u202f250,50"],
    ["-1250.05", "-1\u202f250,05"],
    ["999999999999.99", "999\u202f999\u202f999\u202f999,99"],
    // PostgreSQL rend toujours deux décimales, mais une règle du module peut calculer.
    ["12.5", "12,50"],
    ["12", "12"],
  ])("la somme %s", (somme, texte) => {
    expect(montrerArgent(somme)).toBe(texte);
  });

  it("une heure, seule ou avec sa date", () => {
    expect(montrerHeure("14:30")).toBe("14\u00a0h\u00a030");
    // La base écrit aussi les secondes : le journal montre la même chose que la page.
    expect(montrerHeure("08:05:00")).toBe("8\u00a0h\u00a005");
    expect(montrerDateHeure("2026-03-12T20:30")).toBe("12/03/2026 à 20\u00a0h\u00a030");
    expect(montrerDateHeure("2026-03-12 00:05:00")).toBe("12/03/2026 à 0\u00a0h\u00a005");
  });

  it.each([
    ["37.8", "°C", "37,8\u00a0°C"],
    ["12.500", "kg", "12,5\u00a0kg"],
    ["18.0", "%", "18\u00a0%"],
    ["-1250.250", "", "-1\u202f250,25"],
    ["0.050", "L", "0,05\u00a0L"],
    ["8.0", "L/100 km", "8\u00a0L/100\u00a0km"],
  ])("le nombre %s, en « %s »", (nombre, unite, texte) => {
    expect(montrerNombre(nombre, unite)).toBe(texte);
  });

  it("un nombre entier avec son unité", () => {
    expect(montrerEntier(1250, "min")).toBe("1\u202f250\u00a0min");
  });

  it("un nombre entier et une date", () => {
    expect(montrerEntier(-1234567)).toBe("-1\u202f234\u202f567");
    expect(montrerEntier(12)).toBe("12");
    expect(montrerDate("2026-01-31")).toBe("31/01/2026");
  });

  it.each([
    [new Date(2026, 0, 3, 9, 5), "aujourd'hui à 9\u00a0h\u00a005"],
    [new Date(2026, 0, 2, 23, 59), "hier à 23\u00a0h\u00a059"],
    [new Date(2026, 0, 1, 0, 0), "le 1er janvier à 0\u00a0h\u00a000"],
    [new Date(2025, 11, 31, 14, 32), "le 31 décembre 2025 à 14\u00a0h\u00a032"],
    // L'horloge de ce poste retarde sur celle du serveur : ce n'est pas « demain ».
    [new Date(2026, 0, 4, 0, 1), "le 4 janvier à 0\u00a0h\u00a001"],
  ])("le moment %s", (moment, texte) => {
    expect(montrerMoment(moment.toISOString(), new Date(2026, 0, 3, 10))).toBe(texte);
  });

  it("qui a ajouté et modifié, sans rien inventer", () => {
    const maintenant = new Date(2026, 0, 3, 18);
    const suivi = {
      ...SANS_SUIVI,
      ajoute_le: new Date(2026, 0, 2, 14, 32).toISOString(),
      ajoute_par: "Awa",
      modifie_le: new Date(2026, 0, 3, 9, 10).toISOString(),
    };
    const lu = (...options: Parameters<typeof montrerSuivi>) =>
      montrerSuivi(...options).replaceAll("\u00a0", " ");
    expect(lu(suivi, true, maintenant)).toBe(
      "Ajoutée par Awa hier à 14 h 32. Modifiée par l'application aujourd'hui à 9 h 10.",
    );
    expect(lu({ ...suivi, modifie_le: null }, false, maintenant)).toBe(
      "Ajouté par Awa hier à 14 h 32.",
    );
    // Un élément d'avant ce suivi.
    const ancien = { ...suivi, ajoute_le: null, ajoute_par: null };
    expect(lu({ ...ancien, modifie_par: "Koffi" }, false, maintenant)).toBe(
      "Modifié par Koffi aujourd'hui à 9 h 10.",
    );
    expect(lu({ ...ancien, modifie_le: null }, false, maintenant)).toBe("");
  });

  it.each([
    [new Date(2026, 0, 31, 9, 10), "dans 29 jours"],
    // Minuit passe entre les deux : c'est demain, même dans moins d'une heure.
    [new Date(2026, 0, 3, 0, 5), "demain à 0 h 05"],
    [new Date(2026, 0, 2, 23, 50), "aujourd'hui à 23 h 50"],
    // Le ménage n'est pas encore passé.
    [new Date(2026, 0, 1, 9, 10), "hier à 9 h 10"],
    // L'heure d'été commence entre les deux.
    [new Date(2026, 3, 2, 0, 30), "dans 90 jours"],
  ])("qui a supprimé, et quand cela s'efface : %s", (efface, quand) => {
    const suivi = {
      ...SANS_SUIVI,
      ajoute_le: new Date(2025, 0, 1).toISOString(),
      ajoute_par: "Awa",
      supprime_le: new Date(2026, 0, 1, 9, 10).toISOString(),
      supprime_par: "Koffi",
      efface_le: efface.toISOString(),
    };
    const lu = montrerSuivi(suivi, true, new Date(2026, 0, 2, 23, 40));
    expect(lu.replaceAll("\u00a0", " ")).toBe(
      `Supprimée par Koffi hier à 9 h 10. Effacée pour de bon ${quand}.`,
    );
  });

  it("garde le type de chaque champ, qu'il ait des bornes, un pays ou une forme", () => {
    // Le type annoncé compte autant que la valeur : `pnpm typecheck` le vérifie.
    const lue: {
      froid: number | null;
      places: number;
      mobile: string;
      fixe: string | null;
      plaque: string;
      carte: string | null;
    } = lireSaisie(
      { froid: "", places: "4", mobile: "07 01 02 03 04", fixe: "", plaque: "ab123cd", carte: "" },
      {
        froid: borne("entier?", { min: "0" }),
        places: borne("entier", { min: "1" }),
        mobile: duPays("telephone", "CI"),
        fixe: duPays("telephone?", "CI"),
        plaque: deLaForme("texte", "AA-000-AA"),
        carte: deLaForme("texte?", "CI-0000"),
      },
    );
    expect(lue).toEqual({
      froid: null,
      places: 4,
      mobile: "+225 07 01 02 03 04",
      fixe: null,
      plaque: "AB-123-CD",
      carte: null,
    });
  });

  it("ce qui se relit sans changer", () => {
    for (const somme of ["1250.50", "-999999999999.99"]) {
      expect(lireSaisie({ montant: montrerArgent(somme) }, { montant: "argent" }).montant).toBe(
        somme,
      );
    }
  });
});

describe("une date qui en suit une autre", () => {
  /** Un séjour à l'hôtel, le ménage de la chambre, et une séance de cinéma. */
  const SEJOUR = {
    // Avant celle qu'elle suit : l'ordre des champs ne compte pas.
    depart: apres("date", "arrivee", "Arrivée"),
    arrivee: "date",
    menage: aPartirDe("date?", "depart", "Départ"),
    debut: "date-heure?",
    fin: apres("date-heure?", "debut", "Début"),
  } as const;

  it("laisse passer des dates dans l'ordre, et attend celle qui manque", () => {
    const dates = { arrivee: "2027-03-12", depart: "2027-03-13", menage: "2027-03-13" };
    expect(lireSaisie({ ...dates, fin: "2027-03-12T20:30" }, SEJOUR)).toEqual({
      ...dates,
      debut: null,
      fin: "2027-03-12T20:30",
    });
  });

  it("dit la date à dépasser, avec la phrase de l'API", () => {
    const lire = () =>
      lireSaisie(
        {
          arrivee: "2027-03-12",
          depart: "2027-03-12",
          menage: "2027-03-11",
          debut: "2027-03-12T20:30",
          fin: "2027-03-12T20:30",
        },
        SEJOUR,
      );
    expect(refuses(lire)).toEqual({
      "body.depart": "Donnez une date après « Arrivée » (12/03/2027).",
      "body.menage":
        "Donnez une date à partir de « Départ » (12/03/2027) : le même jour ou plus tard.",
      "body.fin": "Donnez une date après « Début » (12/03/2027 à 20\u00a0h\u00a030).",
    });
  });

  it("dit une heure à partir d'une autre", () => {
    const forme = { debut: "date-heure", fin: aPartirDe("date-heure", "debut", "Début") } as const;
    const debut = "2027-03-12T20:30";
    expect(lireSaisie({ debut, fin: debut }, forme).fin).toBe(debut);
    expect(refuses(() => lireSaisie({ debut, fin: "2027-03-12T20:29" }, forme))).toEqual({
      "body.fin":
        "Donnez une date à partir de « Début » (12/03/2027 à 20\u00a0h\u00a030) : au même moment ou plus tard.",
    });
  });

  it("ne compare pas une date que la page ne montre pas, ni une date refusée", () => {
    const { depart } = SEJOUR;
    expect(lireSaisie({ depart: "2027-03-12" }, { depart }).depart).toBe("2027-03-12");
    expect(
      refuses(() => lireSaisie({ depart: "2027-03-12" }, { depart, arrivee: "date" })),
    ).toEqual({
      "body.arrivee": "Ce champ est obligatoire.",
    });
  });

  it.each(["12027-03-13", "13/03/2027"])(
    "laisse l'API juger une date mal écrite : %s",
    (depart) => {
      const { arrivee } = SEJOUR;
      const forme = { depart: SEJOUR.depart, arrivee };
      expect(lireSaisie({ arrivee: "2027-03-12", depart }, forme).depart).toBe(depart);
      expect(lireSaisie({ arrivee: depart, depart: "2027-03-12" }, forme).arrivee).toBe(depart);
    },
  );

  it("place le refus dans la bonne ligne", () => {
    const etapes = lignes({ debut: "date", fin: apres("date", "debut", "Début") });
    const valeurs = {
      etapes: ecrireLignes(["", ""]),
      "etapes.0.debut": "2027-03-12",
      "etapes.0.fin": "2027-03-13",
      "etapes.1.debut": "2027-03-12",
      "etapes.1.fin": "2027-03-12",
    };
    expect(refuses(() => lireSaisie(valeurs, { etapes }))).toEqual({
      "body.etapes.1.fin": "Donnez une date après « Début » (12/03/2027).",
    });
  });
});
