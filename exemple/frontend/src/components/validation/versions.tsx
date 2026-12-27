"use client";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { useLecture } from "@/components/validation/lecture";
import type { CircuitDuModule, VersionDuCircuit } from "@/contrats/validation";
import { montrerMoment } from "@/lib/champs";
import { nommerLaTranche, raconterLEtape } from "@/lib/validation";

/** Nombre de versions que l'API rend au plus. */
const MONTREES = 50;

/**
 * Fenêtre des versions d'un circuit, avec de quoi repartir de l'une d'elles.
 *
 * Rien n'est remis d'un clic : la version choisie s'ouvre dans le réglage, à relire et à enregistrer.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit.
 * @param props.repartir - Ouvre le réglage avec d'anciennes règles. Reçoit aussi le numéro de la
 * dernière version montrée ici.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
export function VersionsDuCircuit({
  circuit,
  repartir,
  fermer,
}: {
  circuit: CircuitDuModule;
  repartir: (depart: Pick<CircuitDuModule, "tranches" | "noms">, version: number) => void;
  fermer: () => void;
}) {
  const { lue: versions, panne } = useLecture<VersionDuCircuit[]>(
    `/api/validation/circuits/${circuit.module}/versions`,
  );

  const derniere = versions?.[0];
  return (
    <Fenetre
      large
      titre={`Versions : ${circuit.titre}`}
      fermer={() => {
        fermer();
      }}
    >
      {!versions && !panne && <p role="status">Chargement…</p>}
      {panne && <Alerte genre="erreur">{panne}</Alerte>}
      {versions && derniere && (
        <ol aria-label="Versions" className="flex flex-col divide-y text-sm">
          {versions.map((version, rang) => (
            <li key={version.numero} className="flex flex-col gap-2 py-3 wrap-anywhere">
              <p className="font-medium">
                Version {version.numero}
                {rang === 0 && ", celle d'aujourd'hui"}
              </p>
              {version.suivi.ajoute_le && (
                <p className="text-muted-foreground">
                  Enregistrée {montrerMoment(version.suivi.ajoute_le)} par{" "}
                  {version.suivi.ajoute_par ?? "l'application"}
                </p>
              )}
              {version.tranches.map((tranche, place) => (
                <div key={place}>
                  <p>{nommerLaTranche(circuit, version.tranches, place)}</p>
                  <ol className="list-decimal pl-5">
                    {tranche.etapes.map((etape, numero) => (
                      <li key={numero}>{raconterLEtape(etape, version.noms, circuit.documents)}</li>
                    ))}
                  </ol>
                </div>
              ))}
              {rang > 0 && (
                <Button
                  variant="outline"
                  size="sm"
                  className="self-start"
                  onClick={() => {
                    repartir(version, derniere.numero);
                  }}
                >
                  Repartir de la version {version.numero}
                </Button>
              )}
            </li>
          ))}
        </ol>
      )}
      {versions?.length === MONTREES && (
        <p className="text-sm text-muted-foreground">
          Les {MONTREES} plus récentes. La page « Journal » dit qui a enregistré les autres, et
          quand.
        </p>
      )}
      <Button
        variant="outline"
        onClick={() => {
          fermer();
        }}
      >
        Fermer
      </Button>
    </Fenetre>
  );
}
