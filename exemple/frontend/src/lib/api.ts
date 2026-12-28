/**
 * Accès à l'API. Tout le front passe par ici : une erreur y prend toujours la
 * même forme, avec un message prêt à être affiché.
 */
import type { Probleme } from "@/contrats/commun";
import { aller, allerALaConnexion, COMPTE } from "@/lib/navigation";

/**
 * Une demande à l'API a échoué.
 *
 * Le message est écrit pour l'utilisateur : une page peut l'afficher tel quel.
 *
 * @example Réagir à un cas précis
 * ```ts
 * try {
 *   await lire<Facture>(adresse);
 * } catch (erreur) {
 *   if (erreur instanceof ErreurApi && erreur.probleme?.status === 404) afficherAbsente();
 *   else throw erreur;
 * }
 * ```
 */
export class ErreurApi extends Error {
  override name = "ErreurApi";

  /**
   * Crée l'erreur. `lire` s'en charge ; une page n'a qu'à l'attraper.
   *
   * @param message - Ce qui s'est passé, en clair.
   * @param probleme - Ce que l'API dit de l'erreur : code, référence, champs
   * refusés. Absent si elle n'a pas pu répondre.
   * @param options - Erreur d'origine, dans « cause ».
   */
  constructor(
    message: string,
    readonly probleme?: Probleme,
    options?: ErrorOptions,
  ) {
    super(message, options);
  }
}

/** Le genre d'erreur par lequel l'API dit que personne n'est connecté. */
const CONNEXION = "kora:connexion-necessaire";
/** Celui qui demande d'activer d'abord la double authentification. */
const PROTECTION = "kora:protection-necessaire";
/** Celui qui dit qu'aucun rôle de la personne ne permet ce geste. */
const DROIT = "kora:droit-necessaire";

/**
 * Événement de `window` : l'API a refusé un geste que la page croyait permis. Les droits
 * de la personne ont donc changé depuis son arrivée, et `Connecte` les relit.
 */
export const DROITS_CHANGES = "kora:droits-changes";

/** Le genre d'erreur par lequel l'API dit que l'élément a changé depuis qu'il a été lu. */
export const MODIFIE = "kora:modifie-entre-temps";

/** Le genre d'erreur par lequel l'API dit que la base est arrêtée, et la personne connectée. */
export const SECOURS = "kora:secours";
/**
 * Événement de `window` : l'API vient de dire que la base est arrêtée. `Connecte` montre
 * alors le bandeau.
 */
export const BASE_ARRETEE = "kora:base-arretee";

/**
 * Lit une adresse de l'API.
 *
 * À utiliser pour toute lecture depuis une page, plutôt que `fetch` : les erreurs
 * prennent toutes la même forme, et une personne déconnectée est menée à la page de
 * connexion.
 *
 * @typeParam Reponse - Forme de la réponse. Elle vient de src/contrats, jamais
 * d'un type écrit à la main. Elle n'est pas revérifiée à l'exécution : l'API suit
 * le contrat, et ses tests s'en assurent.
 * @param chemin - Adresse sans nom de serveur, comme « /api/etat » : l'API est à
 * la même adresse que la page.
 * @param signal - Permet d'abandonner la demande, par exemple quand la page
 * change.
 * @returns Le contenu de la réponse.
 * @throws {@link ErreurApi} si le serveur ne répond pas, si la demande est
 * abandonnée, si l'API rend une erreur ou si la réponse est illisible.
 * @example
 * ```ts
 * const { heure } = await lire<LireEtatResponse>("/api/etat");
 * ```
 */
export async function lire<Reponse>(chemin: string, signal?: AbortSignal): Promise<Reponse> {
  return (await demander(chemin, { signal: signal ?? null })) as Reponse;
}

/**
 * Lit une adresse de l'API sans que la personne l'ait demandé, comme toutes les dix minutes.
 *
 * Elle ne prolonge pas la session : personne n'est peut-être devant l'écran. Et un refus ne change
 * rien à la page, où quelqu'un est peut-être en train d'écrire.
 *
 * @typeParam Reponse - Forme de la réponse, comme pour {@link lire}.
 * @param chemin - Adresse sans nom de serveur.
 * @returns Le contenu de la réponse.
 * @throws {@link ErreurApi} dans les mêmes cas que {@link lire}.
 */
export async function lireEnSilence<Reponse>(chemin: string): Promise<Reponse> {
  const reponse = await atteindre(chemin, { headers: { "x-kora-seule": "1" } });
  if (!reponse.ok) throw await expliquer(reponse);
  return (await lireLaReponse(reponse)) as Reponse;
}

/**
 * Demande à l'API de changer quelque chose.
 *
 * @typeParam Reponse - Forme de la réponse, comme pour {@link lire}. À omettre si
 * l'API ne rend rien.
 * @param methode - Ce qu'on fait : « POST » pour créer ou agir, « PUT » ou « PATCH »
 * pour modifier, « DELETE » pour retirer.
 * @param chemin - Adresse sans nom de serveur.
 * @param corps - Données à envoyer, dans la forme que le contrat leur donne.
 * @param cle - Numéro de l'envoi, donné par `Formulaire`. Le même envoi répété après une
 * coupure ne se fait alors qu'une fois, si la route prend « EnvoiDeLaPage ».
 * @returns Le contenu de la réponse, ou `undefined` si elle est vide.
 * @throws {@link ErreurApi} dans les mêmes cas que {@link lire}. Ses
 * `probleme.erreurs` nomment les champs refusés ; `Formulaire` les affiche seul.
 * @example
 * ```ts
 * await envoyer("DELETE", `/api/factures/${id}`);
 * const facture = await envoyer<Facture>("POST", "/api/factures", { montant: "120.00" });
 * ```
 */
export async function envoyer<Reponse = undefined>(
  methode: "POST" | "PUT" | "PATCH" | "DELETE",
  chemin: string,
  corps?: object,
  cle?: string,
): Promise<Reponse> {
  const headers = {
    ...(corps && { "content-type": "application/json" }),
    ...(cle && { "idempotency-key": cle }),
  };
  const body = corps ? JSON.stringify(corps) : null;
  return (await demander(chemin, { method: methode, headers, body })) as Reponse;
}

/**
 * Envoie un fichier, et dit au fur et à mesure où il en est.
 *
 * Une page se sert plutôt de `ChampFichiers`, qui montre la barre et garde la liste.
 *
 * @typeParam Reponse - Forme de la réponse, comme pour {@link lire}.
 * @param chemin - Adresse sans nom de serveur, comme « /api/factures/fichiers/scan ».
 * @param fichier - Le fichier.
 * @param suivi - Ce que la page veut savoir et faire pendant l'envoi.
 * @param suivi.avancer - Reçoit la part déjà partie, de 0 à 1.
 * @param suivi.signal - Permet d'abandonner l'envoi.
 * @param suivi.cle - Numéro de l'envoi, comme pour {@link envoyer}.
 * @returns Le contenu de la réponse.
 * @throws {@link ErreurApi} dans les mêmes cas que {@link lire}.
 * @example
 * ```ts
 * const joint = await envoyerFichier<FichierJoint>(adresse, fichier, { avancer: setPart });
 * ```
 */
export async function envoyerFichier<Reponse>(
  chemin: string,
  fichier: File,
  suivi: { avancer?: (part: number) => void; signal?: AbortSignal; cle?: string } = {},
): Promise<Reponse> {
  const reponse = await new Promise<Response>((rendre, refuser) => {
    // « fetch » ne dit pas ce qui est déjà parti : sur un réseau lent, la page semblerait figée.
    const envoi = new XMLHttpRequest();
    envoi.open("POST", chemin);
    envoi.setRequestHeader("content-type", fichier.type || "application/octet-stream");
    // Un en-tête n'admet pas les accents.
    envoi.setRequestHeader("x-nom-du-fichier", encodeURIComponent(fichier.name));
    if (suivi.cle) envoi.setRequestHeader("idempotency-key", suivi.cle);
    envoi.upload.onprogress = ({ loaded, total }) => {
      suivi.avancer?.(total > 0 ? loaded / total : 0);
    };
    envoi.onload = () => {
      const headers = { "content-type": envoi.getResponseHeader("content-type") ?? "" };
      rendre(new Response(envoi.responseText, { status: envoi.status, headers }));
    };
    envoi.onerror = envoi.onabort = () => {
      refuser(new ErreurApi("L'envoi a été coupé."));
    };
    suivi.signal?.addEventListener("abort", () => {
      envoi.abort();
    });
    if (suivi.signal?.aborted) refuser(new ErreurApi("L'envoi a été coupé."));
    else envoi.send(fichier);
  });
  return (await lireLaReponse(reponse)) as Reponse;
}

/**
 * Demande un fichier à l'API et l'enregistre dans les téléchargements du navigateur.
 *
 * Pour un fichier que l'API fabrique d'après ce qu'on lui envoie. Un fichier qui a sa propre adresse
 * se télécharge par un lien ordinaire.
 *
 * @param chemin - Adresse sans nom de serveur.
 * @param corps - Données à envoyer, dans la forme que le contrat leur donne.
 * @param nom - Nom du fichier enregistré.
 * @throws {@link ErreurApi} dans les mêmes cas que {@link lire}.
 * @example
 * ```ts
 * await telecharger("/api/factures/export", { mois: "2026-12" }, "factures.zip");
 * ```
 */
export async function telecharger(chemin: string, corps: object, nom: string): Promise<void> {
  const reponse = await atteindre(chemin, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(corps),
  });
  if (!reponse.ok) throw await refuser(reponse);
  let contenu: Blob;
  try {
    contenu = await reponse.blob();
  } catch (cause) {
    throw new ErreurApi("Le téléchargement a été coupé.", undefined, { cause });
  }
  const lien = document.createElement("a");
  lien.href = URL.createObjectURL(contenu);
  lien.download = nom;
  lien.click();
  // Pas tout de suite : Safari lit l'adresse après le clic.
  setTimeout(() => {
    URL.revokeObjectURL(lien.href);
  }, 60_000);
}

/**
 * Crée le numéro d'un envoi, que personne d'autre n'aura.
 *
 * `crypto.randomUUID` ferait la même chose, mais le navigateur ne le donne qu'en HTTPS : il
 * manque sur un réseau de bureau en HTTP.
 *
 * @returns Un UUID tiré au hasard.
 */
export function nouvelleCle(): string {
  const octets = [...crypto.getRandomValues(new Uint8Array(16))];
  // Les bits que la norme réserve : version 4, variante 1.
  const ecrits = octets.map((octet, rang) =>
    (rang === 6 ? (octet & 0x0f) | 0x40 : rang === 8 ? (octet & 0x3f) | 0x80 : octet)
      .toString(16)
      .padStart(2, "0"),
  );
  return ecrits.join("").replace(/^(.{8})(.{4})(.{4})(.{4})/, "$1-$2-$3-$4-");
}

/**
 * Fait une demande à l'API et lit sa réponse.
 *
 * @param chemin - Adresse sans nom de serveur.
 * @param options - Méthode, corps et signal, comme pour `fetch`.
 * @returns Le contenu de la réponse, ou `undefined` si elle est vide.
 * @throws {@link ErreurApi} si la demande n'aboutit pas.
 */
async function demander(chemin: string, options: RequestInit): Promise<unknown> {
  return lireLaReponse(await atteindre(chemin, options));
}

/**
 * Fait une demande à l'API, sans lire sa réponse.
 *
 * @param chemin - Adresse sans nom de serveur.
 * @param options - Méthode, corps et signal, comme pour `fetch`.
 * @returns La réponse, même si elle dit un refus.
 * @throws {@link ErreurApi} si le serveur ne répond pas.
 */
async function atteindre(chemin: string, options: RequestInit): Promise<Response> {
  try {
    return await fetch(chemin, options);
  } catch (cause) {
    // fetch n'échoue qu'ici : coupure du réseau, serveur arrêté, ou demande annulée.
    throw new ErreurApi("Le serveur ne répond pas.", undefined, { cause });
  }
}

/**
 * Lit la réponse à une demande.
 *
 * @param reponse - La réponse.
 * @returns Son contenu, ou `undefined` si elle est vide.
 * @throws {@link ErreurApi} si elle dit un refus, ou si elle est illisible.
 */
async function lireLaReponse(reponse: Response): Promise<unknown> {
  if (!reponse.ok) throw await refuser(reponse);
  if (reponse.status === 204) return undefined;
  try {
    return await reponse.json();
  } catch (cause) {
    throw new ErreurApi("La réponse du serveur est illisible.", undefined, { cause });
  }
}

/**
 * Explique un refus de l'API. S'il change la suite, comme une session finie, il est suivi d'effet.
 *
 * @param reponse - Réponse dont le code annonce une erreur.
 * @returns L'erreur, à lancer : la page garde la main jusqu'à son départ.
 */
async function refuser(reponse: Response): Promise<ErreurApi> {
  const erreur = await expliquer(reponse);
  if (erreur.probleme?.type === CONNEXION) allerALaConnexion();
  if (erreur.probleme?.type === PROTECTION) aller(COMPTE);
  if (erreur.probleme?.type === DROIT) window.dispatchEvent(new Event(DROITS_CHANGES));
  if (erreur.probleme?.type === SECOURS) window.dispatchEvent(new Event(BASE_ARRETEE));
  return erreur;
}

/**
 * Transforme une réponse d'erreur en {@link ErreurApi}.
 *
 * @param reponse - Réponse dont le code annonce une erreur.
 * @returns L'erreur, avec le problème décrit par l'API. Si la réponse vient
 * d'ailleurs, par exemple du wrapper pendant le démarrage, elle ne porte que le
 * code HTTP.
 */
async function expliquer(reponse: Response): Promise<ErreurApi> {
  if (reponse.headers.get("content-type")?.startsWith("application/problem+json")) {
    try {
      const probleme = (await reponse.json()) as Probleme;
      return new ErreurApi(probleme.detail, probleme);
    } catch {
      // Coupée en route. Le code HTTP dit encore quelque chose.
    }
  }
  return new ErreurApi(`Le serveur a répondu avec le code ${String(reponse.status)}.`);
}
