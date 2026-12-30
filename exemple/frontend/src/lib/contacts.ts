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

/** Ce qu'il faut savoir des numéros d'un pays. */
interface Pays {
  /** Ce qui se compose après le « + ». */
  readonly indicatif: string;
  /**
   * Taille de chaque groupe de chiffres, comme on les lit dans le pays. Leur somme est le nombre de
   * chiffres : une ligne par longueur permise.
   */
  readonly groupes: readonly (readonly number[])[];
  /** Un numéro qui n'est à personne, tel qu'on l'écrit dans le pays. */
  readonly exemple: string;
  /** Vrai si un 0 s'écrit devant dans le pays, et disparaît après l'indicatif. */
  readonly zero?: true;
}

const PAR_DEUX = [2, 2, 2, 2] as const;

/**
 * La règle de chaque pays, la même que dans l'API. Seule la longueur est contrôlée : un opérateur
 * reçoit de nouveaux débuts de numéro. Pour ajouter un pays, écrivez sa ligne dans les deux.
 */
export const PAYS = {
  BF: { indicatif: "226", groupes: [PAR_DEUX], exemple: "70 00 00 00" },
  BJ: { indicatif: "229", groupes: [[2, ...PAR_DEUX]], exemple: "01 00 00 00 00" },
  CI: { indicatif: "225", groupes: [[2, ...PAR_DEUX]], exemple: "07 00 00 00 00" },
  CM: { indicatif: "237", groupes: [[1, ...PAR_DEUX]], exemple: "6 00 00 00 00" },
  FR: { indicatif: "33", groupes: [[1, ...PAR_DEUX]], exemple: "06 39 98 00 00", zero: true },
  GH: { indicatif: "233", groupes: [[2, 3, 4]], exemple: "010 000 0000", zero: true },
  GN: { indicatif: "224", groupes: [[3, 2, 2, 2], PAR_DEUX], exemple: "620 00 00 00" },
  GW: { indicatif: "245", groupes: [[3, 3, 3]], exemple: "950 000 000" },
  ML: { indicatif: "223", groupes: [PAR_DEUX], exemple: "70 00 00 00" },
  NE: { indicatif: "227", groupes: [PAR_DEUX], exemple: "90 00 00 00" },
  SN: { indicatif: "221", groupes: [[2, 3, 2, 2]], exemple: "77 000 00 00" },
  TG: { indicatif: "228", groupes: [PAR_DEUX], exemple: "90 00 00 00" },
} as const satisfies Record<string, Pays>;

/** Pays dont Kora connaît la règle, en deux lettres. */
export type CodePays = keyof typeof PAYS;

/**
 * Additionne la taille des groupes d'un numéro.
 *
 * @param groupes - Leurs tailles.
 * @returns Le nombre de chiffres.
 */
function compter(groupes: readonly number[]): number {
  return groupes.reduce((somme, taille) => somme + taille, 0);
}

/**
 * Lit un numéro de téléphone.
 *
 * @param texte - Ce qui a été saisi.
 * @param code - Pays du champ, comme « CI ». Un numéro n'a alors qu'une écriture, avec son
 * indicatif, et doit avoir le nombre de chiffres du pays. Un numéro étranger passe avec son « + ».
 * Sans pays, le numéro garde la façon dont il est écrit.
 * @returns Le numéro, une seule espace entre deux groupes, ou `null` si ce n'en est pas un.
 * @example
 * ```ts
 * lireTelephone(" +225 07  00 00 00 00 "); // « +225 07 00 00 00 00 »
 * lireTelephone("07.00.00.00.00", "CI"); // « +225 07 00 00 00 00 »
 * lireTelephone("07 00 00 00", "CI"); // null : il manque deux chiffres
 * ```
 */
export function lireTelephone(texte: string, code?: CodePays): string | null {
  const numero = nettoyer(texte).replaceAll(/\s+/g, " ");
  if (!/^\(?\+?[0-9 .()-]+$/.test(numero) || longueur(numero) > LONGUEURS.telephone) return null;
  if (code !== undefined) return lireDansUnPays(numero, PAYS[code]);
  return bonCompte(numero.replaceAll(/\D/g, "").length) ? numero : null;
}

/**
 * Dit si un numéro de n'importe quel pays peut avoir ce nombre de chiffres.
 *
 * @param chiffres - Leur nombre.
 * @returns Vrai de 6, ceux d'un petit pays, à 15, ceux d'un numéro international.
 */
function bonCompte(chiffres: number): boolean {
  return chiffres >= 6 && chiffres <= 15;
}

/**
 * Écrit un numéro de la seule façon que le champ garde.
 *
 * @param numero - Des chiffres et les signes permis entre eux.
 * @param pays - Le pays du champ.
 * @returns Le numéro avec son indicatif, ou `null` si le compte des chiffres n'est pas bon.
 */
function lireDansUnPays(numero: string, pays: Pays): string | null {
  let chiffres = numero.replaceAll(/\D/g, "");
  let reste = numero;
  if (!numero.includes("+")) {
    // D'abord le numéro du pays : dix chiffres qui commencent par 00 en sont peut-être un.
    const ici = grouperParPays(chiffres, pays, pays.zero ?? false);
    if (ici !== null) return ici;
    if (!chiffres.startsWith("00")) {
      // « 225 07 00 00 00 00 » : le + est oublié, mais le compte est exact.
      return chiffres.startsWith(pays.indicatif)
        ? grouperParPays(chiffres.slice(pays.indicatif.length), pays)
        : null;
    }
    chiffres = chiffres.slice(2);
    reste = numero.replace(/^\D*0\D*0/, "");
  }
  const connu = Object.values<Pays>(PAYS).find(({ indicatif }) => chiffres.startsWith(indicatif));
  if (connu) return grouperParPays(chiffres.slice(connu.indicatif.length), connu);
  // Le « (0) » de « +44 (0)20 » se lit, mais ne se compose pas depuis l'étranger.
  const groupes = reste.replace("(0)", " ").match(/\d+/g) ?? [];
  if (chiffres.startsWith("0") || !bonCompte(groupes.join("").length)) return null;
  return `+${groupes.join(" ")}`;
}

/**
 * Écrit un numéro d'un pays connu, avec son indicatif et ses groupes.
 *
 * @param chiffres - Ses chiffres, sans l'indicatif.
 * @param pays - Son pays.
 * @param avecZero - Vrai si le 0 du pays doit être là, faux s'il n'existe pas. Sans rien, il peut
 * être là ou non : « +33 (0)6 » et « +33 6 » se lisent tous deux.
 * @returns Le numéro, ou `null` si le compte des chiffres n'est pas bon.
 */
function grouperParPays(
  chiffres: string,
  pays: Pays,
  avecZero = (pays.zero ?? false) && chiffres.startsWith("0"),
): string | null {
  if (avecZero && !chiffres.startsWith("0")) return null;
  const suite = avecZero ? chiffres.slice(1) : chiffres;
  // « 0033 6 12 34 5 » : un numéro international trop court, et non un numéro du pays.
  if (avecZero && suite.startsWith("0")) return null;
  const groupes = pays.groupes.find((tailles) => compter(tailles) === suite.length);
  if (!groupes) return null;
  let place = 0;
  const ecrits = groupes.map((taille) => suite.slice(place, (place += taille)));
  return [`+${pays.indicatif}`, ...ecrits].join(" ");
}

/**
 * Dit à une personne comment écrire un numéro.
 *
 * @param code - Pays du champ, s'il en a un.
 * @returns La phrase à montrer sous le champ, la même que celle de l'API.
 */
export function direLeTelephone(code?: CodePays): string {
  if (code === undefined) return "Écrivez un numéro de téléphone, comme +225 07 00 00 00 00.";
  const { groupes, exemple, zero }: Pays = PAYS[code];
  const combien = groupes.map((tailles) => String(compter(tailles) + (zero ? 1 : 0))).join(" ou ");
  return `Écrivez les ${combien} chiffres du numéro, comme ${exemple}, ou un numéro étranger avec son +.`;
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
