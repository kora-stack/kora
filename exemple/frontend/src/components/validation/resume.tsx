import type { CircuitDuModule } from "@/contrats/validation";
import { nommerLaTranche } from "@/lib/validation";

/**
 * Résumé d'un circuit : une ligne par limite ou par choix, avec le nom de ses étapes.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit.
 * @returns Le résumé, avec les choix que personne ne valide encore.
 */
export function EtapesDuCircuit({ circuit }: { circuit: CircuitDuModule }) {
  const { tranches, choix, somme, version } = circuit;
  if (version === 0) {
    return <span>Pas encore réglé : rien ne peut être envoyé pour validation.</span>;
  }
  const oublies = (choix ?? []).filter(
    ({ valeur }) =>
      !tranches.some(
        (tranche) =>
          tranche.valeur === valeur ||
          // Réglé quand seule la somme comptait : ces limites valent pour chaque choix.
          (somme !== null && tranche.valeur === null),
      ),
  );
  return (
    <>
      <ul className="flex flex-col gap-1 text-muted-foreground">
        {tranches.map((tranche, rang) => (
          <li key={rang}>
            {nommerLaTranche(circuit, tranches, rang)} :{" "}
            <span className="text-foreground">
              {tranche.etapes.map(({ nom }) => nom).join(", puis ")}
            </span>
          </li>
        ))}
      </ul>
      {oublies.length > 0 && (
        <span>Personne ne valide encore : {oublies.map(({ nom }) => nom).join(", ")}.</span>
      )}
    </>
  );
}
