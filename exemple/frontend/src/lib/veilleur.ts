/**
 * Pose ou retire le veilleur, le programme qui montre « Pas de connexion » quand le serveur ne
 * répond pas. Il ne garde rien dans le navigateur : voir backend/app/installable/veilleur.js.
 */

/** Adresse du programme. Elle ne change jamais : c'est par elle qu'il se corrige et se retire. */
const ADRESSE = "/api/installable/veilleur.js";

/**
 * Dit si un programme déjà posé est le veilleur de Kora, et non celui du projet.
 *
 * @param pose - Le programme, tel que le navigateur le connaît.
 * @returns Vrai si c'est le nôtre.
 */
function estLeNotre(pose: ServiceWorkerRegistration): boolean {
  const programme = pose.active ?? pose.waiting ?? pose.installing;
  return programme !== null && new URL(programme.scriptURL).pathname === ADRESSE;
}

/** Dernier réglage appliqué : la session est relue à chaque page, le veilleur non. */
let regle: boolean | undefined;

/**
 * Met le veilleur dans l'état que le développeur a choisi.
 *
 * Sans effet en HTTP, où les navigateurs le refusent, et sous « kora dev » : il resterait à cette
 * adresse du poste, chez un autre projet. Si le projet a déjà posé son propre programme, celui-ci
 * garde sa place.
 *
 * @param installable - Vrai pour poser le veilleur, faux pour le retirer.
 */
export async function reglerLeVeilleur(installable: boolean): Promise<void> {
  if (process.env.NODE_ENV === "development" || !("serviceWorker" in navigator)) return;
  if (regle === installable) return;
  regle = installable;
  try {
    const poses = await navigator.serviceWorker.getRegistrations();
    if (!installable) {
      await Promise.all(poses.filter(estLeNotre).map((pose) => pose.unregister()));
      return;
    }
    const pris = poses.some((pose) => !estLeNotre(pose) && new URL(pose.scope).pathname === "/");
    if (pris) return;
    await navigator.serviceWorker.register(ADRESSE, { scope: "/", updateViaCache: "none" });
  } catch {
    // Un certificat que l'appareil ne connaît pas, ou un navigateur en mode privé. L'application
    // marche sans lui : la page suivante réessaie.
    regle = undefined;
  }
}
