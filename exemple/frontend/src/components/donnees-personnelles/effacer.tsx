"use client";

import { usePreuve } from "@/components/compte/preuve";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import type {
  FichePersonnelle,
  FichesEffacees,
  FichesTrouvees,
} from "@/contrats/donnees_personnelles";
import { envoyer, ErreurApi } from "@/lib/api";

/** Ce qu'il faut taper : un clic de trop ne doit pas suffire pour un geste sans retour. */
const MOT = "EFFACER";

/**
 * Nomme les champs qu'un effacement vide dans une fiche, et que la page montre.
 *
 * @param fiche - La fiche.
 * @returns Leurs noms, une fois chacun.
 */
const champsDe = ({ champs, fichiers }: FichePersonnelle) => [
  ...new Set([...champs, ...fichiers].map(({ libelle }) => libelle)),
];

/**
 * Fenêtre qui efface des fiches pour toujours, après avoir dit ce qui part et ce qui reste.
 *
 * À placer sous `Preuve`, pour qui a le droit « donnees-personnelles.effacer ».
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.fiches - Les fiches cochées.
 * @param props.trouvees - Toute la réponse de la recherche : elle dit ce qui manque.
 * @param props.fini - Reçoit ce que l'API a fait. Elle doit retirer la fenêtre.
 * @param props.fermer - Retire la fenêtre si l'on renonce.
 * @returns La fenêtre.
 */
export function EffacerDesFiches({
  fiches,
  trouvees: { reserves, suites, absents },
  fini,
  fermer,
}: {
  fiches: FichePersonnelle[];
  trouvees: FichesTrouvees;
  fini: (resultat: FichesEffacees) => void;
  fermer: () => void;
}) {
  const avecPreuve = usePreuve();
  const s = fiches.length > 1 ? "s" : "";
  const caches = reserves.filter((champ) =>
    fiches.some(({ module }) => champ.startsWith(`${module} : `)),
  );
  const ailleurs = [...new Set([...suites, ...absents])];
  return (
    <Fenetre titre={`Effacer ${String(fiches.length)} fiche${s} pour toujours ?`} fermer={fermer}>
      <div className="flex flex-col gap-3 text-sm">
        {/* Au clavier, seule une zone qui reçoit le focus défile : il faut pouvoir tout relire. */}
        <ul
          aria-label="Fiches à effacer"
          tabIndex={0}
          className="flex max-h-48 flex-col gap-1 overflow-y-auto"
        >
          {fiches.map((fiche) => {
            const vides = champsDe(fiche);
            return (
              <li key={`${fiche.source}/${fiche.id}`} className="wrap-anywhere">
                <span className="font-medium">{fiche.nom ?? "Nom réservé"}</span>, {fiche.module}
                {vides.length > 0 && (
                  <span className="text-muted-foreground"> : {vides.join(", ")}</span>
                )}
              </li>
            );
          })}
        </ul>
        <p>
          Ces champs seront vidés, ou remplacés par « Effacé » s&apos;ils sont obligatoires. Leurs
          fichiers seront supprimés, sans passer par la corbeille. Le reste de chaque fiche ne
          change pas : un montant ou une validation, par exemple.
        </p>
        {caches.length > 0 && (
          <Alerte>
            Seront vidés aussi, sans que vous puissiez les voir : {caches.join(", ")}.
          </Alerte>
        )}
        {ailleurs.length > 0 && (
          <Alerte>
            La recherche n&apos;a pas tout montré dans : {ailleurs.join(", ")}. Cette personne y a
            peut-être d&apos;autres fiches, qui resteront.
          </Alerte>
        )}
        <p className="text-muted-foreground">
          Les sauvegardes déjà faites gardent ces données jusqu&apos;à ce que d&apos;autres les
          remplacent.
        </p>
      </div>
      <Formulaire
        bouton={`Effacer ${String(fiches.length)} fiche${s}`}
        envoyer={async ({ confirmation }) => {
          if (confirmation?.trim().toUpperCase() !== MOT)
            throw new ErreurApi(`Tapez ${MOT} pour confirmer.`);
          fini(
            await avecPreuve(() =>
              envoyer<FichesEffacees>("POST", "/api/donnees-personnelles/effacement", {
                fiches: fiches.map(({ source, id }) => ({ source, id })),
              }),
            ),
          );
        }}
      >
        <Champ
          nom="confirmation"
          libelle={`Tapez ${MOT} pour confirmer`}
          autoComplete="off"
          required
        />
      </Formulaire>
      <Button variant="outline" onClick={fermer}>
        Annuler
      </Button>
    </Fenetre>
  );
}
