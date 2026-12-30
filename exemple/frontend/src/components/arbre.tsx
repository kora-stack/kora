"use client";

import Link from "next/link";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import type { Arbre as Etage, Branche } from "@/contrats/commun";
import { ErreurApi, lire } from "@/lib/api";
import { montrerEntier } from "@/lib/champs";
import { adresseDe } from "@/lib/recherche";
import { cn } from "@/lib/utils";

/** Étages décalés sur un téléphone : au-delà, les noms n'auraient plus de place. */
const DECALES_AU_TELEPHONE = 4;
/** La même chose, sur un écran large. */
const DECALES = 10;

/** Nom de l'étage du haut, parmi ceux qui sont ouverts. Les autres portent l'identifiant de leur élément. */
const HAUT = "haut";
/** Nom de l'élément dont la personne est partie voir la fiche. */
const QUITTE = "quitte";

/**
 * Lit les étages qui étaient ouverts quand la personne a quitté l'arbre.
 *
 * L'historique du navigateur les garde, avec cette page seulement : « Retour » les rouvre, et le menu
 * mène à un arbre neuf. Des identifiants, jamais un nom.
 *
 * @returns Nombre de pages lues de chaque étage ouvert.
 */
function lireLesOuverts(): Record<string, number> {
  if (typeof history === "undefined") return {};
  return (history.state as { arbre?: Record<string, number> } | null)?.arbre ?? {};
}

/**
 * Retient qu'un étage est ouvert, ou qu'il ne l'est plus.
 *
 * @param etage - L'identifiant de son élément, ou HAUT.
 * @param pages - Nombre de pages lues. Absent, l'étage est refermé.
 */
function retenir(etage: string, pages?: number) {
  const ouverts = Object.entries(lireLesOuverts()).filter(([cle]) => cle !== etage);
  const arbre = Object.fromEntries(pages === undefined ? ouverts : [...ouverts, [etage, pages]]);
  // Le reste est au routeur de Next : sans lui, « Retour » rechargerait toute l'application.
  history.replaceState({ ...(history.state as object | null), arbre }, "");
}

/**
 * Mène de la liste d'un module à son arbre, et de l'arbre à la liste.
 *
 * @param props - Propriétés du choix.
 * @param props.page - Adresse de la page du module, comme « /salaries/ ».
 * @param props.vue - Ce qui est à l'écran.
 * @returns Les deux liens. Celui de la page ouverte est marqué.
 * @example
 * ```tsx
 * <ListeOuArbre page="/salaries/" vue="arbre" />
 * ```
 */
export function ListeOuArbre({ page, vue }: { page: string; vue: "liste" | "arbre" }) {
  const vues = [
    ["liste", "Liste", page],
    ["arbre", "Arbre", `${page}arbre/`],
  ] as const;
  return (
    <nav aria-label="Affichage" className="flex gap-1 self-start rounded-lg border p-1 text-sm">
      {vues.map(([cle, nom, adresse]) => (
        <Link
          key={cle}
          href={adresse}
          aria-current={cle === vue ? "page" : undefined}
          className={cn(
            "rounded-md px-3 py-1.5",
            cle === vue ? "bg-accent font-medium" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {nom}
        </Link>
      ))}
    </nav>
  );
}

/**
 * Montre qui dépend de qui dans un module relié à lui-même, comme des salariés et leur responsable.
 *
 * D'abord ceux du haut. Une flèche ouvre ce qui dépend d'un élément, et seul cet étage est alors
 * demandé : une grande entreprise ne se charge jamais d'un coup. Le nom mène à la fiche, dans la
 * liste. Une personne n'y voit que ce que la liste lui montre : un élément dont le dessus lui est
 * caché est en haut. À placer sous `Connecte`.
 *
 * @param props - Propriétés de l'arbre.
 * @param props.api - Adresse du module dans l'API, comme « /api/salaries ». Elle a pour cela
 * `GET api/arbre`.
 * @param props.page - Adresse de la page du module, où mène chaque nom.
 * @param props.titre - Nom du module, pour un lecteur d'écran.
 * @param props.vide - Phrase montrée tant que rien n'a été ajouté.
 * @returns L'arbre.
 * @example
 * ```tsx
 * <Arbre api="/api/salaries" page="/salaries/" titre="Salariés" vide="Aucun salarié." />
 * ```
 */
export function Arbre({
  api,
  page,
  titre,
  vide,
}: {
  api: string;
  page: string;
  titre: string;
  vide: string;
}) {
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        Une flèche ouvre ce qui dépend d&apos;un élément. Son nom mène à sa fiche.
      </p>
      <UnEtage api={api} page={page} nom={`Arbre : ${titre}`} vide={vide} niveau={0} />
    </div>
  );
}

/**
 * Un étage : ceux du haut, ou ceux qui dépendent d'un même élément.
 *
 * @param props - Propriétés de l'étage.
 * @param props.api - Adresse du module dans l'API.
 * @param props.page - Adresse de la page du module.
 * @param props.sous - L'élément ouvert. Absent, l'étage du haut.
 * @param props.nom - Nom de l'étage, pour un lecteur d'écran.
 * @param props.vide - Phrase montrée si l'étage n'a rien.
 * @param props.niveau - Nombre d'étages au-dessus.
 * @param props.quandLu - Reçoit le nombre d'éléments de l'étage, à chaque lecture.
 * @returns L'étage, lu quand il s'affiche.
 */
function UnEtage({
  api,
  page,
  sous,
  nom,
  vide,
  niveau,
  quandLu,
}: {
  api: string;
  page: string;
  sous?: string;
  nom: string;
  vide: string;
  niveau: number;
  quandLu?: (total: number) => void;
}) {
  const { secours } = usePersonne();
  // Nombre de pages lues. Celles d'avant restent à l'écran.
  const [numero, setNumero] = useState(() => lireLesOuverts()[sous ?? HAUT] ?? 1);
  const [branches, setBranches] = useState<Branche[]>([]);
  const [derniere, setDerniere] = useState<{ numero: number; total: number; pages: number }>();
  const [panne, setPanne] = useState<string>();
  const [essais, setEssais] = useState(0);
  const liste = useRef<HTMLUListElement>(null);
  const suite = useRef<HTMLButtonElement>(null);
  // Dernière page jointe à ce qui est à l'écran.
  const jointe = useRef(0);
  // Vrai si le curseur était sur le bouton à l'arrivée de la suite, et ceux qui étaient déjà là.
  const aSuivre = useRef(false);
  const avant = useRef(new Set<string>());

  useEffect(() => {
    const abandon = new AbortController();
    /**
     * Demande une page de l'étage.
     *
     * @param page - Son numéro.
     * @returns La page.
     */
    async function demander(page: number) {
      const demande = new URLSearchParams({ page: String(page) });
      if (sous) demande.set("sous", sous);
      return lire<Etage>(`${api}/arbre?${demande.toString()}`, abandon.signal);
    }
    /** Lit ce qui manque, et le joint à ce qui est à l'écran. */
    async function completer() {
      // Un élément supprimé depuis avance tous les suivants d'une place : le premier de cette page est
      // passé dans celle d'avant, relue pour cela. En revenant d'une fiche, toutes sont à lire.
      const premiere = jointe.current > 0 && jointe.current < numero ? jointe.current : 1;
      const voulues = Array.from({ length: numero - premiere + 1 }, (_, rang) => premiere + rang);
      try {
        const lues = await Promise.all(voulues.map(demander));
        if (abandon.signal.aborted) return;
        const total = lues.at(-1)?.total ?? 0;
        aSuivre.current = suite.current !== null && document.activeElement === suite.current;
        jointe.current = numero;
        setPanne(undefined);
        setDerniere({ numero, total, pages: lues.at(-1)?.pages ?? 0 });
        // Un élément ajouté depuis les recule : le même revient dans deux pages, et ne compte qu'une fois.
        setBranches((celles) => [
          ...new Map(
            [...(premiere === 1 ? [] : celles), ...lues.flatMap((lue) => lue.elements)].map(
              (une) => [une.id, une],
            ),
          ).values(),
        ]);
        quandLu?.(total);
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (!abandon.signal.aborted) setPanne(refus.message);
      }
    }
    void completer();
    return () => {
      abandon.abort();
    };
    // « secours » : l'étage revient seul avec la base.
  }, [api, sous, numero, essais, secours, quandLu]);

  // Avant l'affichage : le bouton part avec la dernière page, et le curseur ne reste pas nulle part.
  useLayoutEffect(() => {
    if (aSuivre.current) {
      aSuivre.current = false;
      // Rien de neuf, et plus de bouton : le dernier élément, plutôt que nulle part.
      const suivant =
        liste.current?.children[branches.findIndex((une) => !avant.current.has(une.id))] ??
        (suite.current ? undefined : liste.current?.lastElementChild);
      suivant?.querySelector("a")?.focus();
    }
    avant.current = new Set(branches.map((une) => une.id));
  }, [branches]);

  const enLecture = derniere?.numero !== numero && !panne;
  const reste = derniere !== undefined && derniere.numero < derniere.pages;

  return (
    <>
      <p role="status" className="text-sm text-muted-foreground empty:hidden">
        {enLecture && "Chargement…"}
        {derniere?.total === 0 && branches.length === 0 && vide}
      </p>
      {branches.length > 0 && (
        <ul
          ref={liste}
          aria-label={nom}
          className={niveau === 0 ? "flex flex-col rounded-xl border bg-card p-2" : "flex flex-col"}
        >
          {branches.map((une) => (
            <UneBranche key={une.id} api={api} page={page} branche={une} niveau={niveau} />
          ))}
        </ul>
      )}
      {panne && (
        <Alerte genre="erreur" className="my-2">
          {panne}
        </Alerte>
      )}
      {/* Un seul bouton, qui reste pendant la lecture : le curseur du clavier ne se perd pas. */}
      {(panne !== undefined || reste) && (
        <Button
          ref={suite}
          variant="outline"
          size="sm"
          className="my-1 self-start"
          aria-disabled={enLecture}
          onClick={() => {
            if (enLecture) return;
            if (panne) {
              setEssais(essais + 1);
              return;
            }
            retenir(sous ?? HAUT, numero + 1);
            setNumero(numero + 1);
          }}
        >
          {panne || !derniere
            ? "Réessayer"
            : `Voir la suite (${montrerEntier(branches.length)} sur ${montrerEntier(derniere.total)})`}
        </Button>
      )}
    </>
  );
}

/**
 * Un élément de l'arbre, avec de quoi ouvrir ce qui en dépend.
 *
 * @param props - Propriétés de l'élément.
 * @param props.api - Adresse du module dans l'API.
 * @param props.page - Adresse de la page du module.
 * @param props.branche - L'élément.
 * @param props.niveau - Nombre d'étages au-dessus de lui.
 * @returns Sa ligne, et l'étage qu'il ouvre.
 */
function UneBranche({
  api,
  page,
  branche: { id, nom, dependants },
  niveau,
}: {
  api: string;
  page: string;
  branche: Branche;
  niveau: number;
}) {
  const [ouverte, setOuverte] = useState(() => dependants > 0 && id in lireLesOuverts());
  // Lu avec l'étage, il est plus récent que celui de la ligne.
  const [lu, setLu] = useState<number>();
  const combien = lu ?? dependants;
  const lien = useRef<HTMLAnchorElement>(null);

  // Avant l'affichage, pour la même raison qu'au-dessus : la page n'apparaît pas sans son curseur.
  useLayoutEffect(() => {
    // De retour de sa fiche : la page redescend jusqu'à lui, sauf si la personne est déjà ailleurs.
    if (!(`${QUITTE} ${id}` in lireLesOuverts())) return;
    retenir(`${QUITTE} ${id}`);
    if (document.activeElement === document.body) lien.current?.focus();
  }, [id]);

  const dessous = `Dépendent de « ${nom} »`;
  return (
    <li className="min-w-0">
      <div className="flex min-h-9 items-center gap-1">
        {combien > 0 || ouverte ? (
          <button
            type="button"
            aria-expanded={ouverte}
            aria-label={`Ce qui dépend de « ${nom} »`}
            className="flex size-9 shrink-0 items-center justify-center rounded-md hover:bg-accent"
            onClick={() => {
              retenir(id, ouverte ? undefined : 1);
              setOuverte(!ouverte);
            }}
          >
            <svg
              aria-hidden
              viewBox="0 0 16 16"
              className={cn(
                "size-4 transition-transform motion-reduce:transition-none",
                ouverte && "rotate-90",
              )}
              fill="none"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="m6 3.5 4.5 4.5L6 12.5" />
            </svg>
          </button>
        ) : (
          <span className="size-9 shrink-0" />
        )}
        <Link
          ref={lien}
          href={adresseDe(page, id)}
          onClick={() => {
            retenir(`${QUITTE} ${id}`, 1);
          }}
          className="min-w-0 py-1.5 wrap-anywhere underline-offset-4 hover:underline"
        >
          {nom}
        </Link>
        {combien > 0 && (
          <span className="ms-auto shrink-0 ps-2 pe-1 text-sm text-muted-foreground tabular-nums">
            {montrerEntier(combien)}
            <span className="max-sm:sr-only"> en {combien > 1 ? "dépendent" : "dépend"}</span>
          </span>
        )}
      </div>
      {ouverte && (
        <div
          className={cn(
            "flex flex-col",
            niveau < DECALES_AU_TELEPHONE && "ms-4 border-s ps-1",
            niveau >= DECALES_AU_TELEPHONE && niveau < DECALES && "sm:ms-4 sm:border-s sm:ps-1",
          )}
        >
          {/* Sans décalage, plus rien ne dirait à l'œil de qui ces lignes dépendent. */}
          {niveau >= DECALES_AU_TELEPHONE && (
            <p
              aria-hidden
              className={cn("px-1 text-xs text-muted-foreground", niveau < DECALES && "sm:hidden")}
            >
              {dessous} :
            </p>
          )}
          <UnEtage
            api={api}
            page={page}
            sous={id}
            nom={dessous}
            vide="Plus rien n'en dépend."
            niveau={niveau + 1}
            quandLu={setLu}
          />
        </div>
      )}
    </li>
  );
}
