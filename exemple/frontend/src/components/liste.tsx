"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  type ReactElement,
  type ReactNode,
  type Ref,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { flushSync } from "react-dom";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { ASPECT, Champ } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { Suivi } from "@/contrats/commun";
import { ErreurApi, lire, telecharger } from "@/lib/api";
import { montrerEntier, montrerSuivi } from "@/lib/champs";
import { JOURNAL } from "@/lib/navigation";
import { ecrirePlace, HABITUEL, lireLaPage, lirePlace, NOMBRES } from "@/lib/place";
import { lireVoir, VOIR } from "@/lib/recherche";
import { AJOUTER } from "@/lib/tuile";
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
  nombre: number;
  lecture: number;
  /** Identifiant de l'élément montré seul. Absent : c'est la liste. */
  seul?: string | undefined;
}

/**
 * Liste d'un module, lue page par page, avec sa recherche.
 *
 * Elle dit le chargement, les pannes et le nombre d'éléments, et revient seule quand la
 * base arrêtée repart. L'adresse retient la page et le nombre de lignes, mais pas la recherche :
 * on y tape souvent le nom d'une personne, et une adresse reste dans l'historique et dans les
 * journaux du serveur. À placer sous `Connecte`.
 *
 * La recherche rapide mène à la page avec `?voir=` et un identifiant : la liste ne montre alors que
 * cet élément, lu par `GET adresse/identifiant`, et un bouton ramène à la liste entière.
 *
 * @typeParam Element - Ce que la liste contient, d'après le contrat.
 * @param props - Propriétés de la liste.
 * @param props.adresse - Route de l'API, qui prend `page` et `nombre`, et rend `total`, `pages`
 * et `elements`. Elle peut déjà porter un choix, comme « ?etat=ouvert », avec un `nom`.
 * @param props.titre - Nom de la liste, pour un lecteur d'écran.
 * @param props.vide - Phrase montrée tant que rien n'a été ajouté.
 * @param props.recherche - Libellé de la recherche. Absent : la liste n'en a pas.
 * @param props.actions - Boutons placés au-dessus de la liste.
 * @param props.exporter - Vrai pour qui a le droit d'exporter : un bouton donne alors, dans un
 * fichier Excel, tout ce que la liste a trouvé. L'API a pour cela `POST adresse/export`. Un filtre
 * dans l'adresse, comme `?etat=ouvert`, y est envoyé aussi : cette route doit le lire comme l'autre.
 * @param props.fait - Ce qui vient d'être fait, annoncé avec le nombre d'éléments.
 * @param props.lectures - Nombre à changer pour relire la liste.
 * @param props.etat - Reçoit la phrase qui dit ce que la liste contient, pour y placer le
 * curseur. {@link useFenetres} donne ces trois dernières propriétés.
 * @param props.unite - Ce que la liste compte, au singulier puis au pluriel.
 * @param props.nom - Nom de la liste dans l'adresse. À donner s'il y en a deux sur la page :
 * `?voir=` ne vaut que pour celle qui n'en a pas.
 * @param props.avec - Autre lecture à faire en même temps que chaque page. Sa panne est montrée
 * comme celle de la liste. À garder d'un affichage à l'autre, avec `useCallback`.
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
  exporter = false,
  fait,
  lectures,
  etat,
  unite: [singulier, pluriel] = ["élément", "éléments"],
  nom,
  avec,
  children,
}: {
  adresse: string;
  titre: string;
  vide: string;
  recherche?: string;
  actions?: ReactNode;
  exporter?: boolean;
  fait?: string | undefined;
  lectures: number;
  etat?: Ref<HTMLParagraphElement>;
  unite?: readonly [singulier: string, pluriel: string];
  nom?: string;
  avec?: (abandon: AbortSignal) => Promise<unknown>;
  children: (element: Element) => ReactNode;
}) {
  const { secours } = usePersonne();
  const [recherche, setRecherche] = useState("");
  const [lue, setLue] = useState<Lue<Element>>();
  const [panne, setPanne] = useState<string>();
  // Nul hors de Next, dans un test. Un lien du menu vers cette même page change l'adresse sans
  // rien réafficher d'autre : la liste la suit.
  const adresseVue = (useSearchParams() as URLSearchParams | null)?.toString() ?? "";
  const [suivie, setSuivie] = useState(adresseVue);
  const [place, setPlace] = useState(() => lirePlace(adresseVue, nom));
  // Élément à montrer seul, choisi dans la recherche rapide.
  const [seul, setSeul] = useState(() => (nom ? undefined : lireVoir(adresseVue)));
  if (adresseVue !== suivie) {
    setSuivie(adresseVue);
    setPlace(lirePlace(adresseVue, nom));
    const voulu = nom ? undefined : lireVoir(adresseVue);
    if (voulu && voulu !== seul) {
      // Ce qui était à l'écran passerait pour l'élément choisi, s'il n'existe plus.
      setLue(undefined);
      setPanne(undefined);
      // « Voir toute la liste » ne montrerait que ce que la personne y cherchait avant.
      setRecherche("");
    }
    setSeul(voulu);
  }
  const phrase = useRef<HTMLParagraphElement>(null);
  useImperativeHandle(etat, () => phrase.current as HTMLParagraphElement);
  // Page des résultats d'une recherche. L'adresse garde celle de la liste entière, où la personne
  // revient en effaçant sa recherche.
  const [trouvee, setTrouvee] = useState(1);
  const { nombre } = place;
  const page = recherche ? trouvee : place.page;
  const [essais, setEssais] = useState(0);
  // Lecture dont l'annonce n'a plus lieu d'être : la personne est passée à autre chose.
  const [tue, setTue] = useState<number>();
  // Ce que la liste montrait au dernier export. Une autre recherche, ou une liste relue, retire sa
  // phrase et son erreur : elles ne parlent plus de ce qui est à l'écran.
  const montre = `${String(lectures)} ${recherche}`;
  const [exporte, setExporte] = useState<{ montre: string; fini: boolean }>();
  const sortie = useGeste();
  const actuel = exporte?.montre === montre;

  /**
   * Va à une page de la liste, ou des résultats de la recherche.
   *
   * @param numero - Son numéro.
   */
  const aller = useCallback(
    (numero: number) => {
      if (recherche) {
        setTrouvee(numero);
        return;
      }
      setPlace({ page: numero, nombre });
      ecrirePlace({ page: numero, nombre }, nom);
    },
    [recherche, nombre, nom],
  );

  /** Enregistre dans les téléchargements ce que la liste a trouvé, toutes pages comprises. */
  async function prendre() {
    setTue(lectures);
    setExporte({ montre, fini: false });
    const jour = new Date();
    const chiffres = [jour.getFullYear(), jour.getMonth() + 1, jour.getDate()];
    const date = chiffres.map((nombre) => String(nombre).padStart(2, "0")).join("-");
    const [chemin = adresse, filtre] = adresse.split("?");
    const suite = filtre ? `?${filtre}` : "";
    // La recherche ne passe pas par l'adresse : c'est souvent le nom d'une personne.
    await telecharger(`${chemin}/export${suite}`, { recherche }, `${titre} ${date}.xlsx`);
    setExporte({ montre, fini: true });
  }

  /** Revient à la liste entière. */
  const toutVoir = useCallback(() => {
    if (!seul) return;
    setSeul(undefined);
    oublier(VOIR);
  }, [seul]);

  /**
   * Change le nombre de lignes. La première ligne à l'écran y reste.
   *
   * @param voulu - Le nouveau nombre.
   */
  function compterPar(voulu: number) {
    const convertir = (numero: number) => Math.floor(((numero - 1) * nombre) / voulu) + 1;
    const suivante = { page: convertir(place.page), nombre: voulu };
    setTrouvee(convertir(trouvee));
    setPlace(suivante);
    ecrirePlace(suivante, nom);
  }

  useEffect(() => {
    // Le lien qui a mené ici n'existe plus : le curseur va à ce qu'il montre.
    if (lue?.seul) phrase.current?.focus();
  }, [lue?.seul]);

  useEffect(() => {
    if (!seul) return;
    const abandon = new AbortController();
    /** Demande l'élément à montrer seul. */
    async function demander() {
      try {
        const [element] = await Promise.all([
          lire<Element>(`${adresse}/${seul ?? ""}`, abandon.signal),
          avec?.(abandon.signal),
        ]);
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        const seule = { total: 1, pages: 1, elements: [element], recherche: "", numero: 1 };
        setLue({ ...seule, nombre: HABITUEL, lecture: lectures, seul });
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (abandon.signal.aborted) return;
        // La personne vient de le supprimer : la liste entière le dira.
        if (refus.probleme?.status === 404 && lectures > 0) toutVoir();
        else setPanne(refus.message);
      }
    }
    void demander();
    return () => {
      abandon.abort();
    };
  }, [adresse, seul, avec, lectures, essais, secours, toutVoir]);

  useEffect(() => {
    if (seul) return;
    const abandon = new AbortController();
    /** Demande la page. Si elle s'est vidée depuis, passe à la dernière qui reste. */
    async function chercher() {
      const demande = new URLSearchParams({ page: String(page) });
      if (nombre !== HABITUEL) demande.set("nombre", String(nombre));
      if (recherche) demande.set("recherche", recherche);
      try {
        const [rendue] = await Promise.all([
          lire<Page<Element>>(
            `${adresse}${adresse.includes("?") ? "&" : "?"}${demande.toString()}`,
            abandon.signal,
          ),
          avec?.(abandon.signal),
        ]);
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        if (page > 1 && page > rendue.pages) aller(Math.max(1, rendue.pages));
        else setLue({ ...rendue, recherche, numero: page, nombre, lecture: lectures });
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
  }, [adresse, recherche, page, nombre, aller, avec, lectures, essais, secours, seul]);

  /**
   * Dit ce que la liste contient.
   *
   * @param affichee - La page affichée.
   * @returns La phrase, ou rien tant qu'une liste vide est relue : un élément vient peut-être
   *   d'y être ajouté.
   */
  function compter(affichee: Lue<Element>): string {
    const { total, pages, numero } = affichee;
    if (affichee.seul) return "Seul l'élément choisi est montré.";
    if (total > 0) {
      // Dit aussi la page : un lecteur d'écran l'annonce quand elle change.
      const ou = pages > 1 ? `, page ${montrerEntier(numero)} sur ${montrerEntier(pages)}` : "";
      return `${montrerEntier(total)} ${total > 1 ? pluriel : singulier}${ou}`;
    }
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
                toutVoir();
                setTrouvee(1);
                setTue(lectures);
              }}
            />
          </div>
        )}
        {/* Réunis : sans la place d'être à côté de la recherche, ils passent tous dessous. */}
        <div className="flex flex-wrap items-center gap-3">
          {actions}
          {exporter && !seul && (
            <Button
              variant="outline"
              aria-disabled={sortie.occupe}
              onClick={() => {
                sortie.faire(prendre);
              }}
            >
              Exporter
            </Button>
          )}
        </div>
      </div>
      {sortie.erreur && actuel && <Alerte genre="erreur">{sortie.erreur}</Alerte>}
      <p
        ref={phrase}
        tabIndex={-1}
        role="status"
        className="text-sm text-muted-foreground outline-none"
      >
        {fait && tue !== lectures && `${fait} `}
        {sortie.occupe && "Préparation du fichier… "}
        {exporte?.fini && actuel && "Le fichier Excel est dans vos téléchargements. "}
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
      {seul && (
        <Button
          variant="outline"
          size="sm"
          className="self-start"
          onClick={() => {
            toutVoir();
            // Le bouton disparaît : le curseur ne se perd pas.
            phrase.current?.focus();
          }}
        >
          Voir toute la liste
        </Button>
      )}
      {lue && lue.elements.length > 0 && (
        <ul
          aria-label={`Liste : ${titre}`}
          className="flex flex-col divide-y rounded-xl border bg-card"
        >
          {lue.elements.map(children)}
        </ul>
      )}
      {lue && lue.total > NOMBRES[0] && (
        <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
          {lue.pages > 1 && (
            <ChoixDeLaPage
              titre={titre}
              // Après une panne, celle qui est restée à l'écran.
              page={panne ? lue.numero : page}
              pages={lue.pages}
              aller={(numero) => {
                setTue(lectures);
                if (numero !== page) aller(numero);
                else if (panne) setEssais(essais + 1);
              }}
            />
          )}
          <label className="flex items-center gap-2">
            Lignes par page
            <select
              className={cn(ASPECT, "h-8 w-auto px-2 text-foreground")}
              value={nombre}
              onChange={(evenement) => {
                setTue(lectures);
                compterPar(Number(evenement.target.value));
              }}
            >
              {NOMBRES.map((choix) => (
                <option key={choix}>{choix}</option>
              ))}
            </select>
          </label>
        </div>
      )}
    </div>
  );
}

/**
 * Boutons et champ qui mènent d'une page à l'autre.
 *
 * @param props - Propriétés du choix.
 * @param props.titre - Nom de la liste, pour un lecteur d'écran.
 * @param props.page - La page demandée.
 * @param props.pages - Nombre de pages.
 * @param props.aller - Va à une page.
 * @returns Le choix.
 */
function ChoixDeLaPage({
  titre,
  page,
  pages,
  aller,
}: {
  titre: string;
  page: number;
  pages: number;
  aller: (numero: number) => void;
}) {
  const [saisie, setSaisie] = useState<string>();
  const champ = useRef<HTMLInputElement>(null);
  // Vrai si le doigt s'est posé sur un bouton pendant une saisie.
  const enSaisie = useRef(false);

  useEffect(() => {
    // Le curseur reste dans le champ après « Entrée » : le numéro suivant remplace celui-ci.
    if (saisie === undefined && document.activeElement === champ.current) champ.current?.select();
  }, [saisie, page]);

  /** Va à la page écrite, ou à la dernière si elle est plus loin. Sinon, remontre la page. */
  function valider() {
    const voulue = saisie === undefined ? undefined : lireLaPage(saisie);
    setSaisie(undefined);
    if (voulue !== undefined) aller(Math.min(voulue, pages));
  }

  /**
   * Prépare un bouton qui avance ou recule.
   *
   * @param voulue - La page où il mène.
   * @returns Ses propriétés.
   */
  const versLaPage = (voulue: number) => ({
    variant: "outline" as const,
    size: "sm" as const,
    // « disabled » ferait perdre sa place à qui navigue au clavier.
    "aria-disabled": voulue < 1 || voulue > pages,
    onPointerDown: () => {
      enSaisie.current = saisie !== undefined;
    },
    onClick: () => {
      // Le champ vient de perdre le curseur, et mène à la page écrite : avancer la sauterait.
      const deja = enSaisie.current;
      enSaisie.current = false;
      if (!deja && voulue >= 1 && voulue <= pages) aller(voulue);
    },
  });

  return (
    <nav aria-label={`Pages : ${titre}`} className="flex flex-wrap items-center gap-2">
      <Button {...versLaPage(page - 1)}>Précédente</Button>
      <form
        className="flex items-center gap-2 whitespace-nowrap"
        onSubmit={(evenement) => {
          evenement.preventDefault();
          valider();
        }}
      >
        <label className="flex items-center gap-2">
          Page
          <input
            ref={champ}
            className={cn(ASPECT, "h-8 px-1 text-center text-foreground")}
            style={{ width: `${String(String(pages).length + 3)}ch` }}
            inputMode="numeric"
            autoComplete="off"
            value={saisie ?? String(page)}
            onFocus={(evenement) => {
              evenement.target.select();
            }}
            onChange={(evenement) => {
              setSaisie(evenement.target.value);
            }}
            onKeyDown={(evenement) => {
              if (evenement.key === "Escape") setSaisie(undefined);
            }}
            // Le clavier d'un téléphone n'a pas toujours de touche « Entrée » pour un nombre.
            onBlur={valider}
          />
        </label>
        sur {montrerEntier(pages)}
      </form>
      <Button {...versLaPage(page + 1)}>Suivante</Button>
    </nav>
  );
}

/** Fenêtre ouverte au-dessus d'une liste. */
export type Ouverte<Element> =
  | { genre: "saisie"; element?: Element }
  | { genre: "suppression"; element: Element }
  | { genre: "import" };

/**
 * Retire de l'adresse une demande qui a servi : recharger la page ne la refait pas.
 *
 * @param mot - Mot de l'adresse qui la portait.
 * @param recherche - Partie « ?… » de l'adresse.
 */
function oublier(mot: string, recherche = location.search) {
  const valeurs = new URLSearchParams(recherche);
  valeurs.delete(mot);
  const suite = valeurs.toString();
  history.replaceState(null, "", location.pathname + (suite && `?${suite}`) + location.hash);
}

/**
 * Suit la fenêtre ouverte au-dessus d'une {@link Liste}, une seule à la fois.
 *
 * Une réponse de l'API peut arriver après que la personne a ouvert une autre fenêtre : elle
 * ne remplace ni ne ferme alors celle qui est à l'écran, où quelque chose est peut-être
 * saisi.
 *
 * L'accueil mène à la page avec `?ajouter` dans l'adresse : la saisie s'ouvre alors seule.
 *
 * @typeParam Element - Ce que la liste contient.
 * @param reglages - Réglages, tous facultatifs.
 * @param reglages.ajouter - Vrai si la personne a le droit d'ajouter. Sans lui, `?ajouter` est
 * ignoré.
 * @returns `ouverte`, la fenêtre à montrer ; `ouvrir`, sans effet s'il y en a déjà une ;
 * `fermer`, qui relit la liste et annonce ce qui a été fait ; `retirer`, qui fait de même
 * après une suppression ; `liste`, à donner à {@link Liste}.
 * @example
 * ```tsx
 * const { ouverte, ouvrir, fermer, liste } = useFenetres<Facture>({
 *   ajouter: peut("factures.ajouter"),
 * });
 * return (
 *   <>
 *     <Liste<Facture> adresse="/api/factures" {...liste}>…</Liste>
 *     {ouverte?.genre === "saisie" && <FenetreDeSaisie element={ouverte.element} fermer={fermer} />}
 *   </>
 * );
 * ```
 */
export function useFenetres<Element>({ ajouter = false }: { ajouter?: boolean } = {}) {
  const [ouverte, setOuverte] = useState<Ouverte<Element>>();
  // Nul hors de Next, dans un test : l'adresse se lit alors directement.
  const adresse = (useSearchParams() as URLSearchParams | null)?.toString() ?? location.search;
  const demandee = new URLSearchParams(adresse).has(AJOUTER);
  const [suivie, setSuivie] = useState(false);
  // Fenêtre ouverte par l'adresse, et non par un bouton de cette page.
  const [parLAdresse, setParLAdresse] = useState<Ouverte<Element>>();
  if (demandee !== suivie) {
    setSuivie(demandee);
    if (demandee && ajouter) {
      const saisie: Ouverte<Element> = { genre: "saisie" };
      setParLAdresse(saisie);
      setOuverte((actuelle) => actuelle ?? saisie);
    }
  }
  const [fait, setFait] = useState<string>();
  // Changer ce nombre relit la liste.
  const [lectures, setLectures] = useState(0);
  const etat = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (demandee) oublier(AJOUTER, adresse);
  }, [demandee, adresse]);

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
   * Le curseur revient au bouton qui l'a ouverte. S'il est resté sur l'accueil, il va sur
   * l'annonce.
   *
   * @param annonce - Ce qui vient d'être fait. Absent si la personne a renoncé.
   */
  function fermer(annonce?: string) {
    if (ouverte && ouverte === parLAdresse) quitter(annonce);
    else finir(annonce);
  }

  /**
   * Retire la fenêtre et relit la liste, sans s'occuper du curseur.
   *
   * @param annonce - Ce qui vient d'être fait.
   */
  function finir(annonce?: string) {
    // Ajouté pendant qu'un autre élément est montré seul, il ne se verrait pas.
    const ajout = ouverte?.genre === "import" || (ouverte?.genre === "saisie" && !ouverte.element);
    if (annonce && ajout) oublier(VOIR);
    setOuverte((actuelle) => (actuelle === ouverte ? undefined : actuelle));
    setFait(annonce);
    setLectures((nombre) => nombre + 1);
  }

  /**
   * Comme `fermer`, quand la page n'a plus le bouton qui a ouvert la fenêtre, parti avec sa
   * ligne ou resté sur l'accueil : le curseur va sur l'annonce, au lieu de se perdre.
   *
   * @param annonce - Ce qui vient d'être fait.
   */
  function quitter(annonce?: string) {
    // Fermée tout de suite : ouverte, la fenêtre garderait le curseur pour elle.
    flushSync(() => {
      finir(annonce);
    });
    etat.current?.focus();
  }

  return { ouverte, ouvrir, fermer, retirer: quitter, liste: { fait, lectures, etat } };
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
   * début se voit. Pour des fichiers, la valeur vient de `montrerFichiers`.
   */
  details: (
    | readonly [libelle: string, valeur: string | null, taille?: "long"]
    | readonly [libelle: string, valeur: ReactElement | null]
  )[];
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
 * @param props.imprimer - Adresse de son document en PDF, ouvert dans un autre onglet. Absente : pas
 * de lien.
 * @param props.modifier - Ouvre l'élément pour le changer. Absent : pas de bouton, pour
 * qui n'en a pas le droit. Son `ErreurApi` s'affiche sur la ligne.
 * @param props.supprimer - Demande à le supprimer. Absent : pas de bouton.
 * @param props.validation - Pour un module qui suit un circuit : l'état de l'élément, prêt à lire,
 * et de quoi ouvrir `FenetreDeValidation`.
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
  validation,
  imprimer,
  remettre,
}: Description & {
  note?: string;
  validation?: { etat: string; ouvrir: () => void } | undefined;
  imprimer?: string | undefined;
  modifier?: (() => Promise<void>) | undefined;
  supprimer?: (() => void) | undefined;
  remettre?: (() => Promise<void>) | undefined;
}) {
  const { faire, erreur, occupe } = useGeste();
  const changements = suivi && montrerSuivi(suivi, feminin);
  return (
    <li className="flex flex-col gap-3 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 basis-56 flex-col gap-1">
          <span className="font-medium wrap-anywhere">{nom}</span>
          <dl className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground">
            {[...details, ["Validation", validation?.etat ?? null] as const].map(
              ([libelle, valeur, taille]) =>
                valeur !== null &&
                (taille === "long" && typeof valeur === "string" ? (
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
          {validation && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`Validation de ${nom}`}
              onClick={validation.ouvrir}
            >
              Validation
            </Button>
          )}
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
          {imprimer && (
            <a
              href={imprimer}
              target="_blank"
              aria-label={`Imprimer ${nom} (nouvel onglet)`}
              className="py-1.5 text-sm underline underline-offset-4"
            >
              Imprimer
            </a>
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
