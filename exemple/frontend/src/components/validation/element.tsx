"use client";

import Link from "next/link";
import { useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import { ContenuDeLaDemande, DemandeADecider } from "@/components/validation/demande";
import { useLecture } from "@/components/validation/lecture";
import type { ElementDansSonCircuit } from "@/contrats/validation";
import { envoyer, ErreurApi } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";
import { CIRCUITS } from "@/lib/navigation";
import {
  DEMANDES_CHANGEES,
  ETATS,
  montrerLaSomme,
  montrerLaValeur,
  nommerLEtat,
} from "@/lib/validation";
import { MODULES } from "@/modules/registre";

/** Genre du refus d'un envoi que personne n'a dit comment valider. */
const SANS_CIRCUIT = "kora:sans-circuit";

/** Ce que montre un champ vide, quand les étapes en dépendent. */
const A_REMPLIR = "pas rempli. Il dit qui valide : remplissez-le avant l'envoi.";

/**
 * Écrit ce qui choisit les étapes d'un élément.
 *
 * @param suivi - L'élément dans son circuit.
 * @returns Le nom de chaque champ, et ce qu'il contient.
 */
function ceQuiChoisit({
  champ,
  valeur,
  choix,
  somme,
  somme_a_remplir,
}: ElementDansSonCircuit): [string, string][] {
  const lignes: [string, string][] = [
    [champ, valeur === null ? A_REMPLIR : montrerLaValeur({ valeur, choix })],
  ];
  if (somme) {
    lignes.push([somme.champ, montrerLaSomme(somme) ?? (somme_a_remplir ? A_REMPLIR : "aucun")]);
  }
  return lignes;
}

/**
 * Fenêtre qui dit où en est un élément dans son circuit, et permet de l'envoyer.
 *
 * Pour la page d'un module qui suit un circuit. Elle montre qui doit décider, tout ce qui a été
 * décidé, et les boutons permis à la personne : envoyer, valider, reprendre, rouvrir. Elle relit
 * l'élément elle-même : ce qui part est ce qu'elle montre, même si la liste est en retard.
 *
 * @param props - Propriétés du composant.
 * @param props.module - Table du module, comme « depenses ».
 * @param props.element - Identifiant de l'élément.
 * @param props.nom - Son nom, montré en titre.
 * @param props.feminin - Vrai pour « une dépense » : « Validée ».
 * @param props.fermer - Retire la fenêtre. Reçoit ce qui vient d'être fait, s'il y a lieu.
 * @returns La fenêtre.
 * @example
 * ```tsx
 * <FenetreDeValidation module="depenses" element={depense.id} nom={depense.objet} feminin fermer={fermer} />
 * ```
 */
export function FenetreDeValidation({
  module,
  element,
  nom,
  feminin = false,
  fermer,
}: {
  module: string;
  element: string;
  nom: string;
  feminin?: boolean;
  fermer: (annonce?: string) => void;
}) {
  const { faire, erreur, occupe } = useGeste();
  const { peut } = usePersonne();
  /** Vrai si l'envoi vient d'être refusé parce que personne n'a dit qui valide. */
  const [sansCircuit, setSansCircuit] = useState(false);
  const adresse = `/api/validation/elements/${module}/${element}`;
  const { lue: suivi, panne, relire } = useLecture<ElementDansSonCircuit>(adresse);

  const [derniere, ...anciennes] = suivi?.demandes ?? [];
  return (
    <Fenetre
      titre={nom}
      fermer={() => {
        fermer();
      }}
    >
      {!suivi && !panne && <p role="status">Chargement…</p>}
      {panne && <Alerte genre="erreur">{panne}</Alerte>}
      {suivi && (
        <p className="text-sm">
          <span className="font-medium">{nommerLEtat(suivi.etat, feminin)}.</span>{" "}
          {suivi.etat === "en_preparation" &&
            (suivi.peut_envoyer
              ? "Une fois l'envoi fait, rien ne se modifie plus, sauf si la demande est renvoyée, reprise ou rouverte."
              : "Seules la personne qui a fait l'ajout et celles qui ont le droit de modifier peuvent l'envoyer.")}
        </p>
      )}
      {suivi?.etat === "en_preparation" &&
        ceQuiChoisit(suivi).map(([libelle, texte]) => (
          <p key={libelle} className="text-sm wrap-anywhere">
            <span className="text-muted-foreground">{libelle} :</span> <span>{texte}</span>
          </p>
        ))}
      {suivi && suivi.manquants.length > 0 && (
        <div className="text-sm wrap-anywhere">
          <p>À joindre avant l&apos;envoi, par une personne qui peut modifier cet élément :</p>
          <ul aria-label="Documents à joindre" className="list-disc pl-5">
            {suivi.manquants.map(({ nom: document, etape }) => (
              <li key={document}>
                <span className="font-medium">{document}</span>, exigé par l&apos;étape « {etape} »
              </li>
            ))}
          </ul>
        </div>
      )}
      {derniere && suivi?.etat === "en_preparation" && (
        // Son montant peut différer de celui qui partira.
        <h3 className="text-sm font-medium">Dernière demande</h3>
      )}
      {derniere && (
        <DemandeADecider
          // Une nouvelle demande ne garde rien de la précédente.
          key={derniere.id}
          demande={derniere}
          fait={fermer}
          relire={relire}
        />
      )}
      {anciennes.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer">Demandes d&apos;avant ({anciennes.length})</summary>
          <ul className="flex flex-col divide-y">
            {anciennes.map((demande) => (
              <li
                key={demande.id}
                aria-label={`${ETATS[demande.etat]}, ${montrerMoment(demande.envoyee_le)}`}
                className="py-3"
              >
                <ContenuDeLaDemande demande={demande} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      {erreur &&
        sansCircuit &&
        (MODULES.some(({ circuit }) => circuit && peut(circuit.regler)) ? (
          <Link href={CIRCUITS} className="text-sm underline underline-offset-4">
            Dire qui valide
          </Link>
        ) : (
          <p className="text-sm">Prévenez la personne qui règle les circuits.</p>
        ))}
      {suivi?.peut_envoyer &&
        suivi.valeur !== null &&
        !suivi.somme_a_remplir &&
        suivi.manquants.length === 0 && (
          <Button
            aria-disabled={occupe}
            onClick={() => {
              faire(async () => {
                try {
                  await envoyer("POST", `${adresse}?version=${String(suivi.version)}`);
                } catch (refus) {
                  setSansCircuit(
                    refus instanceof ErreurApi && refus.probleme?.type === SANS_CIRCUIT,
                  );
                  await relire();
                  throw refus;
                } finally {
                  window.dispatchEvent(new Event(DEMANDES_CHANGEES));
                }
                fermer("Demande envoyée.");
              });
            }}
          >
            Envoyer pour validation
          </Button>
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
