/**
 * Passage des champs d'un formulaire à la forme du contrat, et retour.
 *
 * Une somme d'argent reste un texte de bout en bout : un nombre de JavaScript
 * l'arrondirait.
 */
import type { ErreurDeChamp, Suivi } from "@/contrats/commun";
import { ErreurApi } from "@/lib/api";
import { lireFichiers, nomDeLEnvoi, PAS_PARTI } from "@/lib/fichiers";
import { nomDuLien, retenirNom } from "@/lib/liens";

/** Ce que devient chaque genre de champ. Avec « ? », il peut rester vide. */
interface Genres {
  texte: string;
  "texte?": string | null;
  entier: number;
  "entier?": number | null;
  argent: string;
  "argent?": string | null;
  date: string;
  "date?": string | null;
  "oui-non": boolean;
  lien: string;
  "lien?": string | null;
  fichiers: string[];
}

/** Valeurs d'un choix, et leur nom à l'écran : `choix.ts` d'un module en contient. */
type Noms = Readonly<Record<string, string>>;

/** Ce que l'on attend d'un champ : son genre, ou la liste où il se choisit. */
type Attendu = keyof Genres | Noms | readonly [Noms, "?"];

/** Ce que rend la lecture d'un champ. */
type Lu<Champ extends Attendu> = Champ extends keyof Genres
  ? Genres[Champ]
  : Champ extends readonly [infer Liste, "?"]
    ? keyof Liste | null
    : keyof Champ;

/** Une valeur lue, ou la raison de la refuser. */
type Lecture = { valeur: string | number | boolean | string[] | null } | { raison: string };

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
 * @throws `Error` si le formulaire n'a pas de `ChampFichiers` pour un champ « fichiers » : une liste
 * vide effacerait les fichiers de l'élément.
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
  const lues: Record<string, unknown> = {};
  for (const [champ, attendu] of Object.entries<Attendu>(forme)) {
    const texte = valeurs[champ] ?? "";
    const lecture =
      typeof attendu !== "string"
        ? lireChoix(texte, attendu)
        : attendu === "lien" || attendu === "lien?"
          ? lireLien(texte, valeurs[nomDuLien(champ)] ?? "", attendu)
          : attendu === "fichiers"
            ? lireLesFichiers(champ, valeurs)
            : lireChamp(texte, attendu);
    if ("raison" in lecture) erreurs.push({ champ: `body.${champ}`, message: lecture.raison });
    else lues[champ] = lecture.valeur;
  }
  if (erreurs.length > 0) {
    const detail = "Un ou plusieurs champs ne conviennent pas.";
    throw new ErreurApi(detail, { type: "about:blank", title: "", status: 422, detail, erreurs });
  }
  return lues as { -readonly [Champ in keyof Forme]: Lu<Forme[Champ]> };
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
 * Lit un champ.
 *
 * @param texte - Ce que la personne a rempli.
 * @param genre - Son genre.
 * @returns La valeur, ou la raison de la refuser.
 */
function lireChamp(
  texte: string,
  genre: Exclude<keyof Genres, "lien" | "lien?" | "fichiers">,
): Lecture {
  // Le navigateur n'envoie rien d'une case vide.
  if (genre === "oui-non") return { valeur: texte !== "" };
  if (texte.trim() === "") {
    return genre.endsWith("?") ? { valeur: null } : { raison: "Ce champ est obligatoire." };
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
 * @returns Le nombre, comme « 1 250 ».
 */
export function montrerEntier(nombre: number): string {
  return grouper(String(nombre));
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
 * Écrit l'heure d'un moment.
 *
 * @param date - Le moment.
 * @returns Par exemple « 9 h 10 ».
 */
function montrerHeure(date: Date): string {
  // Des espaces insécables : une heure ne se coupe pas en fin de ligne.
  return `${String(date.getHours())}\u00a0h\u00a0${String(date.getMinutes()).padStart(2, "0")}`;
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
  const heure = montrerHeure(date);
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
  return `demain à ${montrerHeure(date)}`;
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
