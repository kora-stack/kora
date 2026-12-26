"use client";

import Link from "next/link";

import { usePersonne } from "@/components/connecte";
import { type Description, Ligne, Liste, useFenetres } from "@/components/liste";
import { envoyer } from "@/lib/api";

/**
 * Corbeille d'un module : ce qui a été supprimé, avec de quoi le remettre.
 *
 * PostgreSQL efface pour de bon ce qui y est depuis trop longtemps : chaque ligne dit quand. À
 * placer sous `Connecte`, pour qui a le droit de supprimer. L'API demande le même droit.
 *
 * @typeParam Element - Ce que la liste du module contient, d'après le contrat.
 * @param props - Propriétés de la corbeille.
 * @param props.api - Adresse du module dans l'API, comme « /api/factures ».
 * @param props.titre - Nom du module.
 * @param props.retour - Adresse de la page du module.
 * @param props.droit - Droit de supprimer, comme « factures.supprimer ». Un rôle peut le limiter :
 * ce que la personne ne peut pas remettre n'a alors pas de bouton.
 * @param props.decrire - Dit comment montrer un élément, comme dans la liste du module.
 * @returns La liste de ce qui peut revenir.
 * @example
 * ```tsx
 * <Corbeille<Facture>
 *   api="/api/factures"
 *   titre="Factures"
 *   retour="/factures/"
 *   droit="factures.supprimer"
 *   decrire={(facture) => ({ nom: facture.numero, details: [], suivi: facture.suivi })}
 * />
 * ```
 */
// eslint-disable-next-line @typescript-eslint/no-unnecessary-type-parameters -- le type vient du contrat, comme pour « lire »
export function Corbeille<Element extends { id: string }>({
  api,
  titre,
  retour,
  droit,
  decrire,
}: {
  api: string;
  titre: string;
  retour: string;
  droit?: string;
  decrire: (element: Element) => Description;
}) {
  const { peut } = usePersonne();
  const { retirer, liste } = useFenetres<Element>();
  return (
    <>
      <p className="text-sm text-muted-foreground">
        Ce qui a été supprimé attend ici, puis s&apos;efface pour de bon.{" "}
        <Link href={retour} className="text-foreground underline underline-offset-4">
          Retour à la liste
        </Link>
      </p>
      <Liste<Element>
        adresse={`${api}/corbeille`}
        titre={`Corbeille, ${titre}`}
        vide="La corbeille est vide."
        {...liste}
      >
        {(element) => {
          const description = decrire(element);
          return (
            <Ligne
              key={element.id}
              {...description}
              remettre={
                !droit || peut(droit, description.suivi)
                  ? async () => {
                      await envoyer("POST", `${api}/corbeille/${element.id}`);
                      retirer("C'est remis dans la liste.");
                    }
                  : undefined
              }
            />
          );
        }}
      </Liste>
    </>
  );
}
