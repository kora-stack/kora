"use client";

import Link from "next/link";
import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
} from "react";

import { usePersonne } from "@/components/connecte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ } from "@/components/ui/formulaire";
import type { Resultats } from "@/contrats/recherche_rapide";
import { ErreurApi, lire } from "@/lib/api";
import { montrerEntier } from "@/lib/champs";
import type { EntreeDeMenu } from "@/lib/menu";
import { adresseDe, contient } from "@/lib/recherche";

/** Temps laissé pour finir de taper avant de chercher, en millisecondes. */
const ATTENTE = 250;

/** Nombre de lettres à partir duquel l'API cherche : une seule trouverait presque tout. */
const LETTRES = 2;

/** Nombre de modules que la fenêtre nomme quand rien ne correspond. Au-delà, elle les compte. */
const NOMMES = 6;

/** Une page de l'application, telle que la recherche la propose. */
type PageProposee = Pick<EntreeDeMenu, "adresse" | "titre">;

/** Ce que l'API a trouvé, avec ce qui était cherché : la personne a pu taper autre chose depuis. */
interface Trouves extends Resultats {
  voulu: string;
}

/**
 * Bouton « Chercher », et fenêtre qui mène à une page ou à un élément en quelques lettres.
 *
 * Ctrl+K l'ouvre aussi, ou ⌘K sur un Mac. La barre du compte la montre sur toutes les pages. À placer
 * sous `Connecte`.
 *
 * Les éléments viennent des modules que la personne peut lire : chacun dit les siens par `recherche`,
 * dans son __init__.py.
 *
 * @param props - Propriétés de la recherche.
 * @param props.pages - Pages que la personne peut ouvrir.
 * @returns Le bouton, et la fenêtre quand elle est ouverte.
 * @example
 * ```tsx
 * <RechercheRapide pages={[{ adresse: "/factures/", titre: "Factures" }]} />
 * ```
 */
export function RechercheRapide({ pages }: { pages: readonly PageProposee[] }) {
  const [ouverte, setOuverte] = useState(false);

  useEffect(() => {
    /**
     * Ouvre la recherche avec Ctrl+K.
     *
     * @param evenement - La touche.
     */
    function appeler(evenement: globalThis.KeyboardEvent) {
      const { ctrlKey, metaKey, altKey, shiftKey, key } = evenement;
      if (key.toLowerCase() !== "k" || ctrlKey === metaKey || altKey || shiftKey) return;
      // Le navigateur ouvrirait sa propre recherche.
      evenement.preventDefault();
      // Une autre fenêtre est là, avec peut-être une saisie que changer de page perdrait.
      if (!document.querySelector("dialog[open]")) setOuverte(true);
    }
    window.addEventListener("keydown", appeler);
    return () => {
      window.removeEventListener("keydown", appeler);
    };
  }, []);

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        aria-keyshortcuts="Control+K"
        onClick={() => {
          setOuverte(true);
        }}
      >
        Chercher
        {/* Un téléphone n'a pas ces touches. */}
        <kbd aria-hidden className="hidden text-xs text-muted-foreground sm:inline">
          Ctrl K
        </kbd>
      </Button>
      {ouverte && (
        <FenetreDeRecherche
          pages={pages}
          fermer={() => {
            setOuverte(false);
          }}
        />
      )}
    </>
  );
}

/**
 * Fenêtre où l'on tape, et liste de ce qui est trouvé.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.pages - Pages que la personne peut ouvrir.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
function FenetreDeRecherche({
  pages,
  fermer,
}: {
  pages: readonly PageProposee[];
  fermer: () => void;
}) {
  const { secours } = usePersonne();
  const base = useId();
  const liste = useRef<HTMLDivElement>(null);
  // Mots pour lesquels la personne a déjà appuyé sur Entrée : le premier résultat s'ouvrira seul.
  const presse = useRef<string>(undefined);
  // Envoie la demande sans attendre la fin de la frappe.
  const presser = useRef<() => void>(undefined);
  const [texte, setTexte] = useState("");
  const [trouves, setTrouves] = useState<Trouves>();
  const [panne, setPanne] = useState<string>();
  const [actif, setActif] = useState(0);

  const voulu = texte.trim();
  const cherche = voulu.length >= LETTRES;
  const pagesTrouvees = pages.filter(({ titre }) => contient(titre, voulu));
  // Ce qui a été trouvé juste avant reste à l'écran en attendant la suite : la liste ne clignote pas.
  const modules = cherche && trouves ? trouves.modules : [];
  const aJour = !cherche || trouves?.voulu === voulu;
  const nombre = modules.reduce(
    (total, { elements }) => total + elements.length,
    pagesTrouvees.length,
  );

  /**
   * Reçoit la réponse de l'API.
   *
   * @param rendus - Ce qu'elle a trouvé.
   */
  const recevoir = useEffectEvent((rendus: Trouves) => {
    setPanne(undefined);
    setTrouves(rendus);
    // L'élément désigné vient peut-être de changer sous le curseur. Une page, elle, n'a pas bougé.
    if (actif >= pagesTrouvees.length) setActif(0);
  });

  useEffect(() => {
    if (!cherche) return;
    const abandon = new AbortController();
    /** Demande les éléments qui contiennent les mots tapés. */
    async function demander() {
      try {
        const rendus = await lire<Resultats>(
          `/api/recherche-rapide?${new URLSearchParams({ recherche: voulu }).toString()}`,
          abandon.signal,
        );
        if (!abandon.signal.aborted) recevoir({ ...rendus, voulu });
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (abandon.signal.aborted) return;
        setPanne(refus.message);
        setTrouves(undefined);
      }
    }
    const attente = setTimeout(() => void demander(), ATTENTE);
    presser.current = () => {
      clearTimeout(attente);
      presser.current = undefined;
      void demander();
    };
    return () => {
      presser.current = undefined;
      clearTimeout(attente);
      abandon.abort();
    };
    // « secours » : les éléments reviennent seuls avec la base.
  }, [cherche, voulu, secours]);

  useEffect(() => {
    if (!trouves || presse.current !== trouves.voulu) return;
    presse.current = undefined;
    choisie()?.click();
  }, [trouves]);

  /**
   * Trouve la ligne désignée.
   *
   * @returns Son lien, ou rien si la liste est vide.
   */
  function choisie() {
    return liste.current?.querySelector<HTMLElement>("[aria-selected=true]");
  }

  /**
   * Parcourt la liste au clavier.
   *
   * @param evenement - La touche.
   */
  function taper(evenement: KeyboardEvent<HTMLInputElement>) {
    // La touche valide un mot composé, comme en japonais : elle n'est pas pour la liste.
    if (evenement.nativeEvent.isComposing) return;
    const pas = { ArrowDown: 1, ArrowUp: -1 }[evenement.key];
    if (pas !== undefined) {
      evenement.preventDefault();
      presse.current = undefined;
      if (nombre > 0) setActif((actif + pas + nombre) % nombre);
    }
    if (evenement.key !== "Enter") return;
    evenement.preventDefault();
    if (aJour || actif < pagesTrouvees.length) {
      choisie()?.click();
      return;
    }
    // Un élément d'une recherche dépassée ne s'ouvre pas : la réponse va le remplacer.
    presse.current = voulu;
    presser.current?.();
  }

  /**
   * Dit où en est la recherche.
   *
   * @returns La phrase, lue par un lecteur d'écran quand elle change.
   */
  function dire(): string {
    if (!voulu) return "Tapez le nom d'une page, d'une personne, un numéro…";
    if (panne && cherche) return panne;
    if (!aJour) return "Recherche…";
    if (!cherche && nombre === 0) return "Tapez encore une lettre.";
    const { cherches = [], absents = [] } = (cherche && trouves) || {};
    const manque = absents.length > 0 ? ` Pas de réponse de : ${absents.join(", ")}.` : "";
    if (nombre === 0) return `Rien ne correspond${dans(cherches)}.${manque}`;
    return `${montrerEntier(nombre)} résultat${nombre > 1 ? "s" : ""}.${manque}`;
  }

  let rang = 0;
  /**
   * Prépare une ligne de la liste. À appeler dans l'ordre où elles se suivent.
   *
   * @param adresse - Où elle mène.
   * @param contenu - Ce qu'elle montre.
   * @returns La ligne.
   */
  const proposer = (adresse: string, contenu: ReactNode) => {
    const numero = rang++;
    return (
      <Link
        key={adresse}
        id={`${base}-${String(numero)}`}
        ref={(ligne) => {
          if (numero === actif) ligne?.scrollIntoView({ block: "nearest" });
        }}
        href={adresse}
        role="option"
        aria-selected={numero === actif}
        // Le curseur reste dans le champ : les flèches y désignent la ligne.
        tabIndex={-1}
        className="block rounded-sm px-2 py-2 wrap-anywhere -outline-offset-1 outline-muted-foreground hover:bg-accent aria-selected:bg-accent aria-selected:outline"
        onClick={fermer}
      >
        {contenu}
      </Link>
    );
  };

  return (
    <Fenetre titre="Chercher" fermer={fermer}>
      <Champ
        nom="recherche-rapide"
        libelle="Page, nom, numéro…"
        role="combobox"
        aria-expanded={nombre > 0}
        aria-controls={`${base}-liste`}
        aria-autocomplete="list"
        aria-activedescendant={nombre > 0 ? `${base}-${String(actif)}` : undefined}
        autoComplete="off"
        enterKeyHint="go"
        maxLength={200}
        value={texte}
        onChange={(evenement) => {
          setTexte(evenement.target.value);
          setActif(0);
          presse.current = undefined;
        }}
        onKeyDown={taper}
      />
      <p role="status" className="text-sm text-muted-foreground">
        {dire()}
      </p>
      <div
        ref={liste}
        id={`${base}-liste`}
        role="listbox"
        aria-label="Résultats"
        tabIndex={-1}
        // Une hauteur fixe : la fenêtre ne bouge pas sous le doigt quand la liste change.
        className="flex h-72 max-h-[45dvh] flex-col gap-3 overflow-y-auto text-sm outline-none"
        // Un clic ne prend pas le curseur au champ.
        onMouseDown={(evenement) => {
          evenement.preventDefault();
        }}
      >
        {pagesTrouvees.length > 0 && (
          <Groupe titre="Pages">
            {pagesTrouvees.map(({ adresse, titre }) => proposer(adresse, titre))}
          </Groupe>
        )}
        {modules.map(({ titre, adresse, elements, suite }) => (
          <Groupe key={adresse} titre={titre} {...(suite && { note: "Les premiers" })}>
            {elements.map(({ id, nom, detail }) =>
              proposer(
                adresseDe(adresse, id),
                <>
                  {nom}
                  {detail && <span className="block text-muted-foreground"> {detail}</span>}
                </>,
              ),
            )}
          </Groupe>
        ))}
      </div>
      <div className="flex justify-end">
        <Button variant="outline" size="sm" onClick={fermer}>
          Fermer
        </Button>
      </div>
    </Fenetre>
  );
}

/**
 * Dit où l'on a cherché : un module peut ne pas être dans la recherche rapide, et la personne croirait
 * sa fiche perdue.
 *
 * @param cherches - Noms des modules où l'on a cherché.
 * @returns La fin de la phrase « Rien ne correspond ».
 */
function dans(cherches: readonly string[]): string {
  if (cherches.length === 0)
    return " dans les pages. Une fiche se cherche dans la page de son module";
  if (cherches.length > NOMMES)
    return ` dans les ${String(cherches.length)} modules où l'on cherche ici`;
  return ` dans : ${cherches.join(", ")}`;
}

/**
 * Lignes d'une même sorte, sous leur titre.
 *
 * @param props - Propriétés du groupe.
 * @param props.titre - Son titre.
 * @param props.note - Précision, à droite du titre.
 * @param props.children - Ses lignes.
 * @returns Le groupe.
 */
function Groupe({ titre, note, children }: { titre: string; note?: string; children: ReactNode }) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id}>
      <p id={id} className="flex justify-between gap-3 px-2 pb-1 text-xs text-muted-foreground">
        <span className="wrap-anywhere">{titre}</span>
        {note && <span className="shrink-0"> {note}</span>}
      </p>
      {children}
    </div>
  );
}
