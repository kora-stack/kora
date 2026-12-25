import { Alerte } from "@/components/ui/alerte";

/** Millisecondes entre deux questions à l'API pendant une panne, pour voir la base revenir. */
export const RELECTURE = 15_000;

/**
 * Dit que la base de données est arrêtée, et ce que cela change pour la personne.
 *
 * `Connecte` l'affiche et le retire lui-même : une page n'a rien à faire.
 *
 * @returns Le bandeau.
 */
export function BandeauDeSecours() {
  return (
    // « alert » : un lecteur d'écran le lit dès qu'il paraît, une seule fois.
    <Alerte role="alert">
      La base de données est arrêtée. Votre session reste ouverte, mais rien ne peut être
      enregistré. Tout reprendra seul.
    </Alerte>
  );
}
