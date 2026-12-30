"use client";

import {
  type KeyboardEvent,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { usePersonne } from "@/components/connecte";
import { ASPECT, Entourage, useGarde } from "@/components/ui/formulaire";
import { ErreurApi, lire } from "@/lib/api";
import { montrerEntier } from "@/lib/champs";
import { nomDuLien } from "@/lib/liens";
import { cn } from "@/lib/utils";

/** Temps laissé pour finir de taper avant de chercher, en millisecondes. */
const ATTENTE = 250;

/** Ce que la recherche trouve : la page rendue par l'API. */
interface Trouves<Element> {
  total: number;
  elements: Element[];
}

/** La même, avec ce qui avait été cherché : la personne a pu taper autre chose depuis. */
interface Proposes<Element> extends Trouves<Element> {
  voulu: string;
}

/**
 * Champ d'un `Formulaire` qui désigne un élément d'un autre module, comme le client d'une facture,
 * ou du même, comme le responsable d'un salarié.
 *
 * La personne tape quelques lettres, et choisit dans ce que la liste de l'autre module trouve.
 * `lireSaisie` le lit avec le genre « lien ». À placer sous `Connecte`.
 *
 * @typeParam Element - Un élément de l'autre module, d'après son contrat.
 * @param props - Propriétés du champ.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ. Qui ne peut pas le changer lit pourquoi à la place.
 * @param props.adresse - Liste de l'autre module, comme « /api/clients ». Elle a une recherche.
 * @param props.droit - Droit qu'elle demande. Sans lui, le champ se lit et ne se change pas. À
 * n'omettre que si la page l'a déjà contrôlé.
 * @param props.titre - Nom de l'autre module.
 * @param props.nommer - Donne le nom d'un élément.
 * @param props.preciser - Donne de quoi distinguer deux éléments de même nom.
 * @param props.valeur - L'élément désigné au départ : son identifiant et son nom.
 * @param props.sauf - Élément à ne pas proposer : celui que la personne change, s'il en désigne un du
 * même module.
 * @param props.required - Vrai si le champ ne peut pas rester vide.
 * @param props.choisir - Reçoit chaque élément choisi, et le champ se vide pour le suivant. Pour en
 * désigner plusieurs : à la page d'en garder la liste. Le formulaire peut encore partir avec un
 * dernier choix dans le champ : lisez-le aussi. Absent : le champ garde son choix.
 * @returns Le champ.
 * @example
 * ```tsx
 * <ChampLien<Client>
 *   nom="client"
 *   libelle="Client"
 *   adresse="/api/clients"
 *   droit="clients.lire"
 *   titre="Clients"
 *   nommer={(client) => client.nom}
 *   valeur={facture && [facture.client, facture.noms.client]}
 *   required
 * />
 * ```
 */
export function ChampLien<Element extends { id: string }>({
  nom,
  libelle,
  aide,
  adresse,
  droit,
  titre,
  nommer,
  preciser,
  valeur,
  sauf,
  required = false,
  choisir: prendre,
}: {
  nom: string;
  libelle: string;
  aide?: string | undefined;
  adresse: string;
  droit?: string;
  titre: string;
  nommer: (element: Element) => string;
  preciser?: (element: Element) => string | null;
  valeur?: readonly [id: string | null, nom: string | null] | undefined;
  sauf?: string | undefined;
  required?: boolean;
  choisir?: (element: Element) => void;
}) {
  const { peut } = usePersonne();
  const permis = droit === undefined || peut(droit);
  const garder = useGarde();
  const base = useId();
  const texte = useRef<HTMLInputElement>(null);
  const choisi = useRef<HTMLInputElement>(null);
  // Ce que l'on cherche. Absent : la liste est fermée.
  const [cherche, setCherche] = useState<string>();
  const [proposes, setProposes] = useState<Proposes<Element>>();
  const [panne, setPanne] = useState<string>();
  const [actif, setActif] = useState(0);
  // Dernier choix en place : une lettre ajoutée puis retirée ne le fait pas perdre.
  const dernier = useRef<{ id: string; nom: string }>(undefined);
  // Vrai si la personne a quitté le champ avant la réponse à ce qu'elle a tapé.
  const parti = useRef(false);
  // Vrai pendant que la personne presse la souris ou l'écran, liste ouverte.
  const presse = useRef(false);

  const elements = proposes?.elements ?? [];
  const ouverte = cherche !== undefined && elements.length > 0;
  // Faux tant que la liste montre encore ce qu'une recherche d'avant a trouvé.
  const aJour = proposes !== undefined && proposes.voulu === cherche?.trim();

  /**
   * Reçoit la réponse à une recherche.
   *
   * @param rendus - Ce que l'API a trouvé.
   */
  const recevoir = useEffectEvent((rendus: Proposes<Element>) => {
    if (parti.current) {
      reconnaitre(rendus);
      fermer();
      return;
    }
    setPanne(undefined);
    setActif(0);
    setProposes(rendus);
  });

  /** Finit de quitter le champ, si le geste n'y a pas ramené le curseur. */
  const relacher = useEffectEvent(() => {
    presse.current = false;
    // Noté pour un envoi pendant le geste : la page le reçoit maintenant.
    if (prendre && choisi.current) choisi.current.value = "";
    if (document.activeElement !== texte.current) sortir();
  });

  // Avant que la liste paraisse : un clic à cet instant la fermerait, et la page bougerait sous lui.
  useLayoutEffect(() => {
    if (!ouverte) return;
    let attente: ReturnType<typeof setTimeout>;
    /** Note que le geste commence : la page ne doit pas bouger sous lui. */
    const presser = () => {
      presse.current = true;
    };
    /** Attend que le clic soit arrivé à son bouton. */
    const relever = () => {
      attente = setTimeout(relacher);
    };
    window.addEventListener("mousedown", presser, true);
    window.addEventListener("mouseup", relever, true);
    // Après un glissement, la page ne reçoit pas « mouseup ».
    window.addEventListener("dragend", relever, true);
    return () => {
      clearTimeout(attente);
      presse.current = false;
      window.removeEventListener("mousedown", presser, true);
      window.removeEventListener("mouseup", relever, true);
      window.removeEventListener("dragend", relever, true);
    };
  }, [ouverte]);

  useEffect(() => {
    if (cherche === undefined) return;
    const abandon = new AbortController();
    /**
     * Demande les éléments qui contiennent un texte.
     *
     * @param voulu - Le texte. Vide : tous.
     */
    async function chercher(voulu: string) {
      const demande = new URLSearchParams({ page: "1" });
      if (voulu) demande.set("recherche", voulu);
      try {
        const rendus = await lire<Trouves<Element>>(
          `${adresse}?${demande.toString()}`,
          abandon.signal,
        );
        if (!abandon.signal.aborted) recevoir({ ...retirer(rendus, sauf), voulu });
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (!abandon.signal.aborted) setPanne(refus.message);
      }
    }
    const attente = setTimeout(() => void chercher(cherche.trim()), cherche ? ATTENTE : 0);
    return () => {
      clearTimeout(attente);
      abandon.abort();
    };
  }, [adresse, cherche, sauf]);

  /** Ferme la liste. */
  function fermer() {
    setCherche(undefined);
    setProposes(undefined);
    setPanne(undefined);
  }

  /** Ouvre la liste, si elle est fermée. Un choix déjà fait n'empêche pas de voir les autres. */
  function ouvrir() {
    parti.current = false;
    if (!permis || cherche !== undefined) return;
    setCherche(choisi.current?.value ? "" : (texte.current?.value ?? ""));
  }

  /**
   * Écrit un élément dans le champ.
   *
   * @param element - L'élément.
   */
  function retenir(element: Element) {
    if (prendre) {
      if (texte.current) texte.current.value = "";
      prendre(element);
      return;
    }
    if (texte.current) texte.current.value = nommer(element);
    if (choisi.current) choisi.current.value = element.id;
    dernier.current = { id: element.id, nom: nommer(element) };
    garder();
  }

  /**
   * Retient un élément, et ferme la liste.
   *
   * @param element - L'élément.
   */
  function choisir(element: Element) {
    retenir(element);
    fermer();
  }

  /**
   * Prend pour un choix un nom tapé en entier, s'il est sûr qu'un seul élément le porte.
   *
   * @param rendus - Ce que la recherche a trouvé.
   */
  function reconnaitre(rendus: Proposes<Element>) {
    const tape = comparer(texte.current?.value ?? "");
    if (choisi.current?.value || !tape || tape !== comparer(rendus.voulu)) return;
    // D'autres pages : un élément du même nom y est peut-être.
    if (rendus.total > rendus.elements.length) return;
    const pareils = rendus.elements.filter((element) => comparer(nommer(element)) === tape);
    const [seul] = pareils;
    if (pareils.length !== 1 || !seul) return;
    // Donné à la page pendant le geste, il la ferait bouger sous la souris : le clic se perdrait.
    if (prendre && presse.current && choisi.current) choisi.current.value = seul.id;
    else retenir(seul);
  }

  /** Quitte le champ. Une recherche en cours finit d'abord : elle dira si le nom tapé existe. */
  function sortir() {
    if (proposes) reconnaitre(proposes);
    if (cherche === undefined || aJour || choisi.current?.value || !texte.current?.value) {
      fermer();
      return;
    }
    parti.current = true;
    setProposes(undefined);
  }

  /**
   * Parcourt la liste au clavier.
   *
   * @param evenement - La touche.
   */
  function taper(evenement: KeyboardEvent<HTMLInputElement>) {
    const pas = { ArrowDown: 1, ArrowUp: -1 }[evenement.key];
    if (pas !== undefined) {
      evenement.preventDefault();
      if (cherche === undefined) ouvrir();
      else if (elements.length > 0) setActif((actif + pas + elements.length) % elements.length);
      return;
    }
    if (cherche === undefined) return;
    const designe = elements[actif];
    if (evenement.key === "Enter" && !panne && (designe || !aJour)) {
      // Sans cela, la touche enverrait le formulaire.
      evenement.preventDefault();
      // La réponse n'est pas là : la liste montre encore autre chose que ce qui est écrit.
      if (designe && aJour) choisir(designe);
    }
    if (evenement.key === "Escape") {
      // Elle ferme la liste, pas la fenêtre où est le formulaire.
      evenement.preventDefault();
      evenement.stopPropagation();
      fermer();
    }
  }

  return (
    <Entourage
      nom={nom}
      libelle={libelle}
      aide={permis ? aide : `Vous n'avez pas le droit de voir « ${titre} ».`}
    >
      {(attaches) => (
        <>
          <input
            {...attaches}
            ref={texte}
            name={nomDuLien(nom)}
            type="text"
            role="combobox"
            aria-expanded={ouverte}
            aria-controls={`${base}-liste`}
            aria-autocomplete="list"
            aria-activedescendant={ouverte ? `${base}-${String(actif)}` : undefined}
            autoComplete="off"
            maxLength={200}
            placeholder={permis ? "Tapez quelques lettres" : undefined}
            defaultValue={valeur?.[1] ?? ""}
            readOnly={!permis}
            required={required}
            className={cn(ASPECT, "read-only:text-muted-foreground")}
            onFocus={(evenement) => {
              parti.current = false;
              const id = choisi.current?.value;
              if (id) dernier.current = { id, nom: evenement.target.value };
            }}
            onChange={(evenement) => {
              const ecrit = evenement.target.value;
              parti.current = false;
              // Ce qui avait été choisi ne correspond plus à ce qui est écrit.
              if (choisi.current) {
                choisi.current.value = ecrit === dernier.current?.nom ? dernier.current.id : "";
              }
              setCherche(ecrit);
            }}
            onClick={ouvrir}
            onKeyDown={taper}
            onBlur={() => {
              // Un nom tapé en entier compte dès maintenant : le geste peut être « Enregistrer ».
              if (presse.current) {
                if (proposes) reconnaitre(proposes);
              } else sortir();
            }}
          />
          {/* « hidden » et non type="hidden" : un brouillon garde ainsi le choix. */}
          <input ref={choisi} name={nom} type="text" hidden defaultValue={valeur?.[0] ?? ""} />
          <p role="status" className="text-sm text-muted-foreground empty:hidden">
            {panne ?? (cherche !== undefined && proposes && compter(proposes))}
          </p>
          {ouverte && (
            // Dans la page, et non par-dessus : la fenêtre du formulaire la couperait.
            <ul
              id={`${base}-liste`}
              role="listbox"
              // Sans le nom du champ : un test qui cherche ce nom trouverait deux éléments.
              aria-label="Propositions"
              // Une zone qui défile prendrait le curseur au passage de Tab, puis disparaîtrait.
              tabIndex={-1}
              // Le curseur reste dans le champ : le quitter fermerait la liste.
              onMouseDown={(evenement) => {
                evenement.preventDefault();
              }}
              className="flex max-h-60 flex-col overflow-y-auto rounded-md border bg-card p-1 text-sm"
            >
              {elements.map((element, rang) => {
                const precision = preciser?.(element);
                return (
                  <li
                    key={element.id}
                    id={`${base}-${String(rang)}`}
                    ref={(ligne) => {
                      if (rang === actif) ligne?.scrollIntoView({ block: "nearest" });
                    }}
                    role="option"
                    aria-selected={rang === actif}
                    aria-label={nommer(element)}
                    aria-describedby={precision ? `${base}-${String(rang)}-precision` : undefined}
                    className="cursor-pointer rounded-sm px-2 py-2 wrap-anywhere -outline-offset-1 outline-muted-foreground hover:bg-accent aria-selected:bg-accent aria-selected:outline"
                    onClick={() => {
                      choisir(element);
                    }}
                  >
                    {nommer(element)}
                    {precision && (
                      <span
                        id={`${base}-${String(rang)}-precision`}
                        className="block text-muted-foreground"
                      >
                        {precision}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </Entourage>
  );
}

/**
 * Prépare un nom à être comparé, comme la recherche le fait : sans regarder les majuscules.
 *
 * @param nom - Le nom.
 * @returns Le nom à comparer.
 */
function comparer(nom: string): string {
  return nom.trim().normalize("NFC").toLocaleLowerCase("fr");
}

/**
 * Retire un élément de ce que la recherche a trouvé.
 *
 * @param trouves - Ce que l'API a rendu.
 * @param sauf - Identifiant de l'élément. Absent : rien n'est retiré.
 * @returns Les autres, et leur nombre.
 */
function retirer<Element extends { id: string }>(
  { total, elements }: Trouves<Element>,
  sauf: string | undefined,
): Trouves<Element> {
  const autres = elements.filter((element) => element.id !== sauf);
  return { total: total - (elements.length - autres.length), elements: autres };
}

/**
 * Dit ce que la recherche a trouvé.
 *
 * @param trouves - Ce que l'API a rendu.
 * @returns La phrase.
 */
function compter({ total, elements }: Trouves<unknown>): string {
  if (total === 0) return "Rien ne correspond.";
  if (total > elements.length) {
    return `${montrerEntier(total)} trouvés. Tapez d'autres lettres pour réduire la liste.`;
  }
  return total === 1 ? "1 trouvé." : `${montrerEntier(total)} trouvés.`;
}
