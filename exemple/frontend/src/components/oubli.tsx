"use client";

import { type ReactNode, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useLecture } from "@/components/validation/lecture";
import type { Oubli } from "@/contrats/comptes";
import { envoyer } from "@/lib/api";

/**
 * « Mot de passe oublié ? » : demande un lien par e-mail, ou dit à qui le demander si l'application
 * n'envoie pas d'e-mails.
 *
 * La réponse ne dit jamais si l'adresse a un compte : un inconnu apprendrait qui travaille ici.
 *
 * @param props - Propriétés du composant.
 * @param props.email - Adresse déjà saisie sur la page de connexion, ou un texte vide.
 * @param props.revenir - Revient à la connexion.
 * @returns Le formulaire, ou ce qu'il faut faire à la place.
 */
export function MotDePasseOublie({ email, revenir }: { email: string; revenir: () => void }) {
  const { lue, panne } = useLecture<Oubli>("/api/liens/oubli");
  const [demandee, setDemandee] = useState<string>();
  return (
    <>
      <h2 className="font-semibold">Mot de passe oublié</h2>
      {panne && <Alerte genre="erreur">{panne}</Alerte>}
      {lue?.par_courriel === false && (
        <Suite>
          <p>
            Demandez un nouveau lien à votre administrateur. Vous y choisirez un autre mot de passe.
          </p>
        </Suite>
      )}
      {lue?.par_courriel && demandee === undefined && (
        <>
          <p>Vous recevrez un lien par e-mail. Vous y choisirez un autre mot de passe.</p>
          <Formulaire
            bouton="Recevoir le lien"
            envoyer={async (saisie) => {
              await envoyer("POST", "/api/liens/oubli", { email: saisie.email });
              setDemandee(saisie.email);
            }}
          >
            <Champ
              nom="email"
              libelle="Adresse e-mail"
              type="email"
              autoComplete="username"
              defaultValue={email}
              autoFocus
              required
            />
          </Formulaire>
        </>
      )}
      {demandee !== undefined && (
        <Suite>
          <p className="wrap-break-word">
            Si <strong>{demandee}</strong> a un compte ici, un e-mail y arrive dans quelques
            minutes. Son lien sert une fois, pendant 24 heures.
          </p>
          <p className="text-muted-foreground">
            Rien ? Regardez dans les messages indésirables, puis demandez un lien à votre
            administrateur.
          </p>
        </Suite>
      )}
      <div>
        <Button variant="outline" size="sm" onClick={revenir}>
          Revenir à la connexion
        </Button>
      </div>
    </>
  );
}

/**
 * Texte qui remplace le bouton qu'on vient d'employer. Le curseur y vient : un lecteur d'écran le lit
 * alors, au lieu de repartir du haut de la page.
 *
 * @param props - Propriétés du composant.
 * @param props.children - Le texte.
 * @returns Le texte.
 */
function Suite({ children }: { children: ReactNode }) {
  return (
    <div tabIndex={-1} ref={prendreLeCurseur} className="flex flex-col gap-2 outline-none">
      {children}
    </div>
  );
}

/**
 * Donne le curseur à un cadre, à son apparition seulement.
 *
 * @param cadre - Le cadre, ou null quand il disparaît.
 */
function prendreLeCurseur(cadre: HTMLDivElement | null) {
  cadre?.focus();
}
