/**
 * Fichiers d'un champ : ce qu'un formulaire en garde, et ce que la page contrôle avant l'envoi.
 *
 * L'API refait chaque contrôle, sur le contenu. Ceux d'ici évitent d'attendre dix minutes, sur un
 * réseau lent, pour apprendre qu'un fichier est trop grand.
 */
import type { FichierJoint, ReglesDeFichier } from "@/contrats/commun";

/** Ce qu'un formulaire garde d'un fichier. Son identifiant est vide tant qu'il n'est pas parti. */
export type Envoye = Pick<FichierJoint, "id" | "nom" | "taille">;

/** Ce qui empêche d'enregistrer un formulaire quand un de ses fichiers n'a pas pu partir. */
export const PAS_PARTI = "Un fichier n'est pas parti : retirez-le, ou réessayez.";

/** Les photos que l'iPhone prend. Aucun navigateur ne les montre, sauf Safari. */
const HEIC = /\.(?:heic|heif)$|^image\/hei[cf]/i;

/** Points d'une photo convertie, au plus : au-delà, l'iPhone rend une image vide. */
const POINTS = 16_000_000;

/**
 * Donne le nom sous lequel un formulaire garde ce qui empêche d'enregistrer un champ de fichiers.
 *
 * @param champ - Nom du champ dans le contrat.
 * @returns Le nom. Aucun champ d'un contrat ne contient « : ».
 */
export function nomDeLEnvoi(champ: string): string {
  return `${champ}:envoi`;
}

/**
 * Écrit des fichiers dans un champ de formulaire. Avec leur nom : un brouillon les montre ensuite
 * sans rien demander.
 *
 * @param fichiers - Les fichiers, dans l'ordre.
 * @returns Le texte. Vide s'il n'y en a pas.
 */
export function ecrireFichiers(fichiers: readonly Envoye[]): string {
  if (fichiers.length === 0) return "";
  return JSON.stringify(fichiers.map(({ id, nom, taille }) => ({ id, nom, taille })));
}

/**
 * Relit ce que {@link ecrireFichiers} a écrit.
 *
 * @param texte - Le texte.
 * @returns Les fichiers, dans l'ordre.
 */
export function lireFichiers(texte: string): Envoye[] {
  return texte === "" ? [] : (JSON.parse(texte) as Envoye[]);
}

/**
 * Écrit une taille comme on la lit.
 *
 * @param octets - La taille.
 * @returns Par exemple « 340 Ko » ou « 2,4 Mo », avec une espace qui ne se coupe pas en fin de ligne.
 */
export function montrerTaille(octets: number): string {
  if (octets < 1_048_576) return `${String(Math.max(1, Math.round(octets / 1024)))}\u00a0Ko`;
  const enMo = (octets / 1_048_576).toFixed(1).replace(/\.0$/, "").replace(".", ",");
  return `${enMo}\u00a0Mo`;
}

/**
 * Donne à une fenêtre de choix les genres à proposer.
 *
 * L'iPhone y lit aussi qu'il doit donner ses photos en JPEG : le HEIC n'y est jamais.
 *
 * @param regles - Ce que le champ accepte.
 * @returns La valeur de l'attribut « accept ».
 */
export function proposer(regles: ReglesDeFichier): string {
  return regles.genres.flatMap(({ mime, extensions }) => [mime, ...extensions]).join(",");
}

/**
 * Prépare un fichier à partir : le contrôle, et change une photo HEIC en JPEG.
 *
 * @param fichier - Le fichier choisi.
 * @param regles - Ce que le champ accepte.
 * @returns Le fichier à envoyer, ou la raison de le refuser, écrite pour la personne.
 */
export async function preparer(
  fichier: File,
  regles: ReglesDeFichier,
): Promise<{ fichier: File } | { raison: string }> {
  const veutDuJpeg = regles.genres.some(({ mime }) => mime === "image/jpeg");
  if (veutDuJpeg && (HEIC.test(fichier.name) || HEIC.test(fichier.type))) {
    const photo = await enJpeg(fichier);
    if (!photo) {
      return {
        raison:
          "Ce navigateur ne sait pas lire une photo HEIC. Envoyez-la depuis l'iPhone, ou enregistrez-la d'abord en JPEG.",
      };
    }
    fichier = photo;
  }
  const fin = /\.[^.]+$/.exec(fichier.name)?.[0].toLowerCase();
  const connu = regles.genres.some(
    ({ mime, extensions }) => mime === fichier.type || (fin && extensions.includes(fin)),
  );
  if (fin && !connu) {
    const noms = regles.genres.map(({ nom }) => nom).join(", ");
    return {
      raison: `Ce genre de fichier n'est pas accepté ici. Envoyez l'un de ceux-ci : ${noms}.`,
    };
  }
  if (fichier.size > regles.taille) {
    const [fait, limite] = [montrerTaille(fichier.size), montrerTaille(regles.taille)];
    // « Il fait 20 Mo, la limite est de 20 Mo » n'aiderait personne.
    const dit = fait === limite ? "est trop grand" : `fait ${fait}`;
    return { raison: `Ce fichier ${dit} : la limite est de ${limite}.` };
  }
  if (fichier.size === 0) return { raison: "Ce fichier est vide." };
  return { fichier };
}

/**
 * Change une photo HEIC en JPEG, si ce navigateur sait la lire. Safari le sait.
 *
 * Elle perd au passage sa position et ses autres renseignements cachés.
 *
 * @param photo - La photo.
 * @returns La même en JPEG, dans le bon sens, ou `undefined`.
 */
async function enJpeg(photo: File): Promise<File | undefined> {
  let image: ImageBitmap;
  try {
    image = await createImageBitmap(photo);
  } catch {
    return undefined;
  }
  const echelle = Math.min(1, Math.sqrt(POINTS / (image.width * image.height)));
  const toile = document.createElement("canvas");
  toile.width = Math.round(image.width * echelle);
  toile.height = Math.round(image.height * echelle);
  const dessin = toile.getContext("2d");
  dessin?.drawImage(image, 0, 0, toile.width, toile.height);
  image.close();
  // Le navigateur manque de mémoire : la toile est vide, et la photo partirait toute noire.
  if (!dessin) return undefined;
  const contenu = await new Promise<Blob | null>((rendre) => {
    toile.toBlob(rendre, "image/jpeg", 0.9);
  });
  const nom = photo.name.replace(/\.[^.]+$/, "") + ".jpg";
  return contenu ? new File([contenu], nom, { type: "image/jpeg" }) : undefined;
}
