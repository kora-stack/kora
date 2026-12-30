"use client";

import {
  type ReactNode,
  useContext,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/components/ui/button";
import { Retrouve, useGarde, useOubli, useRefus } from "@/components/ui/formulaire";
import { ecrireLignes, lireLignes } from "@/lib/lignes";
import { cn } from "@/lib/utils";

/** Lignes qu'un élément peut avoir, comme dans le contrat des modules. */
const MAXIMUM = 100;

/** Une ligne affichée. */
interface Affichee<Ligne> {
  /** La distingue des autres dans la page : une ligne neuve n'a pas encore d'identifiant. */
  cle: string;
  /** Son identifiant, si elle est déjà enregistrée. */
  id: string;
  /** Ce qui est enregistré. Absent pour une ligne neuve. */
  depart: Ligne | undefined;
}

/** Numéro de la prochaine ligne affichée. */
let suivante = 0;

/**
 * Prépare des lignes à afficher.
 *
 * @param ids - Leurs identifiants, dans l'ordre. Vide pour une ligne neuve.
 * @param enregistrees - Les lignes de l'élément.
 * @returns Les lignes.
 */
function afficher<Ligne extends { id: string }>(
  ids: readonly string[],
  enregistrees: readonly Ligne[],
): Affichee<Ligne>[] {
  return ids.map((id) => ({
    cle: `ligne-${String((suivante += 1))}`,
    id,
    depart: id === "" ? undefined : enregistrees.find((ligne) => ligne.id === id),
  }));
}

/**
 * Champ d'un `Formulaire` où se saisissent les lignes d'un élément, comme les billets d'une
 * réservation. « Ajouter » en ouvre une vide, et chacune se retire d'un bouton.
 *
 * Rien ne part avant « Enregistrer » : l'élément et ses lignes s'enregistrent ensemble, ou pas du
 * tout. `lireSaisie` lit ce champ avec `lignes({ … })`.
 *
 * @typeParam Ligne - Une ligne enregistrée, d'après le contrat.
 * @param props - Propriétés du champ.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Titre au-dessus des lignes, comme « Billets ».
 * @param props.une - Nomme une ligne avec son article, comme « un billet ».
 * @param props.valeur - Les lignes déjà enregistrées.
 * @param props.children - Rend les champs d'une ligne. Reçoit le début de leur nom, à finir par
 * « .place », et la ligne enregistrée, ou `undefined` si elle est neuve.
 * @param props.compact - Montre les lignes l'une sous l'autre, sans cadre ni libellé : pour des
 * lignes d'un seul champ, comme les acteurs d'un film. Un lecteur d'écran lit toujours le libellé.
 * @returns Le champ.
 * @example
 * ```tsx
 * <ChampLignes<Billet> nom="billets" libelle="Billets" une="un billet" valeur={element?.billets}>
 *   {(place, billet) => (
 *     <Champ nom={`${place}.place`} libelle="Place" defaultValue={billet?.place} required />
 *   )}
 * </ChampLignes>
 * ```
 */
export function ChampLignes<Ligne extends { id: string }>({
  nom,
  libelle,
  une,
  valeur = [],
  children,
  compact = false,
}: {
  nom: string;
  libelle: string;
  une: string;
  compact?: boolean;
  valeur?: readonly Ligne[] | undefined;
  children: (place: string, ligne: Ligne | undefined) => ReactNode;
}) {
  const id = useId();
  const refus = useRefus(nom);
  const garder = useGarde();
  const oublier = useOubli();
  const depart = ecrireLignes(valeur.map((ligne) => ligne.id));
  // Un brouillon peut avoir plus ou moins de lignes : elles doivent être là avant que le
  // formulaire n'y remette ce qui avait été tapé.
  const retrouvees = useContext(Retrouve)?.find(([champ]) => champ === nom)?.[1];
  const [affichees, setAffichees] = useState(() =>
    afficher(lireLignes(retrouvees ?? depart), valeur),
  );
  const [annonce, setAnnonce] = useState("");
  const garde = useRef<HTMLInputElement>(null);
  const liste = useRef<HTMLDivElement>(null);
  const bouton = useRef<HTMLButtonElement>(null);
  // Où mettre le curseur une fois les lignes affichées.
  const curseur = useRef<"neuve" | "bouton">(undefined);
  const nomSeul = une.replace(/^une? /, "");
  const titre = nomSeul.charAt(0).toUpperCase() + nomSeul.slice(1);
  const plein = affichees.length >= MAXIMUM;

  /** Garde la saisie et place le curseur, après un ajout ou un retrait. */
  const suivre = useEffectEvent(() => {
    if (curseur.current === undefined) return;
    if (curseur.current === "bouton") bouton.current?.focus();
    else {
      liste.current
        ?.querySelector<HTMLElement>(
          ":scope > :last-child :is(input:not([hidden], [type=hidden]), select, textarea)",
        )
        ?.focus();
    }
    curseur.current = undefined;
    if (garde.current) garde.current.value = ecrireLignes(affichees.map((ligne) => ligne.id));
    garder();
  });
  // Avant l'affichage : un envoi juste après le clic partirait sinon avec les lignes d'avant.
  useLayoutEffect(() => {
    suivre();
  }, [affichees]);

  /** Remet les lignes enregistrées. */
  const repartir = useEffectEvent(() => {
    setAffichees(afficher(lireLignes(depart), valeur));
    setAnnonce("");
  });
  // Avant l'affichage : cliqué aussitôt, « Repartir de zéro » ne rendrait sinon que les champs.
  useLayoutEffect(() => {
    const formulaire = garde.current?.form;
    /** Attend que le formulaire ait remis ses champs : l'événement passe avant. */
    const attendre = () => {
      setTimeout(repartir);
    };
    formulaire?.addEventListener("reset", attendre);
    return () => {
      formulaire?.removeEventListener("reset", attendre);
    };
  }, []);

  /** Ouvre une ligne vide, à la fin. */
  function ajouter() {
    if (plein) return;
    curseur.current = "neuve";
    setAffichees([...affichees, ...afficher([""], valeur)]);
    setAnnonce("");
  }

  /**
   * Retire une ligne.
   *
   * @param cle - Laquelle.
   * @param rang - Son numéro à l'écran.
   */
  function retirer(cle: string, rang: number) {
    curseur.current = "bouton";
    // Un refus porte le numéro d'une ligne : il se montrerait sous la suivante.
    oublier();
    setAffichees(affichees.filter((ligne) => ligne.cle !== cle));
    setAnnonce(
      `${titre} ${String(rang)} : retiré${une.startsWith("une ") ? "e" : ""} de la liste.`,
    );
  }

  return (
    <fieldset className="flex min-w-0 flex-col gap-2" aria-describedby={refus && `${id}-refus`}>
      <legend className="mb-2 text-sm font-medium wrap-anywhere">{libelle}</legend>
      {/* « hidden » et non type="hidden" : un brouillon garde ainsi quelles lignes il y avait. */}
      <input ref={garde} name={nom} type="text" hidden defaultValue={depart} />
      <div ref={liste} className="flex flex-col gap-2 empty:hidden">
        {affichees.map(({ cle, depart: ligne }, rang) => (
          <fieldset
            key={cle}
            className={cn(
              "flex min-w-0 gap-3",
              // Côte à côte, le bouton reste en haut : un refus s'écrit sous le champ.
              compact ? "items-start [&_label]:sr-only" : "flex-col rounded-md border p-3",
            )}
          >
            <legend className={compact ? "sr-only" : "px-1 text-sm text-muted-foreground"}>
              {titre} {rang + 1}
            </legend>
            <div className={compact ? "min-w-0 flex-1" : "grid gap-3 sm:grid-cols-2"}>
              {children(`${nom}.${String(rang)}`, ligne)}
            </div>
            <Button
              variant="outline"
              size={compact ? "default" : "sm"}
              className="self-start"
              aria-label={`Retirer ${nomSeul} ${String(rang + 1)}`}
              onClick={() => {
                retirer(cle, rang + 1);
              }}
            >
              Retirer
            </Button>
          </fieldset>
        ))}
      </div>
      <Button
        ref={bouton}
        variant="outline"
        className="h-auto min-h-9 self-start whitespace-normal"
        aria-disabled={plein}
        aria-invalid={refus !== undefined}
        onClick={ajouter}
      >
        Ajouter {une}
      </Button>
      {plein && <p className="text-sm text-muted-foreground">{MAXIMUM} au plus.</p>}
      {refus && (
        <p id={`${id}-refus`} className="text-sm text-destructive">
          {refus.message}
        </p>
      )}
      {/* Toujours dans la page : un lecteur d'écran ne lit que ce qui y change. */}
      <p role="status" className="sr-only">
        {annonce}
      </p>
    </fieldset>
  );
}
