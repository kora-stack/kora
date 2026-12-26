"use client";

import Link from "next/link";
import { type ReactNode, type Ref, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Champ } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { Suivi } from "@/contrats/commun";
import { ErreurApi, lire } from "@/lib/api";
import { montrerEntier, montrerSuivi } from "@/lib/champs";
import { JOURNAL } from "@/lib/navigation";
import { cn } from "@/lib/utils";

/** Temps laissé pour finir de taper avant de chercher, en millisecondes. */
const ATTENTE = 250;

/** Une page de la liste, telle que l'API d'un module la rend. */
interface Page<Element> {
  total: number;
  pages: number;
  elements: Element[];
}

/** Page affichée, avec ce qui avait été demandé : la personne a pu taper autre chose depuis. */
interface Lue<Element> extends Page<Element> {
  recherche: string;
  numero: number;
  lecture: number;
}

/**
 * Liste d'un module, lue page par page, avec sa recherche.
 *
 * Elle dit le chargement, les pannes et le nombre d'éléments, et revient seule quand la
 * base arrêtée repart. À placer sous `Connecte`.
 *
 * @typeParam Element - Ce que la liste contient, d'après le contrat.
 * @param props - Propriétés de la liste.
 * @param props.adresse - Route de l'API, qui rend `total`, `pages` et `elements`.
 * @param props.titre - Nom de la liste, pour un lecteur d'écran.
 * @param props.vide - Phrase montrée tant que rien n'a été ajouté.
 * @param props.recherche - Libellé de la recherche. Absent : la liste n'en a pas.
 * @param props.actions - Boutons placés au-dessus de la liste.
 * @param props.fait - Ce qui vient d'être fait, annoncé avec le nombre d'éléments.
 * @param props.lectures - Nombre à changer pour relire la liste.
 * @param props.etat - Reçoit la phrase qui dit ce que la liste contient, pour y placer le
 * curseur. {@link useFenetres} donne ces trois dernières propriétés.
 * @param props.children - Reçoit un élément et rend sa ligne : {@link Ligne}, ou tout autre
 * `<li>`, avec sa `key`.
 * @returns La liste.
 * @example
 * ```tsx
 * <Liste<Facture> adresse="/api/factures" titre="Factures" vide="Aucune facture." lectures={0}>
 *   {(facture) => <Ligne key={facture.id} nom={facture.numero} details={[]} />}
 * </Liste>
 * ```
 */
// eslint-disable-next-line @typescript-eslint/no-unnecessary-type-parameters -- le type vient du contrat, comme pour « lire »
export function Liste<Element>({
  adresse,
  titre,
  vide,
  recherche: libelle,
  actions,
  fait,
  lectures,
  etat,
  children,
}: {
  adresse: string;
  titre: string;
  vide: string;
  recherche?: string;
  actions?: ReactNode;
  fait?: string | undefined;
  lectures: number;
  etat?: Ref<HTMLParagraphElement>;
  children: (element: Element) => ReactNode;
}) {
  const { secours } = usePersonne();
  const [recherche, setRecherche] = useState("");
  const [page, setPage] = useState(1);
  const [lue, setLue] = useState<Lue<Element>>();
  const [panne, setPanne] = useState<string>();
  const [essais, setEssais] = useState(0);
  // Lecture dont l'annonce n'a plus lieu d'être : la personne est passée à une recherche.
  const [tue, setTue] = useState<number>();

  useEffect(() => {
    const abandon = new AbortController();
    /** Demande la page. Si elle s'est vidée depuis, passe à la dernière qui reste. */
    async function chercher() {
      const demande = new URLSearchParams({ page: String(page) });
      if (recherche) demande.set("recherche", recherche);
      try {
        const rendue = await lire<Page<Element>>(
          `${adresse}?${demande.toString()}`,
          abandon.signal,
        );
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        if (page > 1 && page > rendue.pages) setPage(Math.max(1, rendue.pages));
        else setLue({ ...rendue, recherche, numero: page, lecture: lectures });
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        // Une autre demande a pris la place de celle-ci.
        if (!abandon.signal.aborted) setPanne(refus.message);
      }
    }
    const attente = setTimeout(() => void chercher(), recherche ? ATTENTE : 0);
    return () => {
      clearTimeout(attente);
      abandon.abort();
    };
    // « secours » : la liste revient seule avec la base.
  }, [adresse, recherche, page, lectures, essais, secours]);

  /**
   * Dit ce que la liste contient.
   *
   * @param affichee - La page affichée.
   * @returns La phrase, ou rien tant qu'une liste vide est relue : un élément vient peut-être
   *   d'y être ajouté.
   */
  function compter(affichee: Lue<Element>): string {
    const { total } = affichee;
    if (total > 0) return `${montrerEntier(total)} élément${total > 1 ? "s" : ""}`;
    if (affichee.lecture !== lectures) return "";
    return affichee.recherche ? "Rien ne correspond à cette recherche." : vide;
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        {libelle && (
          <div className="min-w-0 flex-1 basis-56">
            <Champ
              nom="recherche"
              libelle={libelle}
              type="search"
              autoComplete="off"
              maxLength={200}
              value={recherche}
              onChange={(evenement) => {
                setRecherche(evenement.target.value);
                setPage(1);
                setTue(lectures);
              }}
            />
          </div>
        )}
        {actions}
      </div>
      <p
        ref={etat}
        tabIndex={-1}
        role="status"
        className="text-sm text-muted-foreground outline-none"
      >
        {fait && tue !== lectures && `${fait} `}
        {lue && compter(lue)}
        {!lue && !panne && "Chargement…"}
      </p>
      {panne && (
        <div className="flex flex-col items-start gap-3">
          <Alerte genre="erreur">{panne}</Alerte>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setEssais(essais + 1);
            }}
          >
            Réessayer
          </Button>
        </div>
      )}
      {lue && lue.elements.length > 0 && (
        <ul
          aria-label={`Liste : ${titre}`}
          className="flex flex-col divide-y rounded-xl border bg-card"
        >
          {lue.elements.map(children)}
        </ul>
      )}
      {lue && lue.pages > 1 && (
        <nav aria-label="Pages de la liste" className="flex items-center justify-between gap-3">
          <Button
            variant="outline"
            size="sm"
            // « disabled » ferait perdre sa place à qui navigue au clavier.
            aria-disabled={page === 1}
            onClick={() => {
              if (page > 1) setPage(page - 1);
            }}
          >
            Précédente
          </Button>
          <span className="text-sm text-muted-foreground">
            Page {montrerEntier(lue.numero)} sur {montrerEntier(lue.pages)}
          </span>
          <Button
            variant="outline"
            size="sm"
            aria-disabled={page >= lue.pages}
            onClick={() => {
              if (page < lue.pages) setPage(page + 1);
            }}
          >
            Suivante
          </Button>
        </nav>
      )}
    </div>
  );
}

/** Fenêtre ouverte au-dessus d'une liste. */
export type Ouverte<Element> =
  { genre: "saisie"; element?: Element } | { genre: "suppression"; element: Element };

/**
 * Suit la fenêtre ouverte au-dessus d'une {@link Liste}, une seule à la fois.
 *
 * Une réponse de l'API peut arriver après que la personne a ouvert une autre fenêtre : elle
 * ne remplace ni ne ferme alors celle qui est à l'écran, où quelque chose est peut-être
 * saisi.
 *
 * @typeParam Element - Ce que la liste contient.
 * @returns `ouverte`, la fenêtre à montrer ; `ouvrir`, sans effet s'il y en a déjà une ;
 * `fermer`, qui relit la liste et annonce ce qui a été fait ; `retirer`, qui fait de même
 * après une suppression ; `liste`, à donner à {@link Liste}.
 * @example
 * ```tsx
 * const { ouverte, ouvrir, fermer, liste } = useFenetres<Facture>();
 * return (
 *   <>
 *     <Liste<Facture> adresse="/api/factures" {...liste}>…</Liste>
 *     {ouverte?.genre === "saisie" && <FenetreDeSaisie element={ouverte.element} fermer={fermer} />}
 *   </>
 * );
 * ```
 */
export function useFenetres<Element>() {
  const [ouverte, setOuverte] = useState<Ouverte<Element>>();
  const [fait, setFait] = useState<string>();
  // Changer ce nombre relit la liste.
  const [lectures, setLectures] = useState(0);
  const etat = useRef<HTMLParagraphElement>(null);

  /**
   * Ouvre une fenêtre, s'il n'y en a pas.
   *
   * @param demandee - La fenêtre.
   */
  function ouvrir(demandee: Ouverte<Element>) {
    setFait(undefined);
    setOuverte((actuelle) => actuelle ?? demandee);
  }

  /**
   * Retire la fenêtre affichée quand cette fonction a été donnée, et relit la liste :
   * quelqu'un d'autre a pu la changer entre-temps.
   *
   * @param annonce - Ce qui vient d'être fait. Absent si la personne a renoncé.
   */
  function fermer(annonce?: string) {
    setOuverte((actuelle) => (actuelle === ouverte ? undefined : actuelle));
    setFait(annonce);
    setLectures((nombre) => nombre + 1);
  }

  /**
   * Comme `fermer`, quand la ligne part avec le bouton qui a ouvert la fenêtre : le
   * curseur va sur l'annonce, au lieu de se perdre.
   *
   * @param annonce - Ce qui vient d'être fait.
   */
  function retirer(annonce: string) {
    // Fermée tout de suite : ouverte, la fenêtre garderait le curseur pour elle.
    flushSync(() => {
      fermer(annonce);
    });
    etat.current?.focus();
  }

  return { ouverte, ouvrir, fermer, retirer, liste: { fait, lectures, etat } };
}

/** Ce qu'une {@link Ligne} montre d'un élément. */
export interface Description {
  /**
   * Son identifiant. Qui a le droit « journal.lire » reçoit alors un lien vers son histoire.
   */
  id?: string;
  /** Ce qui nomme l'élément. */
  nom: string;
  /**
   * Ses autres champs : le libellé, puis la valeur prête à lire. Une valeur null n'est pas
   * montrée. « long » pour un texte de plusieurs lignes : il vient après les autres, et seul son
   * début se voit.
   */
  details: (readonly [libelle: string, valeur: string | null, taille?: "long"])[];
  /** Qui l'a ajouté, changé ou supprimé, d'après la base. Absent : la ligne n'en dit rien. */
  suivi?: Suivi;
  /** Vrai pour « une facture » : « Ajoutée par… ». */
  feminin?: boolean;
}

/**
 * Ligne d'une {@link Liste} : le nom d'un élément, ses autres champs et ses boutons.
 *
 * @param props - Propriétés de la ligne.
 * @param props.id - Son identifiant, pour le lien « Histoire ». La ligne est alors sous `Connecte`.
 * @param props.nom - Ce qui nomme l'élément.
 * @param props.details - Ses autres champs : voir {@link Description}.
 * @param props.suivi - Qui l'a ajouté, changé ou supprimé, d'après la base.
 * @param props.feminin - Vrai pour « une facture » : « Ajoutée par… ».
 * @param props.note - Phrase ajoutée en petit, sous les champs.
 * @param props.modifier - Ouvre l'élément pour le changer. Absent : pas de bouton, pour
 * qui n'en a pas le droit. Son `ErreurApi` s'affiche sur la ligne.
 * @param props.supprimer - Demande à le supprimer. Absent : pas de bouton.
 * @param props.remettre - Le sort de la corbeille. Absent : pas de bouton. Son `ErreurApi`
 * s'affiche sur la ligne.
 * @returns La ligne.
 * @example
 * ```tsx
 * <Ligne nom={facture.numero} details={[["Montant", montrerArgent(facture.montant)]]} />
 * ```
 */
export function Ligne({
  id,
  nom,
  details,
  suivi,
  feminin,
  note,
  modifier,
  supprimer,
  remettre,
}: Description & {
  note?: string;
  modifier?: (() => Promise<void>) | undefined;
  supprimer?: (() => void) | undefined;
  remettre?: () => Promise<void>;
}) {
  const { faire, erreur, occupe } = useGeste();
  const changements = suivi && montrerSuivi(suivi, feminin);
  return (
    <li className="flex flex-col gap-3 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 basis-56 flex-col gap-1">
          <span className="font-medium wrap-anywhere">{nom}</span>
          <dl className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground">
            {details.map(
              ([libelle, valeur, taille]) =>
                valeur !== null &&
                (taille === "long" ? (
                  <TexteLong key={libelle} libelle={libelle} texte={valeur} />
                ) : (
                  // À la suite, comme une phrase : un libellé long passe à la ligne sur un téléphone.
                  <div key={libelle} className="min-w-0 wrap-anywhere">
                    <dt className="inline">{libelle} :</dt>{" "}
                    <dd className="inline text-foreground">{valeur}</dd>
                  </div>
                )),
            )}
          </dl>
          {changements && (
            <p className="text-xs wrap-anywhere text-muted-foreground">{changements}</p>
          )}
          {note && <p className="text-xs wrap-anywhere text-muted-foreground">{note}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {modifier && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`Modifier ${nom}`}
              aria-disabled={occupe}
              onClick={() => {
                faire(modifier);
              }}
            >
              Modifier
            </Button>
          )}
          {supprimer && (
            <Button variant="outline" size="sm" aria-label={`Supprimer ${nom}`} onClick={supprimer}>
              Supprimer
            </Button>
          )}
          {remettre && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`Remettre ${nom}`}
              aria-disabled={occupe}
              onClick={() => {
                faire(remettre);
              }}
            >
              Remettre
            </Button>
          )}
          {id && <Histoire id={id} nom={nom} />}
        </div>
      </div>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </li>
  );
}

/**
 * Lien vers ce que le journal d'audit sait d'un élément, pour qui a le droit de le lire.
 *
 * @param props - Propriétés du lien.
 * @param props.id - Identifiant de l'élément.
 * @param props.nom - Ce qui le nomme.
 * @returns Le lien, ou rien.
 */
function Histoire({ id, nom }: { id: string; nom: string }) {
  if (!usePersonne().peut("journal.lire")) return null;
  return (
    <Link
      href={`${JOURNAL}?fiche=${encodeURIComponent(id)}`}
      aria-label={`Histoire de ${nom}`}
      className="py-1.5 text-sm underline underline-offset-4"
    >
      Histoire
    </Link>
  );
}

/** Au-delà, un texte ne tient pas en trois lignes sur un téléphone. */
const APERCU = 120;

/**
 * Texte de plusieurs lignes dans une {@link Ligne} : son début, puis tout si la personne le demande.
 *
 * @param props - Propriétés du texte.
 * @param props.libelle - Nom du champ.
 * @param props.texte - Le texte.
 * @returns Le texte.
 */
function TexteLong({ libelle, texte }: { libelle: string; texte: string }) {
  const [ouvert, setOuvert] = useState(false);
  const depasse = texte.length > APERCU || texte.split("\n").length > 3;
  return (
    // « order-last » : au milieu des autres, il les séparerait.
    <div className="order-last min-w-0 basis-full wrap-anywhere">
      <dt>{libelle} :</dt>
      <dd
        className={cn("whitespace-pre-wrap text-foreground", depasse && !ouvert && "line-clamp-3")}
      >
        {texte}
      </dd>
      {depasse && (
        <dd>
          <button
            type="button"
            className="py-1 underline underline-offset-4"
            aria-expanded={ouvert}
            aria-label={`${ouvert ? "Réduire" : "Lire la suite"} : ${libelle}`}
            onClick={() => {
              setOuvert(!ouvert);
            }}
          >
            {ouvert ? "Réduire" : "Lire la suite"}
          </button>
        </dd>
      )}
    </div>
  );
}
