"use client";

import { ChampLien } from "@/components/lien";
import type { PersonneAChoisir } from "@/contrats/personnes_a_choisir";

/**
 * Champ d'un `Formulaire` qui désigne une personne de l'application, comme le mécanicien chargé
 * d'une voiture.
 *
 * On tape quelques lettres de son nom, et on la choisit dans la liste. Un compte désactivé n'y est
 * plus. `lireSaisie` le lit avec le genre « lien ». À placer sous `Connecte`, dans une page qui
 * ajoute ou modifie : l'API ne donne ces noms à personne d'autre.
 *
 * @param props - Propriétés du champ.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ.
 * @param props.valeur - La personne désignée au départ : son compte et son nom.
 * @param props.required - Vrai si le champ ne peut pas rester vide.
 * @returns Le champ.
 * @example
 * ```tsx
 * <ChampPersonne
 *   nom="mecanicien"
 *   libelle="Mécanicien"
 *   valeur={voiture && [voiture.mecanicien, voiture.noms.mecanicien]}
 *   required
 * />
 * ```
 */
export function ChampPersonne({
  nom,
  libelle,
  aide,
  valeur,
  required = false,
}: {
  nom: string;
  libelle: string;
  aide?: string;
  valeur?: readonly [id: string | null, nom: string | null] | undefined;
  required?: boolean;
}) {
  return (
    <ChampLien<PersonneAChoisir>
      nom={nom}
      libelle={libelle}
      aide={aide}
      adresse="/api/personnes-a-choisir"
      titre="Personnes"
      nommer={(personne) => personne.nom}
      preciser={(personne) => personne.precision}
      valeur={valeur}
      required={required}
    />
  );
}
