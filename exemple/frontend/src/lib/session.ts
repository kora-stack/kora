/** Ce que les pages font de la réponse de « /api/session ». */
import type { SessionCourante } from "@/contrats/comptes";
import { aller, COMPTE, CONNEXION } from "@/lib/navigation";

/**
 * Mène à la page où continuer, une fois le mot de passe accepté.
 *
 * @param session - Réponse de l'API, qui dit ce qui manque encore.
 * @param retour - Page demandée au départ, rendue par `retourSur`.
 */
export function continuer(session: SessionCourante, retour = "/") {
  const suites: Record<SessionCourante["manque"], string> = {
    rien: retour,
    protection: COMPTE,
    code: CONNEXION,
    connexion: CONNEXION,
  };
  aller(suites[session.manque]);
}

const NAVIGATEURS = [
  ["Edg", "Edge"],
  ["OPR", "Opera"],
  ["Firefox", "Firefox"],
  ["FxiOS", "Firefox"],
  ["Chrome", "Chrome"],
  ["CriOS", "Chrome"],
  ["Safari", "Safari"],
] as const;

const SYSTEMES = [
  ["Windows", "Windows"],
  ["Android", "Android"],
  ["iPhone", "iPhone"],
  ["iPad", "iPad"],
  ["Mac OS", "Mac"],
  ["Linux", "Linux"],
] as const;

/**
 * Nomme un navigateur d'après ce qu'il annonce.
 *
 * @param annonce - En-tête « User-Agent » gardé par l'API.
 * @returns Un nom court, comme « Firefox sur Windows ». C'est une aide à la lecture :
 * un navigateur peut annoncer ce qu'il veut.
 */
export function nommerNavigateur(annonce: string): string {
  // L'ordre compte : Edge et Opera se disent aussi Chrome, et Chrome se dit Safari.
  const navigateur = NAVIGATEURS.find(([marque]) => annonce.includes(marque))?.[1];
  const systeme = SYSTEMES.find(([marque]) => annonce.includes(marque))?.[1];
  return `${navigateur ?? "Navigateur inconnu"}${systeme ? ` sur ${systeme}` : ""}`;
}
