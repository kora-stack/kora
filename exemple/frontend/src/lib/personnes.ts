/**
 * Façon de nommer une personne, la même dans toutes les pages.
 *
 * Une personne invitée n'a pas de nom tant qu'elle n'est pas venue : ce qui l'identifie le remplace.
 * Le serveur suit la même règle, avec « Compte.appellation » (app/comptes/modeles.py).
 */

/** Ce qu'il faut savoir d'une personne pour la nommer. Les contrats qui montrent un compte le donnent. */
export interface PersonneANommer {
  /** Son nom, vide tant qu'elle ne l'a pas donné. */
  nom: string;
  /** Son adresse e-mail : c'est ce qui l'identifie. */
  email: string;
}

/**
 * Nomme une personne. À employer partout où un nom se montre, au lieu de lire `nom`, qui peut être
 * vide.
 *
 * @param personne - La personne, telle que l'API la donne.
 * @returns Son nom, sinon ce qui l'identifie. Jamais vide.
 * @example
 * ```tsx
 * <Confirmation titre={`Désactiver ${nomDe(personne)} ?`} … />
 * ```
 */
export function nomDe({ nom, email }: PersonneANommer): string {
  return nom || email;
}

/**
 * Donne de quoi distinguer deux personnes du même nom, à écrire en plus petit sous {@link nomDe}.
 *
 * @param personne - La personne, telle que l'API la donne.
 * @returns Ce qui l'identifie, ou un texte vide si `nomDe` le montre déjà.
 * @example
 * ```tsx
 * <ChampLien<Personne> nommer={nomDe} preciser={sousLeNom} … />
 * ```
 */
export function sousLeNom({ nom, email }: PersonneANommer): string {
  return nom && email;
}
