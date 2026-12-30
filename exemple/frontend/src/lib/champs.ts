/**
 * Passage des champs d'un formulaire à la forme du contrat, et retour.
 *
 * Une somme d'argent reste un texte de bout en bout : un nombre de JavaScript
 * l'arrondirait.
 */
import type { ErreurDeChamp, Suivi } from "@/contrats/commun";
import { ErreurApi } from "@/lib/api";
import { nomDeLaCase } from "@/lib/cases";
import {
  type CodePays,
  direLeTelephone,
  estEfface,
  estInvisible,
  estTropLong,
  lireEmail,
  lireTelephone,
  lireWeb,
  LONGUEURS,
} from "@/lib/contacts";
import { lireFichiers, nomDeLEnvoi, PAS_PARTI } from "@/lib/fichiers";
import { direLaForme, lireUneForme } from "@/lib/formes";
import { nomDuLien, retenirNom } from "@/lib/liens";
import { lireLignes } from "@/lib/lignes";

/** Ce que devient chaque genre de champ. Avec « ? », il peut rester vide. */
interface Genres {
  texte: string;
  "texte?": string | null;
  entier: number;
  "entier?": number | null;
  nombre: string;
  "nombre?": string | null;
  argent: string;
  "argent?": string | null;
  date: string;
  "date?": string | null;
  heure: string;
  "heure?": string | null;
  "date-heure": string;
  "date-heure?": string | null;
  telephone: string;
  "telephone?": string | null;
  email: string;
  "email?": string | null;
  web: string;
  "web?": string | null;
  "oui-non": boolean;
  lien: string;
  "lien?": string | null;
  fichiers: string[];
}

/** Valeurs d'un choix, et leur nom à l'écran : `choix.ts` d'un module en contient. */
type Noms = Readonly<Record<string, string>>;

/** Les genres de champs qui sont des nombres. */
type Chiffres = Extract<keyof Genres, `${"entier" | "nombre" | "argent"}${"" | "?"}`>;

/** Le plus petit et le plus grand nombre admis, écrits comme l'API les donne : « 36.5 ». */
interface Limites {
  readonly min?: string;
  readonly max?: string;
}

/** Un nombre qui a un minimum ou un maximum. {@link borne} en fait. */
class Borne<Genre extends Chiffres> {
  readonly genre: Genre;
  readonly limites: Limites;

  /**
   * Garde ce que l'on attend du nombre.
   *
   * @param genre - Son genre.
   * @param limites - Le plus petit et le plus grand admis.
   */
  constructor(genre: Genre, limites: Limites) {
    this.genre = genre;
    this.limites = limites;
  }
}

/** Les genres de champs qui sont des téléphones. */
type Telephones = Extract<keyof Genres, `telephone${"" | "?"}`>;

/** Un téléphone qui a un pays. {@link duPays} en fait. */
class DuPays<Genre extends Telephones> {
  readonly genre: Genre;
  readonly pays: CodePays;

  /**
   * Garde ce que l'on attend du numéro.
   *
   * @param genre - Son genre.
   * @param pays - Son pays, comme « CI ».
   */
  constructor(genre: Genre, pays: CodePays) {
    this.genre = genre;
    this.pays = pays;
  }
}

/** Les genres de champs qui sont un texte d'une ligne. */
type Textes = Extract<keyof Genres, `texte${"" | "?"}`>;

/** Un texte qui suit une forme. {@link deLaForme} en fait. */
class DeLaForme<Genre extends Textes> {
  readonly genre: Genre;
  readonly modele: string;

  /**
   * Garde ce que l'on attend du texte.
   *
   * @param genre - Son genre.
   * @param modele - Sa forme, comme « AA-000-AA ».
   */
  constructor(genre: Genre, modele: string) {
    this.genre = genre;
    this.modele = modele;
  }
}

/** Les genres de champs qui sont une date, avec ou sans son heure. */
type Dates = Extract<keyof Genres, `date${"" | "-heure"}${"" | "?"}`>;

/** Une date qui vient après une autre. {@link apres} et {@link aPartirDe} en font. */
class Suite<Genre extends Dates> {
  readonly genre: Genre;
  readonly suivie: string;
  readonly libelle: string;
  readonly memeJour: boolean;

  /**
   * Garde ce que l'on attend de la date.
   *
   * @param genre - Son genre.
   * @param suivie - Le nom du champ qu'elle suit.
   * @param libelle - Le nom de celui-ci à l'écran.
   * @param memeJour - Vrai si les deux dates peuvent être égales.
   */
  constructor(genre: Genre, suivie: string, libelle: string, memeJour: boolean) {
    this.genre = genre;
    this.suivie = suivie;
    this.libelle = libelle;
    this.memeJour = memeJour;
  }
}

/** Des cases où cocher plusieurs choix. {@link plusieurs} en fait. */
class Plusieurs<Liste extends Noms, Vide extends boolean> {
  readonly liste: Liste;
  readonly vide: Vide;

  /**
   * Garde ce que l'on attend des cases.
   *
   * @param liste - Les choix, et leur nom à l'écran.
   * @param vide - Vrai si l'on peut ne rien cocher.
   */
  constructor(liste: Liste, vide: Vide) {
    this.liste = liste;
    this.vide = vide;
  }
}

/** Ce que l'on attend d'un champ simple : son genre, ou la liste où il se choisit. */
type Simple =
  | keyof Genres
  | Borne<Chiffres>
  | DuPays<Telephones>
  | DeLaForme<Textes>
  | Suite<Dates>
  | Plusieurs<Noms, boolean>
  | Noms
  | readonly [Noms, "?"];

/** Les champs de chaque ligne d'un `ChampLignes`. {@link lignes} en fait. */
class Lignes<Forme extends Record<string, Simple>> {
  readonly forme: Forme;

  /**
   * Garde ce que l'on attend de chaque ligne.
   *
   * @param forme - Le genre de chaque champ.
   */
  constructor(forme: Forme) {
    this.forme = forme;
  }
}

/** Ce que l'on attend d'un champ, simple ou fait de lignes. */
type Attendu = Simple | Lignes<Record<string, Simple>>;

/** Ce que rend la lecture d'un champ. */
type Lu<Champ extends Attendu> =
  Champ extends Lignes<infer Forme>
    ? ({ id: string | null } & { -readonly [Nom in keyof Forme]: Lu<Forme[Nom]> })[]
    : // Une branche par classe : « Borne<infer Genre> | DuPays<infer Genre> » ne reconnaît ni l'une ni l'autre.
      Champ extends Borne<infer Genre>
      ? Genres[Genre]
      : Champ extends DuPays<infer Genre>
        ? Genres[Genre]
        : Champ extends DeLaForme<infer Genre>
          ? Genres[Genre]
          : Champ extends Suite<infer Genre>
            ? Genres[Genre]
            : Champ extends Plusieurs<infer Liste, infer Vide>
              ? (keyof Liste)[] | (Vide extends true ? null : never)
              : Champ extends keyof Genres
                ? Genres[Champ]
                : Champ extends readonly [infer Liste, "?"]
                  ? keyof Liste | null
                  : keyof Champ;

/** Une valeur lue, ou la raison de la refuser. */
type Lecture = { valeur: string | number | boolean | string[] | null } | { raison: string };

/**
 * Dit à {@link lireSaisie} qu'un champ est fait de lignes. `ChampLignes` le montre.
 *
 * @typeParam Forme - Les champs de chaque ligne.
 * @param forme - Le genre de chaque champ, comme pour {@link lireSaisie}.
 * @returns Le genre du champ. Chaque ligne lue a en plus son `id`, `null` si elle est neuve.
 * @example
 * ```ts
 * lireSaisie(valeurs, { client: "texte", billets: lignes({ place: "texte", prix: "argent" }) });
 * ```
 */
export function lignes<const Forme extends Record<string, Simple>>(forme: Forme): Lignes<Forme> {
  return new Lignes(forme);
}

/**
 * Donne un minimum et un maximum à un nombre que lit {@link lireSaisie}.
 *
 * L'API les contrôle aussi, avec la même phrase : ici, la personne l'apprend avant d'envoyer.
 *
 * @typeParam Genre - Le genre du nombre.
 * @param genre - « entier », « nombre » ou « argent », avec « ? » s'il peut rester vide.
 * @param limites - Le plus petit et le plus grand admis, en texte : un nombre de JavaScript
 * arrondirait. L'un des deux peut manquer.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { remise: borne("entier", { min: "0", max: "50" }) });
 * ```
 */
export function borne<const Genre extends Chiffres>(genre: Genre, limites: Limites): Borne<Genre> {
  return new Borne(genre, limites);
}

/**
 * Donne un pays à un téléphone que lit {@link lireSaisie}.
 *
 * Le nombre de chiffres est alors contrôlé, et le numéro n'a qu'une écriture, avec son indicatif.
 * L'API fait la même chose : ici, la personne l'apprend avant d'envoyer.
 *
 * @typeParam Genre - Le genre du champ.
 * @param genre - « telephone », avec « ? » s'il peut rester vide.
 * @param pays - Le pays, en deux lettres. `PAYS`, dans `lib/contacts`, a ceux que Kora connaît.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { mobile: duPays("telephone", "CI") });
 * ```
 */
export function duPays<const Genre extends Telephones>(
  genre: Genre,
  pays: CodePays,
): DuPays<Genre> {
  return new DuPays(genre, pays);
}

/**
 * Donne une forme à un texte que lit {@link lireSaisie}, comme une plaque.
 *
 * La personne tape « ab123cd » ou « AB 123 CD » : le champ vaut « AB-123-CD ». L'API fait la même
 * chose : ici, la personne l'apprend avant d'envoyer.
 *
 * @typeParam Genre - Le genre du champ.
 * @param genre - « texte », avec « ? » s'il peut rester vide.
 * @param modele - La forme : « A » est une lettre, « 0 » un chiffre, le reste s'écrit tel quel.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { plaque: deLaForme("texte", "AA-000-AA") });
 * ```
 */
export function deLaForme<const Genre extends Textes>(
  genre: Genre,
  modele: string,
): DeLaForme<Genre> {
  return new DeLaForme(genre, modele);
}

/**
 * Dit à {@link lireSaisie} qu'une date vient plus tard qu'une autre du même formulaire, comme un
 * départ après l'arrivée. Si l'une des deux est vide, ou si la page ne montre pas l'autre, la règle
 * attend.
 *
 * L'API fait le même contrôle, avec la même phrase : ici, la personne l'apprend avant d'envoyer.
 *
 * @typeParam Genre - Le genre du champ.
 * @param genre - « date » ou « date-heure », avec « ? » s'il peut rester vide.
 * @param suivie - Le nom de l'autre champ. Les deux ont le même genre.
 * @param libelle - Son nom à l'écran.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { arrivee: "date", depart: apres("date", "arrivee", "Arrivée") });
 * ```
 */
export function apres<const Genre extends Dates>(
  genre: Genre,
  suivie: string,
  libelle: string,
): Suite<Genre> {
  return new Suite(genre, suivie, libelle, false);
}

/**
 * Fait comme {@link apres}, et admet aussi deux dates égales : un livre se rend parfois l'après-midi
 * même.
 *
 * @typeParam Genre - Le genre du champ.
 * @param genre - « date » ou « date-heure », avec « ? » s'il peut rester vide.
 * @param suivie - Le nom de l'autre champ. Les deux ont le même genre.
 * @param libelle - Son nom à l'écran.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { prete: "date", rendu: aPartirDe("date?", "prete", "Prêté le") });
 * ```
 */
export function aPartirDe<const Genre extends Dates>(
  genre: Genre,
  suivie: string,
  libelle: string,
): Suite<Genre> {
  return new Suite(genre, suivie, libelle, true);
}

/**
 * Dit à {@link lireSaisie} que plusieurs choix d'un champ peuvent être cochés. `PlusieursChoix` les
 * montre.
 *
 * @typeParam Liste - Les choix.
 * @typeParam Vide - « ? » si l'on peut ne rien cocher.
 * @param liste - Les choix, et leur nom à l'écran.
 * @param vide - « ? » si l'on peut ne rien cocher : le champ vaut alors null.
 * @returns Le genre du champ.
 * @example
 * ```ts
 * lireSaisie(valeurs, { allergies: plusieurs(ALLERGIES, "?"), jours: plusieurs(JOURS) });
 * ```
 */
export function plusieurs<const Liste extends Noms, Vide extends "?" | undefined = undefined>(
  liste: Liste,
  vide?: Vide,
): Plusieurs<Liste, Vide extends "?" ? true : false> {
  return new Plusieurs(liste, (vide === "?") as Vide extends "?" ? true : false);
}

/**
 * Lit les champs d'un formulaire, dans la forme que le contrat leur donne.
 *
 * À appeler dans « envoyer » d'un `Formulaire`, qui place chaque refus sous son champ.
 *
 * @typeParam Forme - Les champs attendus.
 * @param valeurs - Ce que la personne a rempli.
 * @param forme - Le genre de chaque champ. « argent? » : la somme peut rester vide, et
 * vaut alors null. Pour un choix, la liste de ses valeurs, ou `[LISTE, "?"]` s'il peut
 * rester vide.
 * @returns Les valeurs, prêtes à être envoyées à l'API.
 * @throws {@link ErreurApi} si des champs ne conviennent pas. Elle les nomme tous, comme
 * l'API le ferait.
 * @throws `Error` si le formulaire n'a pas de `ChampFichiers` pour un champ « fichiers », ou de
 * `ChampLignes` pour des lignes : une liste vide effacerait ceux de l'élément.
 * @example
 * ```ts
 * const saisie: FactureSaisie = lireSaisie(valeurs, { numero: "texte", montant: "argent" });
 * ```
 */
export function lireSaisie<const Forme extends Record<string, Attendu>>(
  valeurs: Record<string, string>,
  forme: Forme,
): { -readonly [Champ in keyof Forme]: Lu<Forme[Champ]> } {
  const erreurs: ErreurDeChamp[] = [];
  const lues = lireLaForme(valeurs, forme, "", erreurs);
  if (erreurs.length > 0) {
    const detail = "Un ou plusieurs champs ne conviennent pas.";
    throw new ErreurApi(detail, { type: "about:blank", title: "", status: 422, detail, erreurs });
  }
  return lues as { -readonly [Champ in keyof Forme]: Lu<Forme[Champ]> };
}

/**
 * Lit des champs, ceux du formulaire ou ceux d'une de ses lignes.
 *
 * @param valeurs - Ce que contient tout le formulaire.
 * @param forme - Le genre de chaque champ.
 * @param debut - Ce qui précède leur nom, comme « billets.0. ».
 * @param erreurs - Reçoit ce qui ne convient pas.
 * @returns Les valeurs, par nom.
 * @throws `Error` si le formulaire n'a pas l'un de ces champs, et que l'ignorer effacerait tout.
 */
function lireLaForme(
  valeurs: Record<string, string>,
  forme: Record<string, Attendu>,
  debut: string,
  erreurs: ErreurDeChamp[],
): Record<string, unknown> {
  const lues: Record<string, unknown> = {};
  for (const [nom, attendu] of Object.entries(forme)) {
    const champ = debut + nom;
    if (attendu instanceof Lignes) {
      const ids = valeurs[champ];
      if (ids === undefined) {
        throw new Error(`Ce formulaire n'a pas de <ChampLignes nom="${champ}">.`);
      }
      lues[nom] = lireLignes(ids).map((id, rang) => ({
        id: id || null,
        ...lireLaForme(valeurs, attendu.forme, `${champ}.${String(rang)}.`, erreurs),
      }));
      continue;
    }
    const texte = valeurs[champ] ?? "";
    const lecture =
      attendu instanceof Borne
        ? lireEntreBornes(texte, attendu)
        : attendu instanceof DuPays
          ? lireChamp(texte, attendu.genre, attendu.pays)
          : attendu instanceof DeLaForme
            ? lireSelonLaForme(texte, attendu)
            : attendu instanceof Suite
              ? lireChamp(texte, attendu.genre)
              : attendu instanceof Plusieurs
                ? lireLesCases(champ, valeurs, attendu)
                : typeof attendu !== "string"
                  ? lireChoix(texte, attendu)
                  : attendu === "lien" || attendu === "lien?"
                    ? lireLien(texte, valeurs[nomDuLien(champ)] ?? "", attendu)
                    : attendu === "fichiers"
                      ? lireLesFichiers(champ, valeurs)
                      : lireChamp(texte, attendu);
    if ("raison" in lecture) erreurs.push({ champ: `body.${champ}`, message: lecture.raison });
    else lues[nom] = lecture.valeur;
  }
  // En dernier : la date suivie peut être plus bas dans le formulaire.
  for (const [nom, attendu] of Object.entries(forme)) {
    if (!(attendu instanceof Suite)) continue;
    const raison = direLeRetard(lues[nom], lues[attendu.suivie], attendu);
    if (raison) erreurs.push({ champ: `body.${debut}${nom}`, message: raison });
  }
  return lues;
}

/**
 * Dit si une date vient trop tôt après celle qu'elle suit.
 *
 * @param date - La date, telle que l'API la reçoit, ou autre chose si elle est vide ou refusée.
 * @param suivie - L'autre, pareil.
 * @param attendu - Ce que la première attend de la seconde.
 * @returns La raison de la refuser, ou rien.
 */
function direLeRetard(
  date: unknown,
  suivie: unknown,
  { libelle, memeJour }: Suite<Dates>,
): string | undefined {
  if (typeof date !== "string" || typeof suivie !== "string") return undefined;
  // « 12027-03-13 », ou une date tapée dans un navigateur sans calendrier : l'API dira ce qui ne va
  // pas dans celle-là. La phrase d'ici accuserait l'autre.
  if (![date, suivie].every((lue) => /^\d{4}-\d{2}-\d{2}(T|$)/.test(lue))) return undefined;
  // L'année d'abord : deux dates écrites ainsi se comparent comme deux textes.
  if (date > suivie || (memeJour && date === suivie)) return undefined;
  const avecHeure = suivie.includes("T");
  const jour = avecHeure ? montrerDateHeure(suivie) : montrerDate(suivie);
  if (!memeJour) return `Donnez une date après « ${libelle} » (${jour}).`;
  const egales = avecHeure ? "au même moment" : "le même jour";
  return `Donnez une date à partir de « ${libelle} » (${jour}) : ${egales} ou plus tard.`;
}

/**
 * Lit un texte qui suit une forme.
 *
 * @param texte - Ce que la personne a rempli.
 * @param attendu - Le genre du champ et sa forme.
 * @returns La valeur, écrite comme la forme le demande, ou la raison de la refuser.
 */
function lireSelonLaForme(texte: string, { genre, modele }: DeLaForme<Textes>): Lecture {
  if (estInvisible(texte)) {
    return genre === "texte?" ? { valeur: null } : { raison: "Ce champ est obligatoire." };
  }
  if (estEfface(texte)) return { valeur: texte };
  return garde(lireUneForme(texte, modele)) ?? { raison: direLaForme(modele) };
}

/**
 * Lit un nombre, puis contrôle son minimum et son maximum.
 *
 * @param texte - Ce que la personne a rempli.
 * @param attendu - Le genre du nombre et ses bornes.
 * @returns La valeur, ou la raison de la refuser.
 */
function lireEntreBornes(texte: string, { genre, limites }: Borne<Chiffres>): Lecture {
  const lecture = lireChamp(texte, genre);
  if ("raison" in lecture || lecture.valeur === null) return lecture;
  const { min, max } = limites;
  const nombre = String(lecture.valeur);
  if (
    (min === undefined || comparer(nombre, min) >= 0) &&
    (max === undefined || comparer(nombre, max) <= 0)
  ) {
    return lecture;
  }
  if (min === undefined) return { raison: `${montrerBorne(max)} au plus.` };
  if (max === undefined) return { raison: `${montrerBorne(min)} au moins.` };
  return { raison: `Entre ${montrerBorne(min)} et ${montrerBorne(max)}.` };
}

/**
 * Compare deux nombres écrits en texte, sans les arrondir.
 *
 * @param premier - Un nombre, comme « -36.5 ».
 * @param second - Un autre.
 * @returns Un nombre négatif si le premier est le plus petit, zéro s'ils sont égaux.
 */
function comparer(premier: string, second: string): number {
  const places = Math.max(...[premier, second].map((n) => n.split(".")[1]?.length ?? 0));
  const [a, b] = [premier, second].map((n) => {
    const [entier = "", decimales = ""] = n.split(".");
    return BigInt(entier + decimales.padEnd(places, "0"));
  }) as [bigint, bigint];
  return a < b ? -1 : Number(a > b);
}

/**
 * Écrit une borne comme on la lit.
 *
 * @param nombre - La borne, comme « 1250.50 ».
 * @returns Par exemple « 1 250,50 ».
 */
function montrerBorne(nombre = ""): string {
  const [entier = "", decimales] = nombre.split(".");
  return grouper(entier) + (decimales === undefined ? "" : `,${decimales}`);
}

/**
 * Lit les cases cochées d'un champ, dans l'ordre de la liste.
 *
 * @param champ - Son nom.
 * @param valeurs - Ce que contient le formulaire. Une case qui n'est pas cochée n'y est pas.
 * @param attendu - Les choix.
 * @returns Les codes cochés, ou la raison de refuser.
 */
function lireLesCases(
  champ: string,
  valeurs: Record<string, string>,
  attendu: Plusieurs<Noms, boolean>,
): Lecture {
  const coches = Object.keys(attendu.liste).filter(
    (code) => valeurs[nomDeLaCase(champ, code)] !== undefined,
  );
  if (coches.length > 0) return { valeur: coches };
  return attendu.vide ? { valeur: null } : { raison: "Cochez au moins un choix." };
}

/**
 * Lit un champ qui se choisit dans une liste.
 *
 * @param texte - Ce que la personne a choisi. Vide : rien.
 * @param attendu - La liste, seule ou avec « ? ».
 * @returns La valeur, ou la raison de la refuser.
 */
function lireChoix(texte: string, attendu: Noms | readonly [Noms, "?"]): Lecture {
  const [noms, facultatif] = Array.isArray(attendu)
    ? [(attendu as readonly [Noms, "?"])[0], true]
    : [attendu as Noms, false];
  if (texte === "") {
    return facultatif ? { valeur: null } : { raison: "Ce champ est obligatoire." };
  }
  // Un brouillon peut garder une valeur retirée de la liste depuis.
  return Object.hasOwn(noms, texte) ? { valeur: texte } : { raison: "Choisissez dans la liste." };
}

/**
 * Lit un champ qui désigne un élément d'un autre module. `ChampLien` le montre.
 *
 * @param id - Identifiant de l'élément choisi. Vide : aucun.
 * @param nom - Ce qui est écrit dans le champ.
 * @param genre - Son genre.
 * @returns L'identifiant, ou la raison de le refuser.
 */
function lireLien(id: string, nom: string, genre: "lien" | "lien?"): Lecture {
  if (id !== "") {
    retenirNom(id, nom);
    return { valeur: id };
  }
  // Quelques lettres sans choix : les ignorer ferait croire que c'est enregistré.
  if (nom.trim() !== "") return { raison: "Choisissez dans la liste." };
  return genre === "lien?" ? { valeur: null } : { raison: "Ce champ est obligatoire." };
}

/**
 * Lit un champ qui reçoit des fichiers. `ChampFichiers` le montre.
 *
 * @param champ - Son nom.
 * @param valeurs - Ce que contient le formulaire.
 * @returns Leurs identifiants, dans l'ordre, ou la raison de refuser.
 * @throws `Error` si le formulaire n'a pas ce champ.
 */
function lireLesFichiers(champ: string, valeurs: Record<string, string>): Lecture {
  const texte = valeurs[champ];
  if (texte === undefined) {
    throw new Error(`Ce formulaire n'a pas de <ChampFichiers nom="${champ}">.`);
  }
  const empeche = valeurs[nomDeLEnvoi(champ)];
  if (empeche) return { raison: empeche };
  const fichiers = lireFichiers(texte);
  if (fichiers.some(({ id }) => id === "")) return { raison: PAS_PARTI };
  for (const { id, nom } of fichiers) retenirNom(id, nom);
  return { valeur: fichiers.map(({ id }) => id) };
}

/**
 * Range une valeur lue, s'il y en a une.
 *
 * @param valeur - Ce qu'une règle de `lib/contacts` ou de `lib/formes` a gardé, ou `null` si elle refuse.
 * @returns La lecture, ou `undefined` : il reste alors à dire pourquoi.
 */
function garde(valeur: string | null): Lecture | undefined {
  return valeur === null ? undefined : { valeur };
}

/** Genre d'un téléphone, d'une adresse e-mail ou d'un lien, obligatoire ou non. */
const CONTACT = /^(telephone|email|web)\??$/;

/**
 * Lit un champ.
 *
 * @param texte - Ce que la personne a rempli.
 * @param genre - Son genre.
 * @param pays - Pays d'un téléphone, s'il en a un.
 * @returns La valeur, ou la raison de la refuser.
 */
function lireChamp(
  texte: string,
  genre: Exclude<keyof Genres, "lien" | "lien?" | "fichiers">,
  pays?: CodePays,
): Lecture {
  // Le navigateur n'envoie rien d'une case vide.
  if (genre === "oui-non") return { valeur: texte !== "" };
  const contact = CONTACT.exec(genre)?.[1] as keyof typeof LONGUEURS | undefined;
  if (contact === undefined ? texte.trim() === "" : estInvisible(texte)) {
    return genre.endsWith("?") ? { valeur: null } : { raison: "Ce champ est obligatoire." };
  }
  if (contact !== undefined) {
    if (estEfface(texte)) return { valeur: texte };
    // Dit ici, et non coupé par la case : la fin d'un lien collé partirait sans que rien le montre.
    if (estTropLong(texte, contact)) {
      return { raison: `${String(LONGUEURS[contact])} caractères au plus.` };
    }
  }
  // « 1 250 » : les espaces séparent les milliers. Celui de montrerArgent en est un.
  const nombre = texte.replaceAll(/\s/g, "");
  switch (genre) {
    case "entier":
    case "entier?":
      if (!/^-?\d+$/.test(nombre)) return { raison: "Écrivez un nombre entier, comme 1250." };
      if (!Number.isSafeInteger(Number(nombre))) return { raison: "Ce nombre est trop grand." };
      return { valeur: Number(nombre) };
    case "argent":
    case "argent?":
      // Trois décimales sont refusées : « 1.250 » serait pris pour un et quart.
      if (!/^-?\d+(?:[.,]\d{1,2})?$/.test(nombre)) {
        return {
          raison: "Écrivez une somme comme 1250,50 : 2 chiffres au plus après la virgule.",
        };
      }
      return { valeur: nombre.replace(",", ".") };
    case "nombre":
    case "nombre?":
      // Combien de décimales le champ garde, l'API le sait : elle le dit sous le champ.
      if (/^-?[1-9]\d{0,2}\.\d{3}$/.test(nombre)) {
        return { raison: `« ${nombre} » se lit de deux façons. Écrivez 1250, ou 1,25.` };
      }
      if (!/^-?\d+(?:[.,]\d+)?$/.test(nombre)) return { raison: "Écrivez un nombre, comme 12,5." };
      return { valeur: nombre.replace(",", ".") };
    case "heure":
    case "heure?":
      if (!/^\d{2}:\d{2}(?::00)?$/.test(nombre)) {
        return { raison: "Écrivez une heure, comme 14:30." };
      }
      return { valeur: nombre.slice(0, 5) };
    case "date-heure":
    case "date-heure?":
      // Un navigateur sans calendrier montre un champ de texte.
      if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::00)?$/.test(nombre)) {
        return { raison: "Écrivez une date et son heure, comme 2026-12-31T20:30." };
      }
      return { valeur: nombre.slice(0, 16) };
    case "telephone":
    case "telephone?":
      return garde(lireTelephone(texte, pays)) ?? { raison: direLeTelephone(pays) };
    case "email":
    case "email?":
      return (
        garde(lireEmail(texte)) ?? { raison: "Écrivez une adresse e-mail, comme awa@exemple.ci." }
      );
    case "web":
    case "web?":
      return (
        garde(lireWeb(texte)) ?? {
          raison: "Écrivez l'adresse d'une page, comme https://exemple.ci.",
        }
      );
    default:
      return { valeur: texte };
  }
}

/**
 * Sépare les milliers d'un nombre par une espace qui ne passe pas à la ligne.
 *
 * @param chiffres - Le nombre, sans décimales.
 * @returns Le même, comme « 1 250 ».
 */
function grouper(chiffres: string): string {
  return chiffres.replaceAll(/\B(?=(?:\d{3})+$)/g, "\u202f");
}

/**
 * Écrit une somme d'argent comme on la lit.
 *
 * @param somme - La somme rendue par l'API, comme « 1250.50 ».
 * @returns « 1 250,50 », ou « 1 250 » sans décimales. {@link lireSaisie} sait la relire.
 */
export function montrerArgent(somme: string): string {
  const [entier = "", decimales = ""] = somme.split(".");
  return grouper(entier) + (/[1-9]/.test(decimales) ? `,${decimales.padEnd(2, "0")}` : "");
}

/**
 * Écrit un nombre entier comme on le lit.
 *
 * @param nombre - Le nombre.
 * @param unite - Ce qui se lit à côté, comme « min ». Vide : rien.
 * @returns Le nombre, comme « 1 250 » ou « 30 min ».
 */
export function montrerEntier(nombre: number, unite = ""): string {
  return grouper(String(nombre)) + suivre(unite);
}

/**
 * Écrit un nombre à virgule comme on le lit.
 *
 * @param nombre - Le nombre rendu par l'API, comme « 12.500 ». Un nombre de JavaScript l'arrondirait.
 * @param unite - Ce qui se lit à côté, comme « kg ». Vide : rien.
 * @returns Le nombre sans zéro inutile, comme « 12,5 » ou « 12,5 kg ». Sans unité,
 * {@link lireSaisie} sait le relire.
 */
export function montrerNombre(nombre: string, unite = ""): string {
  const [entier = "", decimales = ""] = nombre.split(".");
  const utiles = decimales.replace(/0+$/, "");
  return grouper(entier) + (utiles && `,${utiles}`) + suivre(unite);
}

/**
 * Écrit une unité après un nombre, sans que la ligne se coupe entre les deux.
 *
 * @param unite - L'unité, ou un texte vide.
 * @returns Par exemple « kg » précédé d'une espace insécable, ou rien.
 */
export function suivre(unite: string): string {
  return unite && `\u00a0${unite.replaceAll(" ", "\u00a0")}`;
}

/**
 * Écrit plusieurs choix cochés comme on les lit.
 *
 * @typeParam Code - Les codes du contrat.
 * @param valeurs - Les choix, tels que l'API les donne.
 * @param noms - Leur nom à l'écran : `choix.ts` d'un module les donne.
 * @returns Par exemple « Lait, Arachide ».
 */
export function montrerPlusieurs<Code extends string>(
  valeurs: readonly Code[],
  noms: Readonly<Record<Code, string>>,
): string {
  return valeurs.map((code) => noms[code]).join(", ");
}

/**
 * Écrit une date comme on la lit.
 *
 * @param date - La date rendue par l'API, comme « 2026-01-31 ». Un objet `Date` la
 * décalerait d'un jour selon le fuseau.
 * @returns La date, comme « 31/01/2026 ».
 */
export function montrerDate(date: string): string {
  return date.split("-").reverse().join("/");
}

/**
 * Écrit une heure comme on la lit.
 *
 * @param heure - L'heure rendue par l'API, comme « 14:30 ». C'est celle du lieu : le fuseau de ce
 * poste n'y change rien.
 * @returns L'heure, comme « 14 h 30 ». Ses espaces sont insécables : elle ne se coupe pas en fin de
 * ligne.
 */
export function montrerHeure(heure: string): string {
  const [heures = "", minutes = ""] = heure.split(":");
  return `${String(Number(heures))}\u00a0h\u00a0${minutes}`;
}

/**
 * Écrit une date avec son heure comme on la lit.
 *
 * @param moment - Ce que rend l'API, comme « 2026-03-12T20:30 ». Pour un moment avec un fuseau,
 * prenez {@link montrerMoment}.
 * @returns La date et l'heure, comme « 12/03/2026 à 20 h 30 ».
 */
export function montrerDateHeure(moment: string): string {
  return `${montrerDate(moment.slice(0, 10))} à ${montrerHeure(moment.slice(11))}`;
}

/**
 * Donne le début d'un jour, à l'heure de ce poste.
 *
 * @param jour - Le jour, comme « 2026-12-25 ».
 * @param plus - Nombre de jours à ajouter.
 * @returns Le moment, tel que l'API l'attend.
 */
export function debutDuJour(jour: string, plus = 0): string {
  const [annee = 0, mois = 1, date = 1] = jour.split("-").map(Number);
  const moment = new Date(annee, mois - 1, date + plus);
  // « new Date(99, …) » serait en 1999.
  moment.setFullYear(annee, mois - 1, date + plus);
  return moment.toISOString();
}

/**
 * Écrit l'heure d'un moment, celle de ce poste.
 *
 * @param date - Le moment.
 * @returns Par exemple « 9 h 10 ».
 */
function heureDuPoste(date: Date): string {
  return montrerHeure(`${String(date.getHours())}:${String(date.getMinutes()).padStart(2, "0")}`);
}

const enMois = new Intl.DateTimeFormat("fr-FR", { month: "long" });

/**
 * Écrit un moment comme on le dit, à l'heure de ce poste.
 *
 * @param moment - Le moment rendu par l'API, comme « 2026-01-03T14:32:00Z ».
 * @param maintenant - L'heure qu'il est. À ne donner que dans un test.
 * @returns Par exemple « hier à 9 h 10 », « le 3 janvier à 14 h 32 », ou « le 3 janvier 2025 à
 * 14 h 32 » pour une autre année.
 */
export function montrerMoment(moment: string, maintenant = new Date()): string {
  const date = new Date(moment);
  const veille = new Date(maintenant);
  veille.setDate(veille.getDate() - 1);
  const heure = heureDuPoste(date);
  if (date.toDateString() === maintenant.toDateString()) return `aujourd'hui à ${heure}`;
  if (date.toDateString() === veille.toDateString()) return `hier à ${heure}`;
  const jour = date.getDate() === 1 ? "1er" : String(date.getDate());
  const annee =
    date.getFullYear() === maintenant.getFullYear() ? "" : ` ${String(date.getFullYear())}`;
  return `le ${jour} ${enMois.format(date)}${annee} à ${heure}`;
}

/**
 * Dit dans combien de temps un moment arrive, en jours du calendrier.
 *
 * @param moment - Le moment rendu par l'API.
 * @param maintenant - L'heure qu'il est.
 * @returns Par exemple « dans 29 jours », « demain à 9 h 10 », ou « aujourd'hui à 9 h 10 ».
 */
function montrerEcheance(moment: string, maintenant: Date): string {
  const date = new Date(moment);
  // À midi : le passage à l'heure d'été ne change pas le compte.
  const midi = (jour: Date) => new Date(jour).setHours(12, 0, 0, 0);
  const jours = Math.round((midi(date) - midi(maintenant)) / 86_400_000);
  if (jours > 1) return `dans ${String(jours)} jours`;
  if (jours < 1) return montrerMoment(moment, maintenant);
  return `demain à ${heureDuPoste(date)}`;
}

/**
 * Raconte qui a ajouté un élément et qui l'a changé en dernier. Pour un élément de la
 * corbeille, dit seulement qui l'a supprimé et quand il s'effacera.
 *
 * @param suivi - Ce que la base a noté.
 * @param feminin - Vrai pour « une facture » : « Ajoutée ».
 * @param maintenant - L'heure qu'il est. À ne donner que dans un test.
 * @returns Une ou deux phrases, ou un texte vide si rien n'a été noté.
 */
export function montrerSuivi(suivi: Suivi, feminin = false, maintenant = new Date()): string {
  const accord = feminin ? "e" : "";
  const raconter = (geste: string, moment: string | null, nom: string | null) =>
    moment === null
      ? []
      : [`${geste}${accord} par ${nom ?? "l'application"} ${montrerMoment(moment, maintenant)}.`];
  const phrases =
    suivi.efface_le === null
      ? [
          ...raconter("Ajouté", suivi.ajoute_le, suivi.ajoute_par),
          ...raconter("Modifié", suivi.modifie_le, suivi.modifie_par),
        ]
      : [
          ...raconter("Supprimé", suivi.supprime_le, suivi.supprime_par),
          `Effacé${accord} pour de bon ${montrerEcheance(suivi.efface_le, maintenant)}.`,
        ];
  return phrases.join(" ");
}
