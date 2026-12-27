/**
 * Mots et saisie des circuits de validation.
 *
 * L'API dit « a_valider », « renvoie » ou « jusqu_a ». Une personne lit « À valider », « a renvoyé
 * pour correction » ou « Jusqu'à 100 000 ».
 */
import type {
  CircuitDuModule,
  Decideur,
  Etape,
  EtapeBloquee,
  Etat,
  EtatDeLElement,
  Geste,
  Tranche,
} from "@/contrats/validation";
import { ErreurApi } from "@/lib/api";
import { lireSaisie, montrerArgent } from "@/lib/champs";
import { nomDuLien } from "@/lib/liens";

/** Annonce qu'une demande vient d'être envoyée ou décidée : le nombre à côté de « À valider » change. */
export const DEMANDES_CHANGEES = "kora:demandes-changees";

/** Nom de chaque état d'une demande. */
export const ETATS: Readonly<Record<Etat, string>> = {
  a_valider: "À valider",
  validee: "Validée",
  refusee: "Refusée",
  renvoyee: "Renvoyée pour correction",
  reprise: "Reprise",
  rouverte: "Rouverte",
};

/** Ce qu'a fait une personne, à la suite de son nom. */
export const GESTES_FAITS: Readonly<Record<Geste, string>> = {
  valide: "a validé",
  renvoie: "a renvoyé pour correction",
  refuse: "a refusé",
  reprend: "a repris sa demande",
  rouvre: "a rouvert",
};

/** Ce que peut faire une personne sur ce qu'elle a saisi elle-même. */
export const SA_SAISIE: Readonly<Record<Etape["sa_saisie"], string>> = {
  jamais: "Jamais",
  seule: "Seulement si personne d'autre ne le peut",
  plafond: "Jusqu'à un montant",
};

/** Libellé de chaque champ d'une étape, à l'écran et dans un refus. */
export const CHAMPS_D_UNE_ETAPE = {
  nom: "Nom de l'étape",
  roles: "Rôles qui décident",
  comptes: "Ajouter une personne qui décide",
  sa_saisie: "Peut-on valider ce que l'on a saisi soi-même ?",
  plafond: "Montant le plus haut, pour sa propre saisie",
  document: "Document exigé",
} as const;

/** Une étape vide, que l'on va remplir. Personne ne valide sa propre saisie tant qu'on ne le dit pas. */
export const ETAPE_VIDE: Etape = {
  nom: "",
  roles: [],
  comptes: [],
  meme_equipe: false,
  sa_saisie: "jamais",
  plafond: null,
  document: null,
};

/**
 * Donne le nom de l'état d'un élément.
 *
 * @param etat - Son état.
 * @param feminin - Vrai pour « une dépense » : « Validée ».
 * @returns Le nom.
 */
export function nommerLEtat(etat: EtatDeLElement, feminin = false): string {
  if (etat === "en_preparation") return "En préparation";
  if (etat === "a_valider") return "À valider";
  return (etat === "validee" ? "Validé" : "Refusé") + (feminin ? "e" : "");
}

/**
 * Écrit ce qui a choisi les étapes d'une demande.
 *
 * @param demande - La demande : sa valeur, et si c'est un choix.
 * @param demande.valeur - Un montant tel que l'API le donne, ou le nom d'un choix.
 * @param demande.choix - Vrai pour un choix.
 * @returns « 800 000 », ou « Achat ».
 */
export function montrerLaValeur({ valeur, choix }: { valeur: string; choix: boolean }): string {
  return choix ? valeur : montrerArgent(valeur);
}

/**
 * Énumère les personnes qui peuvent décider.
 *
 * @param noms - Les premières.
 * @param nombre - Combien elles sont en tout.
 * @returns « Awa, Koffi et 3 autres », ou « personne ».
 */
export function enumerer(noms: readonly string[], nombre: number): string {
  const autres = nombre - noms.length;
  if (noms.length === 0) return "personne";
  if (autres > 0) return `${noms.join(", ")} et ${String(autres)} autre${autres > 1 ? "s" : ""}`;
  if (noms.length === 1) return noms[0] ?? "";
  return `${noms.slice(0, -1).join(", ")} ou ${noms.at(-1) ?? ""}`;
}

/**
 * Dit à quels éléments vaut une partie d'un circuit.
 *
 * @param circuit - Le circuit, qui nomme ses choix.
 * @param tranches - Toutes ses parties, dans l'ordre.
 * @param rang - Place de celle-ci.
 * @returns « Jusqu'à 100 000 », « Au-delà », « Dans tous les cas » ou le nom d'un choix.
 */
export function nommerLaTranche(
  circuit: Pick<CircuitDuModule, "choix">,
  tranches: readonly Pick<Tranche, "jusqu_a" | "valeur">[],
  rang: number,
): string {
  const { jusqu_a = null, valeur = null } = tranches[rang] ?? {};
  if (circuit.choix) {
    return circuit.choix.find((choix) => choix.valeur === valeur)?.nom ?? valeur ?? "";
  }
  if (jusqu_a !== null) return `Jusqu'à ${montrerArgent(jusqu_a)}`;
  return tranches.length > 1 ? "Au-delà" : "Dans tous les cas";
}

/**
 * Écrit une étape en une phrase.
 *
 * @param etape - L'étape.
 * @param noms - Noms des rôles et des personnes qu'elle cite.
 * @param documents - Documents que le module peut exiger. Un document retiré depuis garde au moins
 * son nom dans le code.
 * @returns « Comptabilité : Comptable (même équipe) ou Mariam. Document exigé : Devis. Sa propre
 * saisie : jamais ».
 */
export function raconterLEtape(
  etape: Etape,
  noms: readonly Decideur[],
  documents: CircuitDuModule["documents"] = [],
): string {
  const nommer = (id: string) => noms.find((connu) => connu.id === id)?.nom ?? "(inconnu)";
  const qui = [
    ...etape.roles.map((role) => nommer(role) + (etape.meme_equipe ? " (même équipe)" : "")),
    ...etape.comptes.map(nommer),
  ];
  const regle =
    etape.sa_saisie === "plafond"
      ? `jusqu'à ${montrerArgent(etape.plafond ?? "0")}`
      : SA_SAISIE[etape.sa_saisie].toLowerCase();
  const exige = documents.find(({ valeur }) => valeur === etape.document)?.nom ?? etape.document;
  return [
    `${etape.nom} : ${enumerer(qui, qui.length)}`,
    exige && `${CHAMPS_D_UNE_ETAPE.document} : ${exige}`,
    `Sa propre saisie : ${regle}`,
  ]
    .filter(Boolean)
    .join(". ");
}

/**
 * Dit pourquoi des demandes resteraient bloquées à une étape.
 *
 * @param blocage - Le module, l'étape, et qui elle bloque.
 * @returns « Dépenses, étape « Direction » : personne ne peut valider. Mariam ne peut pas se
 * connecter. », ou « … : ce que saisit Awa resterait bloqué, faute d'une autre personne pour
 * valider. »
 */
export function raconterLeBlocage(blocage: EtapeBloquee): string {
  const { titre, etape, auteurs, nombre, partis } = blocage;
  const effet =
    nombre === 0
      ? "personne ne peut valider"
      : `ce que ${nombre > 1 ? "saisissent" : "saisit"} ${enumerer(auteurs, nombre).replace(" ou ", " et ")} resterait bloqué, faute d'une autre personne pour valider`;
  const absents = enumerer(partis, partis.length).replace(" ou ", " et ");
  return [
    `${titre}, étape « ${etape} » : ${effet}.`,
    partis.length > 0 &&
      `${absents} ne ${partis.length > 1 ? "peuvent" : "peut"} pas se connecter.`,
  ]
    .filter(Boolean)
    .join(" ");
}

/**
 * Dit pour qui l'on décide.
 *
 * @param nom - Nom de la personne absente.
 * @returns « à la place de Mariam », ou « à la place d'Awa ».
 */
export function aLaPlaceDe(nom: string): string {
  // Sans les accents : « É » est une voyelle aussi.
  return /^[aeiou]/i.test(nom.normalize("NFD")) ? `à la place d'${nom}` : `à la place de ${nom}`;
}

/**
 * Dit quels jours dure un remplacement.
 *
 * @param remplacement - Ses deux moments, tels que l'API les donne.
 * @param remplacement.du - Le premier.
 * @param remplacement.jusqu_a - Celui où il s'arrête, exclu.
 * @returns « du 03/01/2026 au 10/01/2026 », ou « le 03/01/2026 » s'il ne dure qu'un jour. Avec
 * l'heure si l'un des deux n'est pas à minuit ici : il a été choisi dans un autre pays, et le jour
 * seul serait faux.
 */
export function raconterLesJours({ du, jusqu_a }: { du: string; jusqu_a: string }): string {
  const bornes = [new Date(du), new Date(jusqu_a)] as const;
  if (bornes.some((moment) => moment.getHours() + moment.getMinutes() > 0)) {
    const enHeures = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });
    return `du ${enHeures.format(bornes[0])} au ${enHeures.format(bornes[1])}`;
  }
  const enJours = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short" });
  const premier = enJours.format(bornes[0]);
  // Il s'arrête à minuit : le dernier jour est celui d'avant.
  const dernier = enJours.format(new Date(bornes[1].getTime() - 1));
  return premier === dernier ? `le ${premier}` : `du ${premier} au ${dernier}`;
}

/**
 * Donne la place d'une étape dans la saisie. Ses champs portent ce nom, et l'API y place ses refus.
 *
 * @param tranche - Rang de la partie du circuit.
 * @param etape - Rang de l'étape.
 * @returns « tranches.0.etapes.1 ».
 */
export function placeDe(tranche: number, etape: number): string {
  return `tranches.${String(tranche)}.etapes.${String(etape)}`;
}

/**
 * Donne le titre d'une partie du circuit, dans la fenêtre de réglage.
 *
 * @param montant - Vrai si le circuit suit un montant.
 * @param rang - Place de la partie.
 * @param nombre - Combien il y en a.
 * @returns « Limite 1 », « Au-delà », « Dans tous les cas » ou « Cas 1 ».
 */
export function titrerLaPartie(montant: boolean, rang: number, nombre: number): string {
  if (!montant) return `Cas ${String(rang + 1)}`;
  if (nombre === 1) return "Dans tous les cas";
  return rang === nombre - 1 ? "Au-delà" : `Limite ${String(rang + 1)}`;
}

/**
 * Dit en toutes lettres où est ce qu'un refus reproche au réglage.
 *
 * L'essai a son propre formulaire : ce que l'API reproche au réglage n'y a pas de champ où se
 * montrer.
 *
 * @param refus - Ce que l'essai a levé.
 * @param circuit - Le circuit.
 * @param nombre - Combien de parties le réglage montre.
 * @returns Un refus qui nomme chaque endroit, ou le même s'il ne parle pas du réglage.
 * @example
 * ```ts
 * // « Corrigez d'abord le réglage. Limite 1, étape 2, « Nom de l'étape » : Ce champ est obligatoire. »
 * throw situerLeRefus(refus, circuit, 3);
 * ```
 */
export function situerLeRefus(
  refus: unknown,
  { champ, choix }: Pick<CircuitDuModule, "champ" | "choix">,
  nombre: number,
): unknown {
  if (!(refus instanceof ErreurApi)) return refus;
  const noms: Partial<Record<string, string>> = {
    ...CHAMPS_D_UNE_ETAPE,
    jusqu_a: `${champ} jusqu'à`,
    valeur: champ,
  };
  const phrases = (refus.probleme?.erreurs ?? []).flatMap(({ champ: place, message }) => {
    const trouve = /^(?:body\.)?tranches(?:\.(\d+))?(?:\.etapes\.(\d+))?(?:\.(\w+))?/.exec(place);
    if (!trouve) return [];
    const [, partie, etape, nom = ""] = trouve;
    const ou = [
      partie && titrerLaPartie(choix === null, Number(partie), nombre),
      etape && `étape ${String(Number(etape) + 1)}`,
      noms[nom] && `« ${noms[nom]} »`,
    ].filter(Boolean);
    return [ou.length > 0 ? `${ou.join(", ")} : ${message}` : message];
  });
  if (phrases.length === 0) return refus;
  return new ErreurApi(["Corrigez d'abord le réglage.", ...phrases].join(" "));
}

/**
 * Lit le circuit saisi dans la fenêtre de réglage.
 *
 * @param donnees - Ce que contient le formulaire. Chaque champ y porte sa place : {@link placeDe}.
 * @param montant - Vrai si le circuit suit un montant.
 * @returns Le circuit, dans la forme du contrat.
 * @throws ErreurApi si un champ ne convient pas. Elle les nomme tous, comme l'API le ferait.
 */
export function lireLesTranches(donnees: FormData, montant: boolean): Tranche[] {
  // Le champ d'ajout d'une personne porte le même nom que celles déjà choisies : il peut être vide.
  const tous = (nom: string) => [...new Set(donnees.getAll(nom) as string[])].filter(Boolean);
  const etapesDe = (tranche: number) => {
    const places: string[] = [];
    while (donnees.has(`${placeDe(tranche, places.length)}.nom`)) {
      places.push(placeDe(tranche, places.length));
    }
    return places;
  };
  const etapes: string[][] = [];
  for (let suivantes = etapesDe(0); suivantes.length > 0; suivantes = etapesDe(etapes.length)) {
    etapes.push(suivantes);
  }
  const plafonnee = (place: string) => donnees.get(`${place}.sa_saisie`) === "plafond";
  // La dernière partie d'un montant n'a pas de limite : elle vaut pour tout ce qui dépasse.
  const limites = etapes.map((_, rang) => ({
    jusqu_a: montant && rang < etapes.length - 1 ? `tranches.${String(rang)}.jusqu_a` : undefined,
    valeur: montant ? undefined : `tranches.${String(rang)}.valeur`,
  }));
  const forme: Record<string, "texte" | "argent" | "lien?"> = {};
  for (const { jusqu_a, valeur } of limites) {
    if (jusqu_a) forme[jusqu_a] = "argent";
    if (valeur) forme[valeur] = "texte";
  }
  for (const place of etapes.flat()) {
    forme[`${place}.nom`] = "texte";
    forme[`${place}.comptes`] = "lien?";
    if (plafonnee(place)) forme[`${place}.plafond`] = "argent";
  }
  const valeurs = Object.fromEntries([...donnees].map(([nom, valeur]) => [nom, valeur as string]));
  for (const place of etapes.flat()) {
    // Le premier est le champ d'ajout. Des lettres sans choix : la personne la croirait ajoutée.
    valeurs[`${place}.comptes`] = donnees.get(`${place}.comptes`) as string;
    valeurs[nomDuLien(`${place}.comptes`)] ??= "";
  }
  const lues: Partial<Record<string, string | null>> = lireSaisie(valeurs, forme);
  const lue = (champ: string | undefined) => (champ && lues[champ]) ?? null;
  return etapes.map((places, rang) => ({
    jusqu_a: lue(limites[rang]?.jusqu_a),
    valeur: lue(limites[rang]?.valeur),
    etapes: places.map((place) => ({
      nom: lue(`${place}.nom`) ?? "",
      roles: tous(`${place}.roles`),
      comptes: tous(`${place}.comptes`),
      meme_equipe: donnees.has(`${place}.meme_equipe`),
      sa_saisie: donnees.get(`${place}.sa_saisie`) as Etape["sa_saisie"],
      plafond: lue(`${place}.plafond`),
      // Le champ n'est là que si le module reçoit des fichiers.
      document: (donnees.get(`${place}.document`) as string | null) || null,
    })),
  }));
}
