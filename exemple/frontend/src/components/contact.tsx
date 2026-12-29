import type { ReactNode } from "react";

import { adresseDAppel, adresseDEcriture, lireEmail, lireTelephone, lireWeb } from "@/lib/contacts";

/**
 * Lien vers un contact. Ce que la saisie n'accepterait pas reste un simple texte : « Effacé » ne
 * s'appelle pas, et une adresse arrivée dans la base par un autre chemin pourrait lancer du code.
 *
 * @param props - Propriétés du lien.
 * @param props.valeur - Ce que l'API a rendu, et ce que l'écran montre.
 * @param props.lire - La règle de la saisie, qui rend `null` pour ce qui ne convient pas.
 * @param props.adresse - Ce qui s'ouvre.
 * @param props.ailleurs - Vrai pour l'ouvrir dans un nouvel onglet.
 * @returns Le lien, ou le texte seul.
 */
function Contact({
  valeur,
  lire,
  adresse,
  ailleurs = false,
}: {
  valeur: string;
  lire: (texte: string) => string | null;
  adresse: string;
  ailleurs?: boolean;
}): ReactNode {
  if (lire(valeur) !== valeur) return valeur;
  return (
    // Un lien long passe à la ligne plutôt que d'élargir la page.
    // « noopener » : la page ouverte ne peut pas remplacer celle-ci. « noreferrer » : elle
    // n'apprend pas l'adresse de l'application.
    <a
      href={adresse}
      className="underline underline-offset-4 wrap-anywhere"
      {...(ailleurs && { target: "_blank", rel: "noopener noreferrer" })}
    >
      {valeur}
    </a>
  );
}

/**
 * Numéro de téléphone : on le touche pour appeler.
 *
 * @param props - Propriétés du lien.
 * @param props.numero - Le numéro rendu par l'API.
 * @returns Le lien.
 * @example
 * ```tsx
 * {client.telephone && <LienTelephone numero={client.telephone} />}
 * ```
 */
export function LienTelephone({ numero }: { numero: string }) {
  return <Contact valeur={numero} lire={lireTelephone} adresse={adresseDAppel(numero)} />;
}

/**
 * Adresse e-mail : on la touche pour écrire.
 *
 * @param props - Propriétés du lien.
 * @param props.email - L'adresse rendue par l'API.
 * @returns Le lien.
 */
export function LienEmail({ email }: { email: string }) {
  return <Contact valeur={email} lire={lireEmail} adresse={adresseDEcriture(email)} />;
}

/**
 * Adresse d'une page web : on la touche pour l'ouvrir dans un nouvel onglet.
 *
 * @param props - Propriétés du lien.
 * @param props.lien - L'adresse rendue par l'API.
 * @returns Le lien.
 */
export function LienWeb({ lien }: { lien: string }) {
  return <Contact valeur={lien} lire={lireWeb} adresse={lien} ailleurs />;
}
