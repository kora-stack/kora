"use client";

import { useSyncExternalStore } from "react";

import { Alerte } from "@/components/ui/alerte";

/**
 * Dit si les échanges avec le serveur peuvent être lus en route.
 *
 * @returns Vrai en HTTP, sauf sur la machine elle-même, où rien ne passe par le réseau.
 */
function nonChiffre(): boolean {
  return !window.isSecureContext;
}

/**
 * Prévient, là où l'on donne un mot de passe, que la page n'est pas chiffrée.
 *
 * C'est le cas d'une application installée sans domaine.
 *
 * @returns L'avertissement, ou rien si la page est chiffrée.
 */
export function AvertissementHttp() {
  // La page compilée ne sait pas d'où elle sera servie : seul le navigateur le dit.
  const visible = useSyncExternalStore(
    () => () => undefined,
    nonChiffre,
    () => false,
  );
  if (!visible) return null;
  return (
    <Alerte>
      Cette page n&apos;est pas chiffrée : quelqu&apos;un sur le même réseau pourrait lire votre mot
      de passe. Signalez-le à votre administrateur.
    </Alerte>
  );
}
