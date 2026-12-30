"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Blocages } from "@/components/validation/blocages";
import { ComparaisonDuCircuit, EtapesProposees } from "@/components/validation/proposition";
import { Remplacants } from "@/components/validation/remplacants";
import { FenetreDeReglage } from "@/components/validation/reglage";
import { EtapesDuCircuit } from "@/components/validation/resume";
import { VersionsDuCircuit } from "@/components/validation/versions";
import type {
  CircuitDuModule,
  CircuitPropose,
  Circuits as Reglables,
  Decideur,
} from "@/contrats/validation";
import { ErreurApi, lire } from "@/lib/api";

/** Fenêtre ouverte : le réglage d'un circuit, avec ses règles de départ, ses versions, ou ce que l'application propose. */
type Ouverte =
  | {
      genre: "reglage";
      circuit: CircuitDuModule;
      depart: Pick<CircuitDuModule, "tranches" | "noms">;
    }
  | { genre: "versions"; circuit: CircuitDuModule }
  | { genre: "comparaison"; circuit: CircuitDuModule; propose: CircuitPropose };

/**
 * Les circuits que la personne peut régler, un par module.
 *
 * À placer sous `Connecte` et `Preuve`.
 *
 * @returns La liste, et la fenêtre ouverte.
 */
export function Circuits() {
  const { secours } = usePersonne();
  const [lus, setLus] = useState<Reglables>();
  const [panne, setPanne] = useState<string>();
  const [fait, setFait] = useState<string>();
  const [ouverte, setOuverte] = useState<Ouverte>();
  const roles = useRef<Decideur[]>([]);

  const relire = useCallback(async () => {
    try {
      const rendus = await lire<Reglables>("/api/validation/circuits");
      roles.current = rendus.roles;
      setPanne(undefined);
      setLus(rendus);
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setPanne(refus.message);
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- après la réponse seulement
    void relire();
    // « secours » : la liste revient seule avec la base.
  }, [relire, secours]);

  /**
   * Retire la fenêtre, et relit les circuits : un collègue a pu en changer un.
   *
   * @param annonce - Ce qui vient d'être fait. Absent si la personne a renoncé.
   */
  function fermer(annonce?: string) {
    setOuverte(undefined);
    setFait(annonce);
    void relire();
  }

  return (
    <div className="flex flex-col gap-4">
      <p role="status" className="text-sm text-muted-foreground">
        {fait ?? (lus || panne ? "Qui doit donner son accord, et jusqu'à combien." : "Chargement…")}
      </p>
      {lus && lus.circuits.length > 0 && <Blocages apres={lus} demandes />}
      {panne && (
        <div className="flex flex-col items-start gap-3">
          <Alerte genre="erreur">{panne}</Alerte>
          <Button variant="outline" size="sm" onClick={() => void relire()}>
            Réessayer
          </Button>
        </div>
      )}
      {lus && lus.circuits.length === 0 && (
        <Alerte>
          Vous n&apos;avez le droit de régler aucun circuit. Si vous en avez besoin, demandez à un
          administrateur.
        </Alerte>
      )}
      {lus && lus.circuits.length > 0 && (
        <ul aria-label="Circuits" className="flex flex-col divide-y rounded-xl border bg-card">
          {lus.circuits.map((circuit) => (
            <li
              key={circuit.module}
              className="flex flex-wrap items-start justify-between gap-3 px-4 py-3 text-sm"
            >
              <div className="flex min-w-0 flex-1 basis-56 flex-col gap-1 wrap-anywhere">
                <span className="font-medium">{circuit.titre}</span>
                <EtapesDuCircuit circuit={circuit} />
                {circuit.propose && (
                  <EtapesProposees
                    titre={circuit.titre}
                    propose={circuit.propose}
                    comparer={() => {
                      setFait(undefined);
                      if (circuit.propose) {
                        setOuverte({ genre: "comparaison", circuit, propose: circuit.propose });
                      }
                    }}
                  />
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Régler ${circuit.titre}`}
                  onClick={() => {
                    setFait(undefined);
                    setOuverte({ genre: "reglage", circuit, depart: circuit });
                  }}
                >
                  Régler
                </Button>
                {circuit.version > 0 && (
                  <Button
                    variant="outline"
                    size="sm"
                    aria-label={`Versions de ${circuit.titre}`}
                    onClick={() => {
                      setFait(undefined);
                      setOuverte({ genre: "versions", circuit });
                    }}
                  >
                    Versions
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      <Remplacants autres />
      {ouverte?.genre === "reglage" && lus && (
        <FenetreDeReglage
          circuit={ouverte.circuit}
          depart={ouverte.depart}
          roles={lus.roles}
          fermer={fermer}
        />
      )}
      {ouverte?.genre === "comparaison" && (
        <ComparaisonDuCircuit
          circuit={ouverte.circuit}
          propose={ouverte.propose}
          reprendre={() => {
            setOuverte({ genre: "reglage", circuit: ouverte.circuit, depart: ouverte.propose });
          }}
          fermer={() => {
            fermer();
          }}
        />
      )}
      {ouverte?.genre === "versions" && (
        <VersionsDuCircuit
          circuit={ouverte.circuit}
          repartir={(depart, version) => {
            // La version que la personne vient de lire : un collègue a pu en enregistrer une depuis.
            setOuverte({ genre: "reglage", circuit: { ...ouverte.circuit, version }, depart });
          }}
          fermer={fermer}
        />
      )}
    </div>
  );
}
