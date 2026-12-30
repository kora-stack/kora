"use client";

import {
  type ComponentProps,
  createContext,
  type ReactNode,
  type SubmitEvent,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { ErreurApi, nouvelleCle } from "@/lib/api";
import { nomDeLaCase } from "@/lib/cases";
import { cn } from "@/lib/utils";

/** Erreur du dernier envoi, que chaque Champ consulte pour trouver la sienne. */
const Refus = createContext<ErreurApi | undefined>(undefined);

/** De quoi garder la saisie, pour un champ que le formulaire ne voit pas changer. */
const Garde = createContext<() => void>(() => undefined);

/** De quoi oublier l'erreur du dernier envoi, quand un champ refusé change de place. */
const Oubli = createContext<() => void>(() => undefined);

/**
 * Valeurs qu'un brouillon vient de rendre au formulaire. Un champ qui en contient d'autres, comme
 * `ChampLignes`, y lit combien en afficher.
 */
export const Retrouve = createContext<readonly [nom: string, valeur: string][] | undefined>(
  undefined,
);

/** Saisie gardée tant qu'elle n'est pas enregistrée. `useBrouillon` la prépare. */
export interface Brouillon {
  /** Ce qui avait été tapé, avec le numéro de l'envoi s'il était déjà parti. */
  retrouve: { valeurs: [nom: string, valeur: string][]; cle: string | undefined } | undefined;
  /** Garde ce qui vient d'être tapé. */
  garder: (valeurs: [nom: string, valeur: string][], cle: string | undefined) => void;
  /** Efface ce qui est gardé. */
  effacer: () => void;
  /** Efface ce qui est gardé et oublie ce qui avait été retrouvé. */
  repartir: () => void;
}

/** Ce qui se tape ou se choisit dans un formulaire. */
type Case = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

/**
 * Trouve ce qu'un brouillon peut garder. Un mot de passe, un code, une carte de paiement ou
 * un fichier n'y entre jamais, ni une liste à choix multiple.
 *
 * @param formulaire - Le formulaire.
 * @returns Ses champs.
 */
function gardables(formulaire: HTMLFormElement): Case[] {
  return [...formulaire.querySelectorAll<Case>("input[name], select[name], textarea[name]")].filter(
    ({ type, autocomplete }) =>
      !["password", "file", "hidden", "select-multiple"].includes(type) &&
      !/password|one-time-code|cc-/.test(autocomplete),
  );
}

/**
 * Dit si la personne a changé un champ depuis que le formulaire est ouvert.
 *
 * @param champ - Le champ.
 * @returns Vrai s'il n'a plus sa valeur de départ.
 */
function change(champ: Case): boolean {
  if (champ instanceof HTMLSelectElement) {
    const depart = [...champ.options].find((option) => option.defaultSelected) ?? champ.options[0];
    return champ.value !== depart?.value;
  }
  if (cochable(champ)) return champ.checked !== champ.defaultChecked;
  return champ.value !== champ.defaultValue;
}

/**
 * Dit si un champ se coche.
 *
 * @param champ - Le champ.
 * @returns Vrai pour une case ou un bouton rond.
 */
function cochable(champ: Case): champ is HTMLInputElement {
  return champ.type === "checkbox" || champ.type === "radio";
}

/**
 * Formulaire qui parle à l'API.
 *
 * Il empêche un double envoi, montre l'erreur, la place sous le champ que l'API a
 * refusé et y remet le curseur. Chaque valeur se lit par le nom de son champ.
 *
 * @param props - Propriétés du formulaire.
 * @param props.envoyer - Reçoit les valeurs, sous forme de textes, et fait la demande.
 * Le second argument donne tout ce que le formulaire contient : `getAll` y lit les
 * réponses de {@link Cases}. Le troisième est le numéro de l'envoi, le même tant qu'il n'a
 * pas réussi : donné à `envoyer` de `lib/api`, il évite un doublon après une coupure. Une `ErreurApi` qui en sort est affichée ; toute autre erreur est une faute du code.
 * @param props.bouton - Texte du bouton.
 * @param props.brouillon - Garde la saisie si la fenêtre se ferme ou si la session finit, et la
 * remet ensuite : voir `useBrouillon`. Ses champs donnent leur valeur de départ par
 * `defaultValue`, jamais par `value`.
 * @param props.children - Les champs : voir {@link Champ}.
 * @returns Le formulaire.
 * @example
 * ```tsx
 * <Formulaire
 *   bouton="Enregistrer"
 *   envoyer={async ({ nom }) => {
 *     await envoyer("POST", "/api/clients", { nom });
 *   }}
 * >
 *   <Champ nom="nom" libelle="Nom du client" required />
 * </Formulaire>
 * ```
 */
export function Formulaire({
  envoyer,
  bouton,
  brouillon,
  children,
}: {
  envoyer: (valeurs: Record<string, string>, donnees: FormData, cle: string) => Promise<void>;
  bouton: string;
  brouillon?: Brouillon;
  children: ReactNode;
}) {
  const formulaire = useRef<HTMLFormElement>(null);
  const enCours = useRef(false);
  const cle = useRef(brouillon?.retrouve?.cle);
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<ErreurApi>();
  // Faux dans la page compilée, vrai dès que le navigateur l'a prise en main. Avant, il
  // enverrait le formulaire lui-même, et la personne le retrouverait vide.
  const pret = useSyncExternalStore(
    () => () => undefined,
    () => true,
    () => false,
  );

  const retrouve = brouillon?.retrouve;
  // Avant l'affichage : la personne ne voit pas les valeurs changer.
  useLayoutEffect(() => {
    if (!retrouve || !formulaire.current) return;
    for (const champ of gardables(formulaire.current)) {
      const valeurs = retrouve.valeurs.filter(([nom]) => nom === champ.name);
      if (cochable(champ)) champ.checked = valeurs.some(([, valeur]) => valeur === champ.value);
      else champ.value = valeurs[0]?.[1] ?? champ.value;
    }
  }, [retrouve]);

  /** Garde ce que contient le formulaire, ou rien s'il est comme au départ. */
  function garder() {
    if (!brouillon || !formulaire.current) return;
    const champs = gardables(formulaire.current);
    if (!champs.some(change)) {
      brouillon.effacer();
      return;
    }
    const remplis = champs.filter((champ) => !cochable(champ) || champ.checked);
    brouillon.garder(
      remplis.map(({ name, value }) => [name, value]),
      cle.current,
    );
  }

  /** Oublie l'erreur du dernier envoi. */
  function oublier() {
    setErreur(undefined);
  }

  /** Remet le formulaire comme au départ. */
  function repartir() {
    if (enCours.current) return;
    formulaire.current?.reset();
    cle.current = undefined;
    setErreur(undefined);
    brouillon?.repartir();
    // Le bouton cliqué disparaît : le curseur se perdrait avec lui.
    formulaire.current
      ?.querySelector<HTMLElement>("input:not([hidden], [type=hidden]), select, textarea")
      ?.focus();
  }

  // Après l'affichage : le champ refusé n'est marqué qu'à ce moment.
  useEffect(() => {
    if (erreur) formulaire.current?.querySelector<HTMLElement>("[aria-invalid=true]")?.focus();
  }, [erreur]);

  /**
   * Envoie les valeurs, si un envoi n'est pas déjà en route.
   *
   * @param evenement - Clic sur le bouton, ou touche Entrée dans un champ.
   */
  async function soumettre(evenement: SubmitEvent<HTMLFormElement>) {
    evenement.preventDefault();
    if (enCours.current) return;
    const donnees = new FormData(evenement.currentTarget);
    const valeurs = Object.fromEntries(
      [...donnees].map(([nom, valeur]) => [nom, valeur as string]),
    );
    enCours.current = true;
    setOccupe(true);
    setErreur(undefined);
    try {
      cle.current ??= nouvelleCle();
      // Avec son numéro : si la réponse se perd, la saisie retrouvée ne fera pas de doublon.
      garder();
      await envoyer(valeurs, donnees, cle.current);
      // Resté ouvert, le formulaire sert ensuite à un autre envoi.
      cle.current = undefined;
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setErreur(refus);
    } finally {
      enCours.current = false;
      setOccupe(false);
    }
  }

  return (
    // « post » : envoyé sans passer par « soumettre », par une extension du navigateur,
    // un formulaire mettrait sinon le mot de passe dans l'adresse.
    <form
      ref={formulaire}
      method="post"
      className="flex flex-col gap-4"
      onChange={garder}
      onSubmit={(evenement) => void soumettre(evenement)}
    >
      {retrouve && <Alerte>Votre saisie a été retrouvée.</Alerte>}
      <Garde value={garder}>
        <Oubli value={oublier}>
          <Retrouve value={retrouve?.valeurs}>
            <Refus value={erreur}>{children}</Refus>
          </Retrouve>
        </Oubli>
      </Garde>
      {erreur && <Alerte genre="erreur">{erreur.message}</Alerte>}
      {/* Pendant l'envoi, « disabled » ferait perdre sa place à qui navigue au clavier. */}
      <Button type="submit" disabled={!pret} aria-disabled={occupe}>
        {bouton}
      </Button>
      {/* En bas : la première place de la fenêtre reçoit le curseur, et ceci efface. */}
      {retrouve && (
        <Button variant="outline" aria-disabled={occupe} onClick={repartir}>
          Repartir de zéro
        </Button>
      )}
    </form>
  );
}

/**
 * Trouve ce que le dernier envoi reproche à un champ.
 *
 * Pour un champ que {@link Champ} ne sait pas faire. À appeler sous `Formulaire`.
 *
 * @param nom - Nom du champ. Pour celui d'une liste, toute sa place : « billets.1.prix ».
 * @returns L'erreur, ou `undefined` s'il convient.
 */
export function useRefus(nom: string) {
  // L'API dit aussi où était le champ : « body.mot_de_passe ». La fin seule ne suffit pas :
  // « body.billets.0.prix » n'est pas le prix de la réservation.
  return useContext(Refus)?.probleme?.erreurs?.find(
    ({ champ }) => champ.replace(/^(?:body|query|path)\./, "") === nom,
  );
}

/**
 * Trouve ce que le dernier envoi reproche aux lignes d'une liste.
 *
 * Pour un écran qui montre la liste d'un bloc, sans un champ par valeur. À appeler sous
 * `Formulaire`.
 *
 * @param nom - Nom de la liste, comme « billets ».
 * @returns Chaque reproche, avec le rang de sa ligne à partir de 1. « billets.0.prix » : la ligne 1.
 */
export function useRefusDesLignes(nom: string) {
  return (useContext(Refus)?.probleme?.erreurs ?? []).flatMap(({ champ, message }) => {
    const [liste, rang] = champ.replace(/^body\./, "").split(".");
    return liste === nom && /^\d+$/.test(rang ?? "") ? [{ rang: Number(rang) + 1, message }] : [];
  });
}

/**
 * Trouve ce que le dernier envoi reproche à une case parmi d'autres.
 *
 * L'API dit alors le rang du choix : « body.allergies.0 ». Cela arrive quand la liste a changé
 * depuis que la page est ouverte.
 *
 * @param nom - Nom de la valeur. Pour celle d'une liste, toute sa place : « soins.1.precautions ».
 * @returns Les erreurs, ou rien si tous les choix conviennent.
 */
function useRefusDesCases(nom: string) {
  return (useContext(Refus)?.probleme?.erreurs ?? []).filter(({ champ }) => {
    const place = champ.replace(/^body\./, "");
    return place.startsWith(`${nom}.`) && /^\d+$/.test(place.slice(nom.length + 1));
  });
}

/**
 * Donne de quoi garder la saisie. À appeler sous `Formulaire`, par un champ dont le code change
 * lui-même la valeur : le navigateur ne le dit alors à personne.
 *
 * @returns La fonction à appeler après chaque changement.
 */
export function useGarde() {
  return useContext(Garde);
}

/**
 * Donne de quoi oublier l'erreur du dernier envoi. À appeler sous `Formulaire`, par un champ qui
 * retire une ligne : l'erreur porte son numéro, et se montrerait sous la suivante.
 *
 * @returns La fonction à appeler avant de retirer la ligne.
 */
export function useOubli() {
  return useContext(Oubli);
}

/** Ce qui relie un champ à son libellé, à son erreur et à son aide. */
interface Attaches {
  id: string;
  name: string;
  "aria-invalid": boolean;
  "aria-describedby": string | undefined;
}

/** Classes communes à tout ce qui se remplit. */
export const ASPECT =
  "h-9 w-full min-w-0 rounded-md border bg-background px-3 text-base outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive sm:text-sm";

/**
 * Libellé, erreur et aide autour d'un champ, quel qu'il soit.
 *
 * @param props - Propriétés du composant.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ.
 * @param props.children - Reçoit les attributs à poser sur le champ, et le rend.
 * @returns Le champ entouré.
 */
export function Entourage({
  nom,
  libelle,
  aide,
  children,
}: {
  nom: string;
  libelle: string;
  aide: string | undefined;
  children: (attaches: Attaches) => ReactNode;
}) {
  const id = useId();
  const refus = useRefus(nom);
  const precisions = [refus && `${id}-refus`, aide && `${id}-aide`].filter(Boolean).join(" ");
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium">
        {libelle}
      </label>
      {children({
        id,
        name: nom,
        "aria-invalid": refus !== undefined,
        "aria-describedby": precisions || undefined,
      })}
      {refus && (
        <p id={`${id}-refus`} className="text-sm text-destructive">
          {refus.message}
        </p>
      )}
      {aide && (
        <p id={`${id}-aide`} className="text-sm text-muted-foreground">
          {aide}
        </p>
      )}
    </div>
  );
}

/**
 * Champ d'un {@link Formulaire}, avec son libellé et son erreur.
 *
 * Un mot de passe reçoit un bouton qui le montre : c'est plus sûr que de le faire
 * taper deux fois.
 *
 * @param props - Tout ce qu'accepte `<input>`, et les réglages ci-dessous.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API : une erreur de l'API
 * retrouve ainsi son champ.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ.
 * @param props.className - Classes à ajouter au champ.
 * @returns Le champ.
 */
export function Champ({
  nom,
  libelle,
  aide,
  className,
  type = "text",
  ...props
}: Omit<ComponentProps<"input">, "name" | "id"> & {
  nom: string;
  libelle: string;
  aide?: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <Entourage nom={nom} libelle={libelle} aide={aide}>
      {(attaches) => (
        <div className="flex gap-2">
          <input
            {...attaches}
            type={visible ? "text" : type}
            className={cn(ASPECT, "read-only:text-muted-foreground", className)}
            {...props}
          />
          {type === "password" && (
            <Button
              variant="outline"
              aria-pressed={visible}
              aria-label="Montrer le mot de passe"
              onClick={() => {
                setVisible(!visible);
              }}
            >
              {visible ? "Cacher" : "Montrer"}
            </Button>
          )}
        </div>
      )}
    </Entourage>
  );
}

/**
 * Champ de plusieurs lignes d'un {@link Formulaire}. Il grandit avec le texte.
 *
 * @param props - Tout ce qu'accepte `<textarea>`, et les réglages ci-dessous.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ.
 * @param props.className - Classes à ajouter au champ.
 * @returns Le champ.
 * @example
 * ```tsx
 * <ChampLong nom="remarque" libelle="Remarque" maxLength={10000} />
 * ```
 */
export function ChampLong({
  nom,
  libelle,
  aide,
  className,
  ...props
}: Omit<ComponentProps<"textarea">, "name" | "id"> & {
  nom: string;
  libelle: string;
  aide?: string;
}) {
  return (
    <Entourage nom={nom} libelle={libelle} aide={aide}>
      {(attaches) => (
        <textarea
          {...attaches}
          rows={4}
          className={cn(ASPECT, "field-sizing-content h-auto max-h-80 min-h-24 py-2", className)}
          {...props}
        />
      )}
    </Entourage>
  );
}

/**
 * Liste déroulante d'un {@link Formulaire}, pour choisir une valeur parmi quelques-unes.
 *
 * @param props - Tout ce qu'accepte `<select>`, et les réglages ci-dessous.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus de la liste.
 * @param props.aide - Précision sous la liste.
 * @param props.options - Les choix : la valeur envoyée, puis le texte montré.
 * @param props.invite - Texte montré tant que rien n'est choisi. Avec « required », la
 * personne doit alors choisir elle-même. Sans lui, le premier choix est déjà fait.
 * @param props.className - Classes à ajouter à la liste.
 * @returns La liste.
 * @example
 * ```tsx
 * <Choix nom="role" libelle="Rôle" invite="Choisissez un rôle" options={[["membre", "Membre"]]} required />
 * ```
 */
export function Choix({
  nom,
  libelle,
  aide,
  options,
  invite,
  className,
  ...props
}: Omit<ComponentProps<"select">, "name" | "id" | "children"> & {
  nom: string;
  libelle: string;
  aide?: string;
  options: (readonly [valeur: string, texte: string])[];
  invite?: string;
}) {
  return (
    <Entourage nom={nom} libelle={libelle} aide={aide}>
      {(attaches) => (
        <select {...attaches} className={cn(ASPECT, className)} {...props}>
          {invite && <option value="">{invite}</option>}
          {options.map(([valeur, texte]) => (
            <option key={valeur} value={valeur}>
              {texte}
            </option>
          ))}
        </select>
      )}
    </Entourage>
  );
}

/**
 * Cases à cocher d'un {@link Formulaire}, réunies sous un titre.
 *
 * Plusieurs groupes peuvent porter le même nom : leurs réponses s'ajoutent.
 *
 * @param props - Propriétés du groupe.
 * @param props.nom - Nom sous lequel lire les cases cochées, avec `donnees.getAll(nom)`.
 * @param props.libelle - Titre du groupe.
 * @param props.options - Les cases : la valeur envoyée, le texte, une précision, « fermee » pour
 * une case que la personne ne peut pas changer, et « suite », montrée tant que la case est cochée.
 * @param props.cochees - Valeurs cochées au départ.
 * @param props.aide - Précision sous le titre.
 * @param props.separees - Vrai pour donner un nom à chaque case : voir {@link PlusieursChoix}.
 * @returns Le groupe.
 * @example
 * ```tsx
 * <Cases nom="jours" libelle="Jours ouverts" options={[{ valeur: "lundi", texte: "Lundi" }]} />
 * ```
 */
export function Cases({
  nom,
  libelle,
  options,
  cochees = [],
  aide,
  separees = false,
}: {
  nom: string;
  libelle: string;
  options: {
    valeur: string;
    texte: string;
    precision?: string | undefined;
    fermee?: boolean;
    suite?: ReactNode;
  }[];
  cochees?: readonly string[];
  aide?: string | undefined;
  separees?: boolean;
}) {
  const id = useId();
  const duChamp = useRefus(nom);
  const [duChoix] = useRefusDesCases(nom);
  const refus = duChamp ?? duChoix;
  const precisions = [refus && `${id}-refus`, aide && `${id}-aide`].filter(Boolean).join(" ");
  return (
    <fieldset className="flex min-w-0 flex-col gap-2" aria-describedby={precisions || undefined}>
      <legend className="mb-2 text-sm font-medium wrap-anywhere">{libelle}</legend>
      {aide && (
        <p id={`${id}-aide`} className="text-sm text-muted-foreground">
          {aide}
        </p>
      )}
      {options.map(({ valeur, texte, precision, fermee = false, suite }, rang) => (
        <div key={valeur} className="group/case flex flex-col gap-2">
          <label className="flex items-start gap-2 text-sm has-disabled:text-muted-foreground">
            <input
              type="checkbox"
              name={separees ? nomDeLaCase(nom, valeur) : nom}
              value={valeur}
              defaultChecked={cochees.includes(valeur)}
              disabled={fermee}
              // Une seule : le curseur y va après un refus.
              aria-invalid={(refus && rang === 0) || undefined}
              className="mt-0.5 size-4 shrink-0 accent-primary"
            />
            <span className="min-w-0 wrap-anywhere">
              {texte}
              {precision && <span className="block text-muted-foreground">{precision}</span>}
            </span>
          </label>
          {suite && <div className="hidden pl-6 group-has-[input:checked]/case:block">{suite}</div>}
        </div>
      ))}
      {refus && (
        <p id={`${id}-refus`} className="text-sm text-destructive">
          {refus.message}
        </p>
      )}
    </fieldset>
  );
}

/**
 * Cases d'un {@link Formulaire} où cocher plusieurs choix d'une même liste, comme les allergies d'un
 * patient. `lireSaisie` les lit avec `plusieurs(LISTE)`.
 *
 * @param props - Propriétés du champ.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Titre des cases.
 * @param props.aide - Précision sous le titre.
 * @param props.options - Les choix : le code du contrat, puis le texte montré.
 * @param props.coches - Codes cochés au départ. Absent ou null : aucun.
 * @returns Les cases.
 * @example
 * ```tsx
 * <PlusieursChoix nom="allergies" libelle="Allergies" options={Object.entries(ALLERGIES)} coches={patient.allergies} />
 * ```
 */
export function PlusieursChoix({
  nom,
  libelle,
  aide,
  options,
  coches,
}: {
  nom: string;
  libelle: string;
  aide?: string;
  options: (readonly [code: string, texte: string])[];
  coches?: readonly string[] | null | undefined;
}) {
  return (
    <Cases
      separees
      nom={nom}
      libelle={libelle}
      aide={aide}
      options={options.map(([valeur, texte]) => ({ valeur, texte }))}
      cochees={coches ?? []}
    />
  );
}

/**
 * Case à cocher seule d'un {@link Formulaire}, pour une question à laquelle on répond par
 * oui ou non. `lireSaisie` la lit avec le genre « oui-non ».
 *
 * @param props - Propriétés de la case.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte à côté de la case.
 * @param props.aide - Précision sous la case.
 * @param props.cochee - Vrai si elle est cochée au départ.
 * @returns La case.
 * @example
 * ```tsx
 * <Coche nom="payee" libelle="Payée" cochee={facture.payee} />
 * ```
 */
export function Coche({
  nom,
  libelle,
  aide,
  cochee = false,
}: {
  nom: string;
  libelle: string;
  aide?: string;
  cochee?: boolean | undefined;
}) {
  const id = useId();
  const refus = useRefus(nom);
  const precisions = [refus && `${id}-refus`, aide && `${id}-aide`].filter(Boolean).join(" ");
  return (
    <div className="flex flex-col gap-1.5">
      <label className="flex items-start gap-2 text-sm font-medium">
        <input
          type="checkbox"
          name={nom}
          defaultChecked={cochee}
          aria-invalid={refus !== undefined}
          aria-describedby={precisions || undefined}
          className="mt-0.5 size-4 shrink-0 accent-primary"
        />
        <span className="min-w-0 wrap-anywhere">{libelle}</span>
      </label>
      {refus && (
        <p id={`${id}-refus`} className="text-sm text-destructive">
          {refus.message}
        </p>
      )}
      {aide && (
        <p id={`${id}-aide`} className="text-sm text-muted-foreground">
          {aide}
        </p>
      )}
    </div>
  );
}
