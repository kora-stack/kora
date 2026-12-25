"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ } from "@/components/ui/formulaire";
import type { LienAEnvoyer as Lien } from "@/contrats/utilisateurs";

const enDate = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });

/**
 * Fenêtre qui montre un lien, une seule fois, à la personne qui doit l'envoyer.
 *
 * @param props - Propriétés du composant.
 * @param props.lien - Lien rendu par l'API.
 * @param props.fermer - Retire la fenêtre, et le lien avec elle.
 * @returns La fenêtre.
 */
export function LienAEnvoyer({ lien, fermer }: { lien: Lien; fermer: () => void }) {
  const [copie, setCopie] = useState<string>();
  const adresse = location.origin + lien.chemin;

  /** Met le lien dans le presse-papiers. */
  async function copier() {
    try {
      await navigator.clipboard.writeText(adresse);
      setCopie("Lien copié.");
    } catch {
      setCopie("Le navigateur a refusé la copie : sélectionnez le lien et copiez-le.");
    }
  }

  return (
    <Fenetre titre={`Lien pour ${lien.email}`} fermer={fermer}>
      <p className="text-sm">
        Envoyez ce lien à cette personne, et à elle seule : il lui permet de choisir son mot de
        passe. Il sert une fois, jusqu&apos;au{" "}
        <time dateTime={lien.expire_le}>{enDate.format(new Date(lien.expire_le))}</time>.
      </p>
      <Champ
        nom="lien"
        libelle="Lien à envoyer"
        aide="Il ne sera plus montré. S'il se perd, refaites-en un."
        value={adresse}
        readOnly
        onFocus={(evenement) => {
          evenement.currentTarget.select();
        }}
      />
      <p role="status" className="text-sm empty:hidden">
        {copie}
      </p>
      <div className="flex flex-wrap justify-end gap-2">
        {/* Sans HTTPS, le navigateur interdit de copier à la place de la personne. */}
        {window.isSecureContext && <Button onClick={() => void copier()}>Copier le lien</Button>}
        <Button variant="outline" onClick={fermer}>
          Fermer
        </Button>
      </div>
    </Fenetre>
  );
}
