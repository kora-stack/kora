"use client";

import { useState } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ } from "@/components/ui/formulaire";
import type { LienAEnvoyer as Lien } from "@/contrats/utilisateurs";
import { NOM_PROJET } from "@/projet";

const enDate = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });

/**
 * Fenêtre qui montre un lien, une seule fois, à la personne qui l'a créé.
 *
 * Elle dit s'il part aussi par e-mail. Dans les deux cas, il reste là à copier ou à partager : un
 * message se perd, et tout le monde ne lit pas les siens.
 *
 * @param props - Propriétés du composant.
 * @param props.lien - Lien rendu par l'API.
 * @param props.fermer - Retire la fenêtre, et le lien avec elle.
 * @returns La fenêtre.
 */
export function LienAEnvoyer({ lien, fermer }: { lien: Lien; fermer: () => void }) {
  const [copie, setCopie] = useState<string>();
  const adresse = location.origin + lien.chemin;
  const message = `Bonjour, voici votre lien pour choisir votre mot de passe sur ${NOM_PROJET}. Il sert une fois, pendant 24 heures : ${adresse}`;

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
        {lien.envoye
          ? "Ce lien part aussi par e-mail à cette personne. Si le message n'arrive pas, envoyez-le vous-même, à elle seule : il lui permet"
          : "Envoyez ce lien à cette personne, et à elle seule : il lui permet"}{" "}
        de choisir son mot de passe. Il sert une fois, jusqu&apos;au{" "}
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
        <a
          href={`https://wa.me/?text=${encodeURIComponent(message)}`}
          target="_blank"
          rel="noreferrer"
          className={buttonVariants({ variant: "outline" })}
        >
          Envoyer par WhatsApp
        </a>
        <Button variant="outline" onClick={fermer}>
          Fermer
        </Button>
      </div>
    </Fenetre>
  );
}
