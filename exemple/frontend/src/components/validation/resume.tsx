import type { CircuitDuModule, Decideur, Tranche } from "@/contrats/validation";
import { nommerLaTranche, raconterLEtape } from "@/lib/validation";

/**
 * Toutes les étapes d'un circuit, écrites en phrases : qui décide, et à quelles conditions.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit, qui nomme ses choix et ses documents.
 * @param props.tranches - Ses parties : celles d'aujourd'hui, d'une version, ou d'une proposition.
 * @param props.noms - Noms des rôles et des personnes qu'elles citent.
 * @returns Une liste par partie.
 */
export function EtapesRacontees({
  circuit,
  tranches,
  noms,
}: {
  circuit: Pick<CircuitDuModule, "choix" | "somme" | "documents">;
  tranches: readonly Tranche[];
  noms: readonly Decideur[];
}) {
  return tranches.map((tranche, place) => (
    <div key={place}>
      <p>{nommerLaTranche(circuit, tranches, place)}</p>
      <ol className="list-decimal pl-5">
        {tranche.etapes.map((etape, numero) => (
          <li key={numero}>{raconterLEtape(etape, noms, circuit.documents)}</li>
        ))}
      </ol>
    </div>
  ));
}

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
