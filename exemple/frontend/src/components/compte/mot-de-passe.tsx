"use client";

import { useState } from "react";

import { NouveauMotDePasse } from "@/components/activation";
import { usePreuve } from "@/components/compte/preuve";
import { usePersonne } from "@/components/connecte";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Formulaire } from "@/components/ui/formulaire";
import { envoyer } from "@/lib/api";

/**
 * Carte où l'on change son mot de passe.
 *
 * @param props - Propriétés du composant.
 * @param props.change - Appelée une fois le mot de passe changé : les autres sessions
 * viennent d'être fermées.
 * @returns La carte.
 */
export function MotDePasse({ change }: { change: () => void }) {
  const { compte } = usePersonne();
  const avecPreuve = usePreuve();
  // Le nombre de changements vide aussi le champ, en refaisant le formulaire.
  const [changements, setChangements] = useState(0);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Mot de passe</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <Formulaire
          key={changements}
          bouton="Changer le mot de passe"
          envoyer={async ({ mot_de_passe }) => {
            await avecPreuve(() => envoyer("PUT", "/api/compte/mot-de-passe", { mot_de_passe }));
            setChangements(changements + 1);
            change();
          }}
        >
          {/* Dit au gestionnaire de mots de passe quel compte mettre à jour. */}
          <input type="email" autoComplete="username" defaultValue={compte.email} readOnly hidden />
          <NouveauMotDePasse />
        </Formulaire>
        <p role="status" className="empty:hidden">
          {changements > 0 &&
            "Mot de passe changé. Vos autres navigateurs sont déconnectés ; vos clés d'accès restent."}
        </p>
      </CardContent>
    </Card>
  );
}
