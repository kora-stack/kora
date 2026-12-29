/**
 * Téléphone, adresse e-mail et lien web : la règle de chacun, et ce qui se passe quand on le touche.
 *
 * L'API a la même règle, dans « backend/app/contacts.py » : changez les deux ensemble. Celle-ci
 * évite un aller et retour à qui se trompe ; seule celle de l'API protège.
 */

/** Caractères gardés, au plus. Le contrat d'un module a les mêmes nombres. */
export const LONGUEURS = { telephone: 40, email: 254, web: 500 };

/** Début d'une adresse qui dit déjà comment s'ouvrir. « exemple.ci:8080 » n'en est pas un. */
const PROTOCOLE = /^(?:[a-z][a-z0-9+.-]*:(?!\d)|\/\/)/i;

/**
 * Morceau du nom d'un site : lettres et chiffres, accents compris. Un nom et un mot de passe devant
 * l'adresse n'y entrent pas : « https://banque.ci@autre.ci » mènerait à « autre.ci ». Le « _ » du
 * milieu sert sur un réseau local : « http://mon_serveur ».
 */
const MOT = String.raw`[\p{L}\p{N}](?:[\p{L}\p{N}_-]*[\p{L}\p{N}])?`;
const PORT = String.raw`(?:6553[0-5]|655[0-2]\d|65[0-4]\d{2}|6[0-4]\d{3}|[1-5]\d{4}|\d{1,4})`;
const LIEN = new RegExp(
  String.raw`^https?://${MOT}(?:\.${MOT})*\.?(?::${PORT})?(?:[/?#][^\s<>"\\]*)?$`,
  "iu",
);
const SANS_PROTOCOLE = new RegExp(String.raw`^${MOT}(?:\.${MOT})+\.?(?![^:/?#])`, "u");

/** Signe que rien ne montre, ou qui coupe la ligne : il cacherait une partie de l'adresse. */
const INVISIBLE = /[\p{C}\p{Zl}\p{Zp}]/u;

/**
 * Reconnaît ce que l'effacement d'une personne a laissé dans un champ obligatoire.
 *
 * @param texte - La valeur du champ.
 * @returns Vrai pour « Effacé ». La fiche se modifie alors encore, sans redemander ce que l'on a
 * promis d'oublier.
 */
export function estEfface(texte: string): boolean {
  return /^Effacé(?: [0-9a-f]{12})?$/.test(texte);
}

/**
 * Dit si un texte n'a rien de visible : un copier-coller laisse parfois un signe que rien ne montre.
 *
 * @param texte - Ce qui a été saisi.
 * @returns Vrai si le champ est vide pour la personne.
 */
export function estInvisible(texte: string): boolean {
  return /^[\p{Cc}\p{Cf}\p{Z}]*$/u.test(texte);
}

/**
 * Dit si un texte dépasse ce que son champ garde.
 *
 * @param texte - Ce qui a été saisi.
 * @param genre - Le genre du champ.
 * @returns Vrai s'il est trop long, sans compter ce que la lecture retire.
 */
export function estTropLong(texte: string, genre: keyof typeof LONGUEURS): boolean {
  return longueur(nettoyer(texte)) > LONGUEURS[genre];
}

/**
 * Retire ce qu'un copier-coller ajoute sans que rien ne le montre.
 *
 * @param texte - Ce qui a été saisi.
 * @returns Le texte, sans signe invisible ni espace autour.
 */
function nettoyer(texte: string): string {
  return texte
    .normalize("NFC")
    .replaceAll(/\p{Cf}/gu, "")
    .trim();
}

/**
 * Compte les caractères comme l'API : un émoji en vaut un, et non deux.
 *
 * @param texte - Le texte.
 * @returns Leur nombre.
 */
function longueur(texte: string): number {
  return Array.from(texte).length;
}

/**
 * Lit un numéro de téléphone, sans changer la façon dont il est écrit.
 *
 * @param texte - Ce qui a été saisi.
 * @returns Le numéro, une seule espace entre deux groupes, ou `null` si ce n'en est pas un.
 * @example
 * ```ts
 * lireTelephone(" +225 07  00 00 00 00 "); // « +225 07 00 00 00 00 »
 * ```
 */
export function lireTelephone(texte: string): string | null {
  const numero = nettoyer(texte).replaceAll(/\s+/g, " ");
  const chiffres = numero.replaceAll(/\D/g, "").length;
  const convient =
    /^\(?\+?[0-9 .()-]+$/.test(numero) &&
    chiffres >= 6 &&
    chiffres <= 15 &&
    longueur(numero) <= LONGUEURS.telephone;
  return convient ? numero : null;
}

/**
 * Lit une adresse e-mail. Seul un envoi prouverait qu'elle existe.
 *
 * @param texte - Ce qui a été saisi.
 * @returns L'adresse, avec ses majuscules, ou `null` si ce n'en est pas une.
 */
export function lireEmail(texte: string): string | null {
  const adresse = nettoyer(texte);
  const convient =
    /^[^@\s<>,;"]+@[^@\s<>,;"]+$/.test(adresse) &&
    !INVISIBLE.test(adresse) &&
    longueur(adresse) <= LONGUEURS.email;
  return convient ? adresse : null;
}

/**
 * Lit l'adresse d'une page web. Seuls « http » et « https » passent : « javascript: » exécuterait
 * du code dans la page de qui touche le lien.
 *
 * @param texte - Ce qui a été saisi.
 * @returns L'adresse, avec « https:// » devant s'il manquait, ou `null` si ce n'en est pas une.
 * @example
 * ```ts
 * lireWeb("exemple.ci/menu"); // « https://exemple.ci/menu »
 * ```
 */
export function lireWeb(texte: string): string | null {
  let lien = nettoyer(texte);
  if (longueur(lien) > LONGUEURS.web) return null;
  if (!PROTOCOLE.test(lien)) {
    // Sans point, « bonjour » deviendrait une adresse.
    if (!SANS_PROTOCOLE.test(lien)) return null;
    lien = `https://${lien}`;
  }
  const convient = LIEN.test(lien) && !INVISIBLE.test(lien) && longueur(lien) <= LONGUEURS.web;
  return convient ? lien : null;
}

/**
 * Donne ce que le téléphone compose quand on touche un numéro.
 *
 * @param numero - Le numéro, comme on le lit.
 * @returns L'adresse à ouvrir, comme « tel:+2250700000000 ». Le « (0) » de « +44 (0)20 » se lit,
 * mais ne se compose pas depuis l'étranger.
 */
export function adresseDAppel(numero: string): string {
  const compose = numero.includes("+") ? numero.replace(/\(0\)/, "") : numero;
  return `tel:${compose.replaceAll(/[^\d+]/g, "")}`;
}

/**
 * Donne ce qui s'ouvre quand on touche une adresse e-mail : un message neuf, à cette adresse.
 *
 * @param email - L'adresse.
 * @returns L'adresse à ouvrir. Un « ? » dans l'adresse ne peut pas y ajouter un objet ou une copie.
 */
export function adresseDEcriture(email: string): string {
  return `mailto:${encodeURIComponent(email).replaceAll("%40", "@")}`;
}
