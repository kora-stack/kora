"use client";

import { useState } from "react";

import { ChampLien } from "@/components/lien";
import { Champ, Choix, Formulaire } from "@/components/ui/formulaire";
import type { CircuitDuModule, EtapeEssayee, Personne, Tranche } from "@/contrats/validation";
import { envoyer } from "@/lib/api";
import { lireSaisie } from "@/lib/champs";
import { nomDe, sousLeNom } from "@/lib/personnes";
import { enumerer, situerLeRefus } from "@/lib/validation";

/**
 * Essai d'un circuit : « une dépense de 150 000 F de Koffi passerait par qui ? ». Rien n'est
 * enregistré.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit.
 * @param props.cas - Le cas de chaque partie que le réglage montre, pour nommer celle à corriger.
 * @param props.revision - Change avec le réglage : le résultat d'un essai ne vaut que pour le sien.
 * @param props.lire - Donne les règles telles qu'elles sont à l'écran. Une `ErreurApi` s'affiche ici,
 * avec l'endroit à corriger.
 * @returns De quoi essayer, et le résultat.
 */
export function EssaiDuCircuit({
  circuit,
  cas,
  revision,
  lire,
}: {
  circuit: CircuitDuModule;
  cas: readonly unknown[];
  revision: number;
  lire: () => Tranche[];
}) {
  const [resultat, setResultat] = useState<{ pour: number; etapes: EtapeEssayee[] }>();
  const passe = resultat?.pour === revision ? resultat.etapes : undefined;
  return (
    <section
      aria-label="Essayer"
      className="flex flex-col gap-4 rounded-lg border border-dashed p-4"
      onChange={() => {
        setResultat(undefined);
      }}
    >
      <p className="text-sm">
        <span className="font-semibold">Essayer avant d&apos;enregistrer.</span> Rien n&apos;est
        gardé.
      </p>
      <Formulaire
        bouton="Essayer"
        envoyer={async (valeurs) => {
          setResultat(undefined);
          const {
            valeur,
            compte,
            montant = null,
          } = lireSaisie(valeurs, {
            valeur: circuit.choix ? "texte" : "argent",
            ...(circuit.somme !== null && { montant: "argent?" }),
            compte: "lien?",
          });
          try {
            const etapes = await envoyer<EtapeEssayee[]>(
              "POST",
              `/api/validation/circuits/${circuit.module}/essai`,
              { tranches: lire(), valeur, montant, compte },
            );
            setResultat({ pour: revision, etapes });
          } catch (refus) {
            throw situerLeRefus(refus, circuit, cas);
          }
        }}
      >
        {circuit.choix ? (
          <Choix
            nom="valeur"
            libelle={`${circuit.champ} à essayer`}
            options={circuit.choix.map(({ valeur, nom }) => [valeur, nom])}
          />
        ) : (
          <Champ
            nom="valeur"
            libelle={`${circuit.champ} à essayer`}
            inputMode="decimal"
            autoComplete="off"
            required
          />
        )}
        {circuit.somme !== null && (
          <Champ
            nom="montant"
            libelle={`${circuit.somme} à essayer`}
            aide="Vide pour un élément qui n'en a pas."
            inputMode="decimal"
            autoComplete="off"
          />
        )}
        <ChampLien<Personne>
          nom="compte"
          libelle="Saisi par (vous, si rien n'est choisi)"
          adresse="/api/validation/decideurs"
          titre="Utilisateurs"
          nommer={nomDe}
          preciser={sousLeNom}
        />
      </Formulaire>
      <div role="status" className="text-sm empty:hidden">
        {passe && (
          <ol aria-label="Étapes de l'essai" className="flex list-decimal flex-col gap-1 pl-5">
            {passe.map(({ nom, personnes, nombre }, rang) => (
              <li key={rang} className="wrap-anywhere">
                <span className="font-medium">{nom}</span> :{" "}
                {nombre > 0
                  ? enumerer(personnes, nombre)
                  : "personne. La demande resterait bloquée."}
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}
