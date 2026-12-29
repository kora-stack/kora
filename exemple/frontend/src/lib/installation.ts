/**
 * Installation de l'application sur l'appareil : ce qui est possible ici, et la demande au navigateur.
 *
 * Chrome et Edge préviennent la page, une seule fois et dès la première, qu'ils peuvent installer.
 * Ce fichier garde cette invitation jusqu'à ce que la personne touche le bouton, dans « Mon compte ».
 */
import { useSyncExternalStore } from "react";

import { convient } from "@/lib/ecran";

/** L'invitation de Chrome et Edge. TypeScript ne la connaît pas : elle n'est pas encore une norme. */
interface Invitation extends Event {
  /** Ouvre la question du navigateur. Ne sert qu'une fois. */
  prompt: () => Promise<unknown>;
  /** Ce que la personne a répondu. */
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

/**
 * Ce que la personne peut faire ici :
 *
 * - « installee » : rien, elle est dans la fenêtre de l'application, ou vient de l'installer ;
 * - « bouton » : le navigateur attend sa réponse ;
 * - « http » : la page n'est pas chiffrée ;
 * - « iphone », « mac » : quelques gestes, car Safari n'a pas de bouton ;
 * - « menu » : le navigateur sait installer, mais ne propose rien. Souvent, c'est déjà fait ;
 * - « autre » : un autre navigateur, qui installe peut-être par son menu, comme Firefox sur Android.
 */
export type Possibilite = "installee" | "bouton" | "http" | "iphone" | "mac" | "menu" | "autre";

let invitation: Invitation | undefined;
let acceptee = false;
const ecoutes = new Set<() => void>();

/** Prévient les cartes affichées que quelque chose a changé. */
function prevenir() {
  for (const ecoute of ecoutes) ecoute();
}

// Hors du navigateur, à la compilation, il n'y a pas de fenêtre.
if (typeof window !== "undefined") {
  window.addEventListener("beforeinstallprompt", (evenement) => {
    // Sinon, Chrome montre sa propre bannière sur un téléphone, au milieu du travail.
    evenement.preventDefault();
    invitation = evenement as Invitation;
    prevenir();
  });
  window.addEventListener("appinstalled", () => {
    invitation = undefined;
    acceptee = true;
    prevenir();
  });
}

/**
 * Suit les changements, pour React.
 *
 * @param ecoute - Appelée à chaque changement.
 * @returns De quoi arrêter.
 */
function suivre(ecoute: () => void) {
  ecoutes.add(ecoute);
  return () => ecoutes.delete(ecoute);
}

/**
 * Cherche ce qui est possible sur cet appareil.
 *
 * @returns La réponse.
 */
export function regarder(): Possibilite {
  const { userAgent, maxTouchPoints } = navigator;
  const fenetre = convient("(display-mode: standalone)");
  if (acceptee || fenetre || ("standalone" in navigator && navigator.standalone === true)) {
    return "installee";
  }
  if (!window.isSecureContext) return "http";
  if (invitation) return "bouton";
  // Un iPad se présente comme un Mac, mais lui seul a un écran tactile.
  const mac = userAgent.includes("Macintosh");
  if (/iPhone|iPad|iPod/.test(userAgent) || (mac && maxTouchPoints > 1)) return "iphone";
  if (/Chrome|Chromium|Edg/.test(userAgent)) return "menu";
  return mac && userAgent.includes("Safari") ? "mac" : "autre";
}

/**
 * Dit ce qui est possible sur cet appareil.
 *
 * @returns La réponse, ou `undefined` tant que la page ne le sait pas : compilée d'avance, elle
 * ignore où elle sera ouverte.
 */
export function useInstallation(): Possibilite | undefined {
  return useSyncExternalStore(suivre, regarder, () => undefined);
}

/**
 * Ouvre la question du navigateur. À appeler quand la personne touche le bouton.
 *
 * @returns Vrai si elle a accepté.
 */
export async function installer(): Promise<boolean> {
  const demande = invitation;
  if (!demande) return false;
  await demande.prompt();
  const { outcome } = await demande.userChoice;
  // Elle ne sert qu'une fois, même refusée. Le navigateur en enverra une autre plus tard.
  invitation = undefined;
  acceptee ||= outcome === "accepted";
  prevenir();
  return outcome === "accepted";
}
