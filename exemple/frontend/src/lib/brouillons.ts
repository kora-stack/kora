/**
 * Mémoire des saisies inachevées, dans l'onglet du navigateur.
 *
 * Elle survit à une session finie, à la touche Échap et à un rechargement, et disparaît avec
 * l'onglet. Une page se sert plutôt de `useBrouillon` (src/components/brouillon.tsx).
 */

import type { MonCompte } from "@/contrats/comptes";

/** Début du nom de chaque brouillon dans la mémoire de l'onglet. */
const PREFIXE = "kora:brouillon:";

/** Une saisie inachevée. */
export interface Saisie<Element = unknown> {
  /** Compte de qui l'a tapée : personne d'autre ne la retrouve. */
  personne: string;
  /** Les champs remplis et les cases cochées, avec leur nom. */
  valeurs: [nom: string, valeur: string][];
  /** Numéro de l'envoi, s'il est déjà parti sans réponse : le répéter ne fera pas de doublon. */
  cle: string | undefined;
  /** L'élément que la personne modifiait, tel qu'elle l'avait lu. */
  element: Element | undefined;
}

/**
 * Se sert de la mémoire de l'onglet, si le navigateur le permet.
 *
 * @param geste - Ce qu'il faut y faire.
 * @returns Ce que le geste rend, ou `undefined` si la mémoire est interdite, pleine ou
 * illisible : la page marche alors sans brouillon.
 */
function avecMemoire<Resultat>(geste: (memoire: Storage) => Resultat): Resultat | undefined {
  try {
    return geste(window.sessionStorage);
  } catch (refus) {
    if (refus instanceof DOMException || refus instanceof SyntaxError) return undefined;
    throw refus;
  }
}

/**
 * Relit un brouillon.
 *
 * @typeParam Element - Ce que la personne modifiait.
 * @param nom - Nom du brouillon.
 * @param personne - Compte de la personne connectée.
 * @returns La saisie, ou `undefined` s'il n'y en a pas à elle.
 */
export function lireBrouillon<Element>(nom: string, personne: string): Saisie<Element> | undefined {
  return avecMemoire((memoire) => {
    const garde = memoire.getItem(PREFIXE + nom);
    const saisie = garde === null ? undefined : (JSON.parse(garde) as Saisie<Element>);
    return saisie?.personne === personne ? saisie : undefined;
  });
}

/**
 * Garde un brouillon, à la place du précédent.
 *
 * @param nom - Nom du brouillon.
 * @param saisie - La saisie.
 */
export function garderBrouillon(nom: string, saisie: Saisie) {
  avecMemoire((memoire) => {
    memoire.setItem(PREFIXE + nom, JSON.stringify(saisie));
  });
}

/**
 * Retire un brouillon de la mémoire, quelle que soit la personne.
 *
 * @param nom - Nom du brouillon.
 */
function retirer(nom: string) {
  avecMemoire((memoire) => {
    memoire.removeItem(PREFIXE + nom);
  });
}

/**
 * Efface le brouillon d'une personne. Celui d'une autre reste : un envoi peut finir après que la
 * suivante a commencé sa saisie.
 *
 * @param nom - Nom du brouillon.
 * @param personne - Compte de qui l'a tapé.
 */
export function effacerBrouillon(nom: string, personne: string) {
  if (lireBrouillon(nom, personne)) retirer(nom);
}

/**
 * Efface les brouillons de l'onglet, pour que la personne suivante n'y lise rien.
 *
 * Un brouillon d'avant l'alpha.4 porte l'adresse de la personne, et non son compte. S'il est à elle, il
 * est repris : son compte y remplace l'adresse, qui ne sert donc qu'une fois.
 *
 * @param saufDe - La personne connectée, dont les brouillons restent. Absente : tous s'effacent.
 */
export function effacerLesBrouillons(saufDe?: Pick<MonCompte, "id" | "email">) {
  const noms = avecMemoire((memoire) =>
    Object.keys(memoire).filter((nom) => nom.startsWith(PREFIXE)),
  );
  for (const nom of (noms ?? []).map((entier) => entier.slice(PREFIXE.length))) {
    if (saufDe && lireBrouillon(nom, saufDe.id)) continue;
    const ancien = saufDe && lireBrouillon(nom, saufDe.email);
    if (ancien) garderBrouillon(nom, { ...ancien, personne: saufDe.id });
    else retirer(nom);
  }
}
