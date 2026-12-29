/**
 * Changements de page qui dépendent de la connexion.
 *
 * La page est chaque fois rechargée en entier : rien de ce qu'elle savait d'une
 * personne ne passe à la suivante.
 */

/** Page où l'on se connecte. */
export const CONNEXION = "/connexion/";
/** Page où chacun gère son compte. */
export const COMPTE = "/compte/";
/** Page où l'on apprend à se servir de l'application. */
export const AIDE = "/aide/";
/** Page où l'on gère les utilisateurs, avec le droit « comptes.gerer ». */
export const UTILISATEURS = "/utilisateurs/";
/** Page où l'on gère les rôles, avec le droit « roles.gerer ». */
export const ROLES = "/roles/";
/** Page où l'on compose les équipes, avec le droit « equipes.gerer ». */
export const EQUIPES = "/equipes/";
/** Page de ce qui attend la décision de la personne, si un module suit un circuit. */
export const VALIDATION = "/validation/";
/** Page où l'on règle qui valide, pour qui en a le droit dans un module. */
export const CIRCUITS = "/validation/circuits/";
/** Page où l'on lit qui a fait quoi, avec le droit « journal.lire ». */
export const JOURNAL = "/journal/";
/** Page où l'on trouve ce que l'application sait d'une personne, avec « donnees-personnelles.chercher ». */
export const DONNEES_PERSONNELLES = "/donnees-personnelles/";
/** Page où l'on suit ce qui se fait en arrière-plan, avec le droit « travaux.suivre ». */
export const TRAVAUX = "/travaux/";
/** Page où un client met son icône, avec le droit « installable.regler ». */
export const APPLICATION = "/application/";

/**
 * Mène à une page de l'application, sauf si l'on y est déjà.
 *
 * @param adresse - Chemin de la page, comme « /compte/ ».
 */
export function aller(adresse: string) {
  // Sans ce contrôle, une page dont l'API refuse les demandes se rechargerait sans fin.
  if (new URL(adresse, location.origin).pathname !== location.pathname) location.assign(adresse);
}

/**
 * Mène à la page de connexion, qui ramènera ici ensuite.
 */
export function allerALaConnexion() {
  const ici = location.pathname + location.search + location.hash;
  aller(ici === "/" ? CONNEXION : `${CONNEXION}?retour=${encodeURIComponent(ici)}`);
}

/**
 * Lit la page où revenir après la connexion, dans l'adresse de la page.
 *
 * N'importe qui peut fabriquer un lien vers la page de connexion. Une adresse
 * extérieure est donc ignorée : la personne, rassurée d'avoir vu le bon site,
 * donnerait ses informations au suivant.
 *
 * @param recherche - Partie « ?… » de l'adresse, comme `location.search`.
 * @returns Un chemin de l'application ; l'accueil si rien de sûr n'est donné.
 * @example
 * ```ts
 * retourSur("?retour=%2Ffactures%2F%3Fpage%3D2"); // "/factures/?page=2"
 * retourSur("?retour=https%3A%2F%2Fpirate.test"); // "/"
 * ```
 */
export function retourSur(recherche: string): string {
  const retour = new URLSearchParams(recherche).get("retour");
  if (!retour?.startsWith("/")) return "/";
  let url: URL;
  try {
    // Le navigateur lit « //pirate.test » et « /\pirate.test » comme d'autres serveurs :
    // c'est à lui de dire où l'adresse mène, pas à une règle écrite ici.
    url = new URL(retour, location.origin);
  } catch {
    return "/";
  }
  // Après « /./ », il peut rester « //pirate.test » : relu seul, ce serait un autre serveur.
  if (url.origin !== location.origin || url.pathname.startsWith("//")) return "/";
  if (url.pathname === CONNEXION) return "/";
  return url.pathname + url.search + url.hash;
}
