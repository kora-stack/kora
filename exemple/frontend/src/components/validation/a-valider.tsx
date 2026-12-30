"use client";

import { Liste, useFenetres } from "@/components/liste";
import { Button } from "@/components/ui/button";
import { FenetreDeLaDemande } from "@/components/validation/demande";
import type { DemandeEnAttente } from "@/contrats/validation";
import { montrerMoment } from "@/lib/champs";
import { aLaPlaceDe, montrerLaSomme, montrerLaValeur } from "@/lib/validation";

/**
 * Tout ce qui attend la décision de la personne, tous modules ensemble, le plus ancien d'abord.
 *
 * À placer sous `Connecte`.
 *
 * @returns La liste, et la fenêtre de la demande ouverte.
 */
export function AValider() {
  const { ouverte, ouvrir, fermer, retirer, liste } = useFenetres<DemandeEnAttente>();
  const demande = ouverte?.genre === "saisie" ? ouverte.element : undefined;
  return (
    <>
      <Liste<DemandeEnAttente>
        adresse="/api/validation/demandes"
        titre="Demandes à valider"
        vide="Rien n'attend votre décision."
        unite={["demande", "demandes"]}
        {...liste}
      >
        {(attendue) => (
          <li
            key={attendue.id}
            className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm"
          >
            <span className="flex min-w-0 flex-1 basis-56 flex-col gap-1 wrap-anywhere">
              <span className="font-medium">{attendue.nom}</span>
              <span>
                {attendue.titre} · {attendue.champ} : {montrerLaValeur(attendue)}
                {attendue.somme?.valeur &&
                  ` · ${attendue.somme.champ} : ${montrerLaSomme(attendue.somme) ?? ""}`}
              </span>
              <span className="text-xs text-muted-foreground">
                Étape « {attendue.etape} » · envoyée {montrerMoment(attendue.envoyee_le)} par{" "}
                {attendue.envoyee_par ?? "l'application"}
                {attendue.remplace && ` · ${aLaPlaceDe(attendue.remplace)}`}
              </span>
            </span>
            <Button
              variant="outline"
              size="sm"
              aria-label={`Examiner ${attendue.nom}`}
              onClick={() => {
                ouvrir({ genre: "saisie", element: attendue });
              }}
            >
              Examiner
            </Button>
          </li>
        )}
      </Liste>
      {demande && (
        <FenetreDeLaDemande
          id={demande.id}
          nom={demande.nom}
          fermer={(annonce) => {
            // Décidée, la demande quitte la liste avec son bouton : le curseur va sur l'annonce.
            if (annonce) retirer(annonce);
            else fermer();
          }}
        />
      )}
    </>
  );
}
