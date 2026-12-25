/**
 * Passage des champs d'un formulaire à la forme du contrat, et retour.
 *
 * Une somme d'argent reste un texte de bout en bout : un nombre de JavaScript
 * l'arrondirait.
 */
import type { ErreurDeChamp } from "@/contrats/commun";
import { ErreurApi } from "@/lib/api";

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
}

/** Une valeur lue, ou la raison de la refuser. */
type Lecture = { valeur: string | number | boolean | null } | { raison: string };

/**
 * Lit les champs d'un formulaire, dans la forme que le contrat leur donne.
 *
 * À appeler dans « envoyer » d'un `Formulaire`, qui place chaque refus sous son champ.
 *
 * @typeParam Forme - Les champs attendus.
 * @param valeurs - Ce que la personne a rempli.
 * @param forme - Le genre de chaque champ. « argent? » : la somme peut rester vide, et
 * vaut alors null.
 * @returns Les valeurs, prêtes à être envoyées à l'API.
 * @throws {@link ErreurApi} si des champs ne conviennent pas. Elle les nomme tous, comme
 * l'API le ferait.
 * @example
 * ```ts
 * const saisie: FactureSaisie = lireSaisie(valeurs, { numero: "texte", montant: "argent" });
 * ```
 */
export function lireSaisie<Forme extends Record<string, keyof Genres>>(
  valeurs: Record<string, string>,
  forme: Forme,
): { [Champ in keyof Forme]: Genres[Forme[Champ]] } {
  const erreurs: ErreurDeChamp[] = [];
  const lues: Record<string, unknown> = {};
  for (const [champ, genre] of Object.entries(forme)) {
    const lecture = lireChamp(valeurs[champ] ?? "", genre);
    if ("raison" in lecture) erreurs.push({ champ: `body.${champ}`, message: lecture.raison });
    else lues[champ] = lecture.valeur;
  }
  if (erreurs.length > 0) {
    const detail = "Un ou plusieurs champs ne conviennent pas.";
    throw new ErreurApi(detail, { type: "about:blank", title: "", status: 422, detail, erreurs });
  }
  return lues as { [Champ in keyof Forme]: Genres[Forme[Champ]] };
}

/**
 * Lit un champ.
 *
 * @param texte - Ce que la personne a rempli.
 * @param genre - Son genre.
 * @returns La valeur, ou la raison de la refuser.
 */
function lireChamp(texte: string, genre: keyof Genres): Lecture {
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
