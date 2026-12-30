/**
 * Alertes du serveur, reçues à l'instant où elles commencent et finissent.
 *
 * Le wrapper de Kora les envoie par une connexion WebSocket, gardée d'une page à l'autre. Une page
 * déjà reliée le reste quand l'application tombe : c'est là que l'alerte sert le plus.
 */
import type { AccesAuDirect } from "@/contrats/alertes";
import type { MonCompte } from "@/contrats/comptes";
import { ErreurApi, lireEnSilence } from "@/lib/api";

/** Droit de les voir. L'administrateur l'a seul au départ. */
export const VOIR_LES_ALERTES = "alertes.voir";

/** Une alerte qui dure. Les noms sont ceux que donne le wrapper. */
export interface AlerteDuServeur {
  /** Change quand elle mérite d'être relue : quelqu'un l'a peut-être masquée. */
  cle: string;
  /** Son nom, comme « Disque presque plein ». */
  nom: string;
  /** Ce qui se passe, en une phrase. */
  constat: string;
  /** Moment où elle a commencé, au format ISO 8601. */
  depuis: string;
}

/** De qui sont les alertes masquées. */
type Personne = Pick<MonCompte, "id" | "email">;

/** Adresse de la connexion, sur le même serveur que la page. Elle est écrite aussi dans le wrapper. */
const CHEMIN = "/_kora/direct";
/** Où l'onglet garde les alertes masquées : le compte de la personne, puis leurs clés. */
const MASQUEES = "kora:alertes-masquees";
const AUCUNE: readonly AlerteDuServeur[] = [];

let enCours = AUCUNE;
let ouverte = false;
const ecouteurs = new Set<() => void>();

/**
 * Remplace les alertes, et le dit à qui les montre.
 *
 * @param alertes - Celles qui durent.
 */
function changer(alertes: readonly AlerteDuServeur[]) {
  enCours = alertes;
  for (const prevenir of ecouteurs) prevenir();
}

/**
 * Demande de quoi se connecter.
 *
 * @returns Le jeton, ou `null` s'il n'y a rien à suivre, comme sous « kora dev ».
 * @throws {@link ErreurApi} si l'API refuse ou ne répond pas.
 */
async function demanderUnJeton(): Promise<string | null> {
  return (await lireEnSilence<AccesAuDirect>("/api/alertes/acces")).jeton;
}

/**
 * Dit si l'API refuse à la personne de suivre les alertes : sa session est finie, ou elle n'en a
 * plus le droit. Recommencer ne servirait à rien.
 *
 * @param erreur - Ce que l'API a répondu.
 * @returns Vrai si c'est un refus.
 */
function estUnRefus(erreur: unknown): boolean {
  return erreur instanceof ErreurApi && [401, 403].includes(erreur.probleme?.status ?? 0);
}

/** Ouvre la connexion. Elle revient seule après une coupure, et se tait si elle est refusée. */
async function ouvrir() {
  const premier = await demanderUnJeton();
  if (premier === null) return;
  // Chargé seulement quand il y a quelque chose à suivre : les autres pages n'en portent pas le poids.
  const { Centrifuge, UnauthorizedError } = await import("centrifuge");
  const adresse = `${location.origin.replace(/^http/, "ws")}${CHEMIN}`;
  const connexion = new Centrifuge(adresse, {
    token: premier,
    // Après un redémarrage du serveur, toutes les pages ouvertes reviennent à la fois.
    minReconnectDelay: 2000,
    getToken: async () => {
      try {
        const jeton = await demanderUnJeton();
        if (jeton !== null) return jeton;
      } catch (erreur) {
        // Un serveur qui redémarre : la connexion redemande un peu plus tard.
        if (!estUnRefus(erreur)) throw erreur;
      }
      throw new UnauthorizedError("");
    },
  });
  /**
   * Montre l'état reçu.
   *
   * @param recu - Ce que le wrapper envoie.
   * @param recu.data - Les alertes qui durent, ou `null` si elles ne sont pas pour ce client.
   */
  const montrer = ({ data }: { data: unknown }) => {
    changer((data as { en_cours: AlerteDuServeur[] } | null)?.en_cours ?? AUCUNE);
  };
  // L'état du moment, à l'arrivée, puis chaque changement.
  connexion.on("message", montrer).on("publication", montrer);
  connexion.on("disconnected", () => {
    changer(AUCUNE);
    // Refusée pour de bon : la page suivante réessaiera, au cas où le droit est revenu.
    ouverte = false;
  });
  connexion.connect();
}

/**
 * Suit les alertes, jusqu'au prochain chargement de la page. À appeler à chaque page, pour qui en a
 * le droit : déjà reliée, elle ne fait rien.
 */
export function suivreLesAlertes() {
  if (ouverte) return;
  ouverte = true;
  ouvrir().catch(() => {
    // L'API n'a pas répondu, ou le script n'est pas arrivé : la page suivante réessaiera.
    ouverte = false;
  });
}

/**
 * Prévient à chaque changement, pour `useSyncExternalStore`.
 *
 * @param prevenir - À appeler.
 * @returns De quoi ne plus être prévenu.
 */
export function ecouterLesAlertes(prevenir: () => void): () => void {
  ecouteurs.add(prevenir);
  return () => {
    ecouteurs.delete(prevenir);
  };
}

/**
 * Donne les alertes qui durent.
 *
 * @returns Les alertes, la même liste tant que rien ne change.
 */
export const lesAlertes = (): readonly AlerteDuServeur[] => enCours;

/**
 * Garde les clés des alertes masquées.
 *
 * @param id - Compte de la personne.
 * @param cles - Les clés.
 */
function garderLesMasquees(id: string, cles: readonly string[]) {
  try {
    window.sessionStorage.setItem(MASQUEES, [id, ...cles].join(" "));
  } catch {
    // Mémoire interdite ou pleine : le bandeau reviendra à la page suivante.
  }
}

/**
 * Relit les alertes que la personne a masquées dans cet onglet.
 *
 * Avant l'alpha.4, elles se rangeaient sous son adresse. Elles sont reprises une fois : son compte la
 * remplace.
 *
 * @param compte - La personne connectée. Ce qu'une autre a masqué avant elle ne compte pas.
 * @returns Leurs clés. Vide si le navigateur interdit cette mémoire.
 */
export function alertesMasquees({ id, email }: Personne): string[] {
  try {
    const [qui, ...cles] = (window.sessionStorage.getItem(MASQUEES) ?? "").split(" ");
    if (qui === email) garderLesMasquees(id, cles);
    return qui === id || qui === email ? cles : [];
  } catch {
    return [];
  }
}

/**
 * Masque des alertes dans cet onglet, tant qu'elles ne changent pas.
 *
 * @param compte - La personne.
 * @param alertes - Celles qu'elle a lues.
 */
export function masquerLesAlertes({ id }: Personne, alertes: readonly AlerteDuServeur[]) {
  garderLesMasquees(
    id,
    alertes.map(({ cle }) => cle),
  );
}
