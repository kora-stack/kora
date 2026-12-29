/**
 * Mots de la page « Journal ».
 *
 * La base garde des colonnes et des codes : « montant », « envoyee ». Une personne lit « Montant »
 * et « Envoyée ». Chaque module donne ces mots dans son fichier journal.ts.
 */
import {
  montrerArgent,
  montrerDate,
  montrerDateHeure,
  montrerEntier,
  montrerHeure,
  montrerMoment,
  montrerNombre,
  suivre,
} from "@/lib/champs";
import type { LigneDuJournal } from "@/contrats/journal";

/** Comment une valeur se montre : son genre, ou le nom de chaque valeur d'une liste. */
export type Montre =
  | "texte"
  | "entier"
  | "nombre"
  | "argent"
  | "argent-ou-texte"
  | "date"
  | "heure"
  | "date-heure"
  | "moment"
  | "oui-non"
  | "lien"
  | Readonly<Record<string, string>>;

/** Un champ dans le journal : son libellé, puis comment sa valeur se montre. */
export type ChampDuJournal = readonly [libelle: string, montre: Montre];

/**
 * Ce que le journal dit d'une table.
 *
 * @example
 * ```ts
 * export const JOURNAL: TableDuJournal[] = [
 *   { table: "factures", titre: "Factures", champs: { montant: ["Montant", "argent"] } },
 * ];
 * ```
 */
export interface TableDuJournal {
  /** Nom de la table dans la base. */
  table: string;
  /** Nom du module. Deux tables du même nom ne font qu'un choix dans le filtre. */
  titre: string;
  /**
   * Colonne qui nomme un élément, si elle n'est pas un texte : la même que « nom » de
   * « tenir_le_journal ». Sans elle, « 31/01/2026 » se lirait « 2026-01-31 ».
   */
  nom?: string;
  /** Unité de cette colonne, comme « kg » : le nom d'une pesée se lit « 12,5 kg », comme dans la liste. */
  uniteDuNom?: string;
  /**
   * Phrase d'un geste, pour une table de détail dont « a ajouté … dans … » se lit mal. {nom} et
   * {fiche} y sont remplacés : « a donné le rôle {nom} à {fiche} ». Une phrase qui cite {fiche} ne
   * sert que pour une ligne qui en a une.
   */
  phrases?: Partial<Record<keyof typeof VERBES, string>>;
  /** Qui agit quand la ligne ne nomme personne, à la place de « L'application ». Le reste de la phrase suffit alors. */
  auteur?: string;
  /** Ses colonnes. « null » en cache une, si une personne n'a rien à y lire. */
  champs: Readonly<Record<string, ChampDuJournal | null>>;
}

/** Un champ d'une ligne du journal, prêt à lire. */
export type Detail = readonly [libelle: string, valeur: string, taille?: "long"];

/** Ce que l'on écrit à la place d'une valeur qui n'y est pas. */
const VIDE = "(vide)";

/** Ce à quoi ressemble l'identifiant d'un élément. */
const IDENTIFIANT = /^[\da-f]{8}(-[\da-f]{4}){3}-[\da-f]{12}$/;

/** Une somme telle que la base l'écrit, toujours avec ses deux décimales. */
const SOMME = /^-?\d+\.\d\d$/;

/** Au-delà, les deux valeurs d'un texte se lisent mieux l'une sous l'autre. */
const COURT = 60;

/**
 * Écrit une valeur du journal comme on la lit.
 *
 * @param valeur - La valeur, telle que l'API la donne. Absente : le champ était vide.
 * @param montre - Comment la montrer.
 * @param noms - Nom de chaque élément désigné, par identifiant.
 * @returns Le texte.
 */
function montrer(
  valeur: string | undefined,
  montre: Montre,
  noms: Readonly<Record<string, string>>,
): string {
  if (valeur === undefined || valeur === "") return VIDE;
  if (typeof montre === "object") return montrerLesChoix(valeur, montre);
  switch (montre) {
    case "argent":
      return montrerArgent(valeur);
    case "argent-ou-texte":
      return SOMME.test(valeur) ? montrerArgent(valeur) : valeur;
    case "entier":
      return montrerEntier(Number(valeur));
    case "nombre":
      return montrerNombre(valeur);
    case "date":
      return montrerDate(valeur);
    case "heure":
      return montrerHeure(valeur);
    case "date-heure":
      return montrerDateHeure(valeur);
    case "moment":
      return montrerMoment(valeur);
    case "oui-non":
      return valeur === "true" ? "oui" : "non";
    case "lien":
      // Un champ de texte devenu un lien garde ici ses anciens textes.
      return noms[valeur] ?? (IDENTIFIANT.test(valeur) ? "(inconnu)" : valeur);
    default:
      return valeur;
  }
}

/**
 * Écrit un choix, ou plusieurs cochés, comme on les lit.
 *
 * @param valeur - Le code, comme « envoyee », ou plusieurs : « ["lait", "arachide"] ».
 * @param noms - Le nom de chaque code.
 * @returns Les noms. Un code retiré de la liste depuis se lit tel quel.
 */
function montrerLesChoix(valeur: string, noms: Readonly<Record<string, string>>): string {
  if (!valeur.startsWith("[")) return noms[valeur] ?? valeur;
  return (JSON.parse(valeur) as string[]).map((code) => noms[code] ?? code).join(", ");
}

/**
 * Donne ce qu'une ligne du journal a changé, champ par champ, prêt à lire.
 *
 * Deux colonnes du même libellé ne font qu'un champ : un rôle donné est dans l'une ou dans
 * l'autre. Une colonne que le module ne connaît plus garde son nom de colonne.
 *
 * @param ligne - La ligne, telle que l'API la donne.
 * @param table - Ce que le module dit de sa table. Absent : rien n'est traduit.
 * @returns Les champs, dans l'ordre du module.
 */
export function detailler(
  ligne: Pick<LigneDuJournal, "geste" | "avant" | "apres" | "caches" | "noms">,
  table: TableDuJournal | undefined,
): Detail[] {
  const { geste, avant, apres, caches, noms } = ligne;
  const colonnes = [
    ...new Set([
      ...Object.keys(table?.champs ?? {}),
      ...Object.keys(avant),
      ...Object.keys(apres),
      ...caches,
    ]),
  ].filter((colonne) => colonne in avant || colonne in apres || caches.includes(colonne));
  const lus = new Map<string, { avant: string; apres: string; cache: boolean }>();
  for (const colonne of colonnes) {
    const champ = table?.champs[colonne];
    if (champ === null) continue;
    const [libelle, montre] = champ ?? [colonne, "texte"];
    const autre = lus.get(libelle);
    const lu = {
      avant: montrer(avant[colonne], montre, noms),
      apres: montrer(apres[colonne], montre, noms),
      cache: caches.includes(colonne),
    };
    if (autre) {
      if (lu.avant === VIDE) lu.avant = autre.avant;
      if (lu.apres === VIDE) lu.apres = autre.apres;
    }
    lus.set(libelle, lu);
  }
  return [...lus].map(([libelle, lu]): Detail => {
    if (lu.cache)
      return [libelle, geste === "ajoute" ? "rempli, non montré" : "changé, non montré"];
    const long = [lu.avant, lu.apres].some((texte) => texte.length > COURT || texte.includes("\n"));
    if (geste === "ajoute") return long ? [libelle, lu.apres, "long"] : [libelle, lu.apres];
    return long
      ? [libelle, `${lu.avant}\n\npuis :\n\n${lu.apres}`, "long"]
      : [libelle, `${lu.avant}, puis ${lu.apres}`];
  });
}

/**
 * Écrit le nom d'un élément comme les pages de son module.
 *
 * @param nom - Le nom gardé par le journal.
 * @param table - Ce que le module dit de sa table.
 * @returns Le nom. « 31/01/2026 » pour un relevé que sa date nomme, « 12,5 kg » pour une pesée.
 */
export function nommer(nom: string, table: TableDuJournal | undefined): string {
  const champ = table?.nom === undefined ? undefined : table.champs[table.nom];
  return champ ? montrer(nom, champ[1], {}) + suivre(table?.uniteDuNom ?? "") : nom;
}

/** Ce que dit chaque geste, après le nom de la personne. */
const VERBES = {
  ajoute: "a ajouté",
  modifie: "a modifié",
  supprime: "a supprimé",
  remis: "a remis",
  efface: "a effacé pour de bon",
} as const;

/**
 * Raconte une ligne du journal en une phrase.
 *
 * @param ligne - La ligne, telle que l'API la donne.
 * @param table - Ce que le module dit de sa table. Absent : le nom se lit tel quel.
 * @param tableDeLaFiche - La même chose pour l'élément dont la ligne fait partie.
 * @returns Par exemple « Awa a modifié « F-102 » », ou « Awa, « F-102 » : envoyée par courriel ».
 */
export function raconter(
  ligne: Pick<LigneDuJournal, "auteur" | "soi" | "geste" | "fait" | "nom" | "fiche">,
  table?: TableDuJournal,
  tableDeLaFiche?: TableDuJournal,
): string {
  const { geste, fait, fiche, soi } = ligne;
  const nom = ligne.nom && nommer(ligne.nom, table);
  const qui = ligne.auteur ?? table?.auteur ?? "L'application";
  const quoi = nom ? `« ${nom} »` : "un élément sans nom";
  const deQui = fiche === null ? "" : `« ${nommer(fiche, tableDeLaFiche)} »`;
  const ou = deQui && ` dans ${deQui}`;
  const seul = soi || (table?.auteur !== undefined && ligne.nom === null);
  if (geste === "fait") return `${qui}${seul ? "" : `, ${quoi}${ou}`} : ${fait ?? ""}`;
  const phrase = table?.phrases?.[geste];
  if (phrase && (deQui || !phrase.includes("{fiche}"))) {
    // En une fois, et par une fonction : un nom peut contenir « {fiche} » ou « $& ».
    return `${qui} ${phrase.replace(/\{(nom|fiche)\}/g, (_, mot) => (mot === "nom" ? quoi : deQui))}`;
  }
  return `${qui} ${VERBES[geste]} ${soi ? "son propre compte" : `${quoi}${ou}`}`;
}
