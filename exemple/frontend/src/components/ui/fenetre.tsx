"use client";

import { type ReactNode, useId, useLayoutEffect, useRef } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { useGeste } from "@/components/ui/geste";
import { cn } from "@/lib/utils";

/**
 * Fenêtre au-dessus de la page, ouverte tant qu'elle est affichée.
 *
 * Le navigateur y garde le clavier et le lecteur d'écran, la ferme avec la touche
 * Échap, et rend ensuite sa place à qui l'a ouverte. Le premier élément où l'on peut
 * agir reçoit le curseur : mettez le moins risqué d'abord.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.titre - Titre, lu à l'ouverture.
 * @param props.large - Vrai pour un long formulaire : la fenêtre s'élargit sur un ordinateur.
 * @param props.fermer - Appelée par la touche Échap. Elle doit retirer la fenêtre.
 * @param props.children - Le contenu.
 * @returns La fenêtre.
 * @example
 * ```tsx
 * {ouverte && (
 *   <Fenetre titre="Nouveau client" fermer={() => setOuverte(false)}>
 *     …
 *   </Fenetre>
 * )}
 * ```
 */
export function Fenetre({
  titre,
  large = false,
  fermer,
  children,
}: {
  titre: string;
  large?: boolean;
  fermer: () => void;
  children: ReactNode;
}) {
  const id = useId();
  const fenetre = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const element = fenetre.current;
    element?.showModal();
    // Avant de quitter la page : retirée encore ouverte, elle ne rendrait pas le curseur.
    return () => element?.close();
  }, []);

  return (
    <dialog
      ref={fenetre}
      aria-labelledby={id}
      className={cn(
        "m-auto w-[calc(100%-2rem)] rounded-xl border bg-card p-5 text-card-foreground backdrop:bg-black/50",
        large ? "max-w-2xl" : "max-w-md",
      )}
      onCancel={(evenement) => {
        // Le choix d'un fichier, dans la fenêtre, le dit aussi quand on le ferme sans rien prendre.
        if (evenement.target !== evenement.currentTarget) return;
        // La touche Échap. Le navigateur fermerait la fenêtre, puis ne le dirait qu'un
        // instant après : une fenêtre rouverte entre les deux serait refermée.
        evenement.preventDefault();
        fermer();
      }}
      onClose={(evenement) => {
        // En développement, React ferme puis rouvre aussitôt : ce n'est pas la personne.
        if (evenement.currentTarget.open) return;
        // Échap deux fois de suite : le navigateur ferme sans demander. La page peut vouloir garder
        // la fenêtre, pour une question ; si elle la retire, elle la referme aussi.
        evenement.currentTarget.showModal();
        fermer();
      }}
    >
      <div className="flex flex-col gap-4">
        <h2 id={id} className="font-semibold wrap-anywhere">
          {titre}
        </h2>
        {children}
      </div>
    </dialog>
  );
}

/**
 * Fenêtre qui demande d'accord avant un geste difficile à rattraper.
 *
 * Le curseur part de « Annuler » : une touche Entrée de trop ne fait rien.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.titre - La question, avec le nom de ce qui va changer.
 * @param props.children - Ce qui va se passer.
 * @param props.bouton - Le geste, par un verbe : « Supprimer », jamais « OK ».
 * @param props.confirmer - Fait le geste, puis retire la fenêtre ou en ouvre une autre.
 * Son `ErreurApi` s'affiche dans celle-ci.
 * @param props.fermer - Retire la fenêtre si l'on renonce.
 * @returns La fenêtre.
 * @example
 * ```tsx
 * {aSupprimer && (
 *   <Confirmation
 *     titre={`Supprimer la facture ${aSupprimer.numero} ?`}
 *     bouton="Supprimer"
 *     confirmer={async () => {
 *       await envoyer("DELETE", `/api/factures/${aSupprimer.id}`);
 *       setASupprimer(undefined);
 *     }}
 *     fermer={() => setASupprimer(undefined)}
 *   >
 *     Elle ne pourra pas être retrouvée.
 *   </Confirmation>
 * )}
 * ```
 */
export function Confirmation({
  titre,
  children,
  bouton,
  confirmer,
  fermer,
}: {
  titre: string;
  children: ReactNode;
  bouton: string;
  confirmer: () => Promise<void>;
  fermer: () => void;
}) {
  const { faire, erreur, occupe } = useGeste();
  return (
    <Fenetre titre={titre} fermer={fermer}>
      <div className="text-sm">{children}</div>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" onClick={fermer}>
          Annuler
        </Button>
        <Button
          aria-disabled={occupe}
          onClick={() => {
            faire(confirmer);
          }}
        >
          {bouton}
        </Button>
      </div>
    </Fenetre>
  );
}
