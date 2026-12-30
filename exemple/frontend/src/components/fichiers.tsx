"use client";

import { type ReactElement, useEffect, useId, useRef, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button, buttonVariants } from "@/components/ui/button";
import { useGarde, useRefus } from "@/components/ui/formulaire";
import type { FichierJoint, ReglesDeFichier } from "@/contrats/commun";
import { envoyerFichier, ErreurApi, lire } from "@/lib/api";
import {
  ecrireFichiers,
  lireFichiers,
  montrerTaille,
  nomDeLEnvoi,
  PAS_PARTI,
  preparer,
  proposer,
} from "@/lib/fichiers";
import { cn } from "@/lib/utils";

/** Un fichier de la liste, qu'il soit déjà parti ou non. */
interface Ligne {
  /** Le distingue des autres dans la page : deux photos peuvent avoir le même nom. */
  cle: string;
  nom: string;
  taille: number;
  /** Donné par l'API, une fois qu'il est parti. */
  id?: string;
  /** Part déjà envoyée, de 0 à 1. */
  part?: number;
  /** Pourquoi il n'est pas parti. */
  raison?: string;
  /** De quoi réessayer, après une coupure. */
  source?: File;
}

/**
 * Champ d'un `Formulaire` qui reçoit des fichiers, comme les trois pages d'une facture scannée.
 *
 * Chaque fichier part dès qu'il est choisi, l'un après l'autre, et la liste garde leur ordre.
 * « Enregistrer » les joint à l'élément. Un fichier jamais enregistré s'efface seul du serveur, un
 * jour plus tard. `lireSaisie` lit ce champ avec le genre « fichiers ».
 *
 * Le nombre, la taille et les genres acceptés viennent de l'API : ils se règlent dans « FICHIERS »,
 * au début du fichier depot.py du module.
 *
 * @param props - Propriétés du champ.
 * @param props.nom - Nom de la valeur, celui du contrat de l'API.
 * @param props.libelle - Texte au-dessus du champ.
 * @param props.aide - Précision sous le champ, avant ce qu'il accepte.
 * @param props.adresse - Où envoyer, comme « /api/factures/fichiers/facture_scannee ».
 * @param props.valeur - Les fichiers déjà joints à l'élément.
 * @returns Le champ.
 * @example
 * ```tsx
 * <ChampFichiers
 *   nom="scan"
 *   libelle="Facture scannée (facultatif)"
 *   adresse="/api/factures/fichiers/scan"
 *   valeur={facture?.joints.scan}
 * />
 * ```
 */
export function ChampFichiers({
  nom,
  libelle,
  aide,
  adresse,
  valeur,
}: {
  nom: string;
  libelle: string;
  aide?: string;
  adresse: string;
  valeur?: readonly FichierJoint[] | null | undefined;
}) {
  const id = useId();
  const refus = useRefus(nom);
  const garder = useGarde();
  const depart = ecrireFichiers(valeur ?? []);
  const garde = useRef<HTMLInputElement>(null);
  const [lignes, setLignes] = useState<Ligne[]>(() => enLignes(depart));
  // La même liste, à jour entre deux affichages : un envoi finit quand il veut.
  const actuelles = useRef(lignes);
  const [regles, setRegles] = useState<ReglesDeFichier>();
  const [panne, setPanne] = useState<string>();
  // Ce qui vient de se passer, pour qui ne voit pas la liste changer.
  const [annonce, setAnnonce] = useState("");
  // Ce qui n'a pas été pris. À part : la fin d'un envoi l'effacerait avant qu'on l'ait lu.
  const [laisses, setLaisses] = useState("");
  const [survole, setSurvole] = useState(false);
  // Les envois se suivent : trois photos ensemble, sur un réseau lent, n'iraient pas plus vite.
  const suite = useRef(Promise.resolve());
  const abandons = useRef(new Map<string, AbortController>());
  const ouvert = useRef(true);

  /**
   * Change la liste, et ce que le formulaire en garde.
   *
   * @param changer - Donne la nouvelle liste d'après l'ancienne.
   */
  function changer(changer: (avant: Ligne[]) => Ligne[]) {
    actuelles.current = changer(actuelles.current);
    setLignes(actuelles.current);
    if (!garde.current) return;
    // Ceux qui ne sont pas partis aussi : un brouillon retrouvé dit ainsi qu'ils manquent.
    const texte = ecrireFichiers(
      actuelles.current.map((ligne) => ({ ...ligne, id: ligne.id ?? "" })),
    );
    if (texte === garde.current.value) return;
    garde.current.value = texte;
    garder();
  }

  /**
   * Change une seule ligne.
   *
   * @param cle - Laquelle.
   * @param apres - Ce qui change.
   */
  function noter(cle: string, apres: Partial<Ligne>) {
    changer((avant) => avant.map((ligne) => (ligne.cle === cle ? { ...ligne, ...apres } : ligne)));
  }

  /**
   * Note pourquoi un fichier n'est pas parti, et le dit.
   *
   * @param cle - Sa ligne.
   * @param source - Le fichier.
   * @param raison - Pourquoi, écrit pour la personne.
   * @param passager - Vrai si réessayer peut suffire.
   */
  function refuser(cle: string, source: File, raison: string, passager = false) {
    // Retiré entre-temps : il n'y a plus rien à en dire.
    if (!actuelles.current.some((ligne) => ligne.cle === cle)) return;
    noter(cle, { raison, ...(passager && { source }) });
    setAnnonce(`« ${source.name} » n'est pas parti : ${raison}`);
  }

  /** Remet le curseur sur le champ : le bouton cliqué disparaît, et l'emporterait avec lui. */
  function reprendreLeCurseur() {
    document.getElementById(id)?.focus();
  }

  /** Demande à l'API ce que le champ accepte. */
  async function demanderLesRegles() {
    setPanne(undefined);
    try {
      setRegles(await lire<ReglesDeFichier>(adresse));
    } catch (erreur) {
      if (!(erreur instanceof ErreurApi)) throw erreur;
      setPanne(erreur.message);
    }
  }

  useEffect(() => {
    const abandon = new AbortController();
    lire<ReglesDeFichier>(adresse, abandon.signal).then(setRegles, (erreur: unknown) => {
      if (!abandon.signal.aborted) setPanne(erreur instanceof ErreurApi ? erreur.message : "");
    });
    return () => {
      abandon.abort();
    };
  }, [adresse]);

  useEffect(() => {
    const champ = garde.current;
    const enCours = abandons.current;
    ouvert.current = true;
    /** Reprend la liste que le formulaire vient de remettre dans le champ. */
    const relire = () => {
      for (const envoi of enCours.values()) envoi.abort();
      actuelles.current = enLignes(champ?.value ?? "");
      setLignes(actuelles.current);
    };
    // Un brouillon retrouvé : le formulaire l'a écrit juste avant.
    if (champ && champ.value !== champ.defaultValue) relire();
    // « Repartir de zéro ». L'événement passe avant que les champs ne changent.
    const repartir = () => setTimeout(relire);
    const formulaire = champ?.form;
    formulaire?.addEventListener("reset", repartir);
    return () => {
      formulaire?.removeEventListener("reset", repartir);
      // La fenêtre se ferme : rien ne montrera la fin de ces envois, ni celle des suivants.
      ouvert.current = false;
      for (const envoi of enCours.values()) envoi.abort();
    };
  }, []);

  /**
   * Envoie un fichier de la liste.
   *
   * @param cle - Sa ligne.
   * @param source - Le fichier choisi.
   * @param permis - Ce que le champ accepte.
   */
  async function partir(cle: string, source: File, permis: ReglesDeFichier) {
    // Retiré avant son tour, ou fenêtre fermée.
    if (!ouvert.current || !actuelles.current.some((ligne) => ligne.cle === cle)) return;
    const abandon = new AbortController();
    abandons.current.set(cle, abandon);
    try {
      const pret = await preparer(source, permis);
      if ("raison" in pret) {
        refuser(cle, source, pret.raison);
        return;
      }
      const joint = await envoyerFichier<FichierJoint>(adresse, pret.fichier, {
        avancer: (part) => {
          noter(cle, { part });
        },
        signal: abandon.signal,
      });
      noter(cle, { id: joint.id, nom: joint.nom, taille: joint.taille });
      setAnnonce(`« ${joint.nom} » est envoyé.`);
    } catch (erreur) {
      const connue = erreur instanceof ErreurApi ? erreur : undefined;
      // Une faute du code. La relancer bloquerait les fichiers suivants, sans rien dire à personne.
      if (!connue) console.error(erreur);
      // Sans réponse de l'API, ou si elle manquait de place un instant, réessayer peut suffire.
      const status = connue?.probleme?.status ?? 0;
      const passager = status === 0 || status === 408 || status >= 429;
      refuser(cle, source, connue?.message ?? "L'envoi n'a pas pu se faire.", passager);
    } finally {
      abandons.current.delete(cle);
    }
  }

  /**
   * Met un envoi à la suite des autres.
   *
   * @param cle - Sa ligne.
   * @param source - Le fichier.
   * @param permis - Ce que le champ accepte.
   */
  function programmer(cle: string, source: File, permis: ReglesDeFichier) {
    suite.current = suite.current.then(() => partir(cle, source, permis));
  }

  /**
   * Ajoute des fichiers à la liste, et les envoie.
   *
   * @param choisis - Les fichiers, dans l'ordre où la personne les a donnés.
   */
  function ajouter(choisis: File[]) {
    if (choisis.length === 0) return;
    if (!regles) {
      setLaisses("Rien n'a été ajouté : ce champ n'est pas encore prêt.");
      return;
    }
    const place = regles.nombre - actuelles.current.length;
    const pris = choisis.slice(0, Math.max(0, place));
    const nouvelles = pris.map((source) => ({
      source,
      ligne: { cle: nouvelleLigne(), nom: source.name, taille: source.size, part: 0 },
    }));
    changer((avant) => [...avant, ...nouvelles.map(({ ligne }) => ligne)]);
    const trop = choisis.length - pris.length;
    setLaisses(
      trop > 0
        ? `${montrerNombre(regles.nombre)} au plus : ${montrerNombre(trop)} de trop, pas ajouté${trop > 1 ? "s" : ""}.`
        : "",
    );
    for (const { source, ligne } of nouvelles) programmer(ligne.cle, source, regles);
  }

  /**
   * Retire un fichier de la liste, et arrête son envoi.
   *
   * @param ligne - Lequel.
   */
  function retirer(ligne: Ligne) {
    abandons.current.get(ligne.cle)?.abort();
    changer((avant) => avant.filter(({ cle }) => cle !== ligne.cle));
    setLaisses("");
    setAnnonce(`« ${ligne.nom} » est retiré.`);
    reprendreLeCurseur();
  }

  const plein = regles !== undefined && lignes.length >= regles.nombre;
  const prend = regles !== undefined && !plein;
  const photographie = regles?.genres.some(({ mime }) => mime === "image/jpeg");
  const accepte = regles && (plein ? `${montrerNombre(regles.nombre)} au plus.` : dire(regles));
  const proprietes = {
    type: "file",
    className: "peer sr-only",
    // Et non « disabled » : le curseur ne pourrait pas y revenir après un refus ou un retrait.
    "aria-disabled": !prend,
    onClick: (evenement: React.MouseEvent) => {
      if (!prend) evenement.preventDefault();
    },
    onChange: (evenement: React.ChangeEvent<HTMLInputElement>) => {
      ajouter([...(evenement.target.files ?? [])]);
      // Sinon, choisir de nouveau le même fichier ne dirait rien à la page.
      evenement.target.value = "";
    },
  } as const;

  return (
    <div
      className={cn("flex flex-col gap-1.5 rounded-md", survole && "ring-[3px] ring-ring/50")}
      onDragOver={(evenement) => {
        if (!evenement.dataTransfer.types.includes("Files")) return;
        // Sans cela, le navigateur ouvrirait le fichier à la place de la page.
        evenement.preventDefault();
        setSurvole(true);
      }}
      onDragLeave={() => {
        setSurvole(false);
      }}
      onDrop={(evenement) => {
        evenement.preventDefault();
        setSurvole(false);
        ajouter([...evenement.dataTransfer.files]);
      }}
    >
      <label htmlFor={id} className="text-sm font-medium">
        {libelle}
      </label>
      {/* « hidden » et non type="hidden" : un brouillon garde ainsi la liste. */}
      <input ref={garde} name={nom} type="text" hidden defaultValue={depart} />
      <input name={nomDeLEnvoi(nom)} type="hidden" value={empecher(lignes)} />
      {lignes.length > 0 && (
        <ul className="flex flex-col divide-y rounded-md border text-sm">
          {lignes.map((ligne) => (
            <li key={ligne.cle} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
              <span className="min-w-0 flex-1 basis-40 wrap-anywhere">
                {ligne.nom}{" "}
                <span className="text-muted-foreground">{montrerTaille(ligne.taille)}</span>
              </span>
              {ligne.raison && ligne.source && regles && (
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Réessayer ${ligne.nom}`}
                  onClick={() => {
                    const { cle, source } = ligne;
                    changer((avant) =>
                      avant.map((autre) =>
                        autre.cle === cle
                          ? { cle, nom: autre.nom, taille: autre.taille, part: 0 }
                          : autre,
                      ),
                    );
                    if (source) programmer(cle, source, regles);
                    reprendreLeCurseur();
                  }}
                >
                  Réessayer
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                aria-label={`Retirer ${ligne.nom}`}
                onClick={() => {
                  retirer(ligne);
                }}
              >
                Retirer
              </Button>
              {!ligne.id && !ligne.raison && (
                <progress
                  // Tout est parti, et l'antivirus lit : la barre ne sait plus où elle en est.
                  value={ligne.part === 1 ? undefined : (ligne.part ?? 0)}
                  aria-label={`Envoi de ${ligne.nom}`}
                  className="h-1.5 w-full accent-primary"
                />
              )}
              {ligne.raison && (
                <span className="w-full wrap-anywhere text-destructive">{ligne.raison}</span>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <span>
          <input
            {...proprietes}
            id={id}
            multiple={regles !== undefined && regles.nombre > 1}
            accept={regles && proposer(regles)}
            aria-invalid={refus !== undefined}
            aria-describedby={
              cn(refus && `${id}-refus`, aide && `${id}-aide`, accepte && `${id}-accepte`) ||
              undefined
            }
          />
          <Etiquette pour={id} active={prend}>
            {regles?.nombre === 1 ? "Choisir un fichier" : "Choisir des fichiers"}
          </Etiquette>
        </span>
        {photographie && (
          // Un téléphone ou une tablette : un ordinateur n'ouvrirait que ses dossiers.
          <span className="hidden pointer-coarse:inline">
            <input {...proprietes} id={`${id}-photo`} accept="image/jpeg" capture="environment" />
            <Etiquette pour={`${id}-photo`} active={prend}>
              Prendre une photo
            </Etiquette>
          </span>
        )}
      </div>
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
      {accepte && (
        <p id={`${id}-accepte`} className="text-sm text-muted-foreground">
          {accepte}
        </p>
      )}
      {panne !== undefined && (
        <>
          <Alerte genre="erreur">Aucun fichier ne peut être ajouté pour le moment. {panne}</Alerte>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              reprendreLeCurseur();
              void demanderLesRegles();
            }}
          >
            Réessayer
          </Button>
        </>
      )}
      {/* Toujours dans la page : un lecteur d'écran ne lit que ce qui y change. */}
      <p role="status" className={cn("text-sm text-muted-foreground", !laisses && "-mt-1.5")}>
        {laisses && `${laisses} `}
        <span className="sr-only">{annonce}</span>
      </p>
    </div>
  );
}

/**
 * Texte qui se clique comme un bouton, et ouvre le choix d'un fichier. Le vrai champ est juste
 * avant, caché aux yeux mais pas au clavier : le navigateur l'écrirait dans sa langue.
 *
 * @param props - Propriétés du texte.
 * @param props.pour - Identifiant du champ.
 * @param props.active - Faux s'il ne prend rien pour le moment.
 * @param props.children - Le texte.
 * @returns Le texte.
 */
export function Etiquette({
  pour,
  active,
  children,
}: {
  pour: string;
  active: boolean;
  children: string;
}) {
  return (
    <label
      htmlFor={pour}
      className={cn(
        buttonVariants({ variant: "outline", size: "sm" }),
        "peer-focus-visible:ring-[3px] peer-focus-visible:ring-ring/50",
        active ? "cursor-pointer" : "pointer-events-none opacity-50",
      )}
    >
      {children}
    </label>
  );
}

/**
 * Montre les fichiers d'un élément dans une liste : un trombone, et de quoi les ouvrir.
 *
 * @param fichiers - Les fichiers, tels que l'API les donne. `null` : la personne ne peut pas les voir.
 * @param adresse - Où les ouvrir, comme « /api/factures/12/fichiers/scan ». Absente : leurs noms
 * seuls, comme pour un élément de la corbeille.
 * @returns De quoi remplir une ligne, ou `null` s'il n'y en a pas : la ligne ne montre alors rien.
 * @example
 * ```tsx
 * details: [
 *   ["Facture scannée", montrerFichiers(f.joints.scan, `/api/factures/${f.id}/fichiers/scan`)],
 * ]
 * ```
 */
export function montrerFichiers(
  fichiers: readonly FichierJoint[] | null | undefined,
  adresse?: string,
): ReactElement | null {
  const [premier, ...autres] = fichiers ?? [];
  if (!premier) return null;
  if (autres.length === 0) return <Fichier fichier={premier} adresse={adresse} trombone />;
  return (
    <details className="inline-block align-top">
      <summary className="cursor-pointer underline-offset-4 hover:underline">
        <Trombone /> {montrerNombre(autres.length + 1)}
      </summary>
      <ol className="flex list-inside list-decimal flex-col gap-1 pt-1">
        {[premier, ...autres].map((fichier) => (
          <li key={fichier.id}>
            <Fichier fichier={fichier} adresse={adresse} />
          </li>
        ))}
      </ol>
    </details>
  );
}

/**
 * Lien qui ouvre un fichier dans un autre onglet, ou le télécharge si le navigateur ne sait pas le
 * montrer.
 *
 * @param props - Propriétés du lien.
 * @param props.fichier - Le fichier.
 * @param props.adresse - Où sont ceux de l'élément. Absente : le nom, sans lien.
 * @param props.trombone - Vrai pour le faire précéder d'un trombone.
 * @returns Le lien.
 */
function Fichier({
  fichier,
  adresse,
  trombone = false,
}: {
  fichier: FichierJoint;
  adresse: string | undefined;
  trombone?: boolean;
}) {
  return (
    <span className="wrap-anywhere">
      {/* Hors du lien : sinon l'espace qui le suit serait soulignée. */}
      {trombone && <Trombone />}{" "}
      {adresse === undefined ? (
        fichier.nom
      ) : (
        <a
          href={`${adresse}/${fichier.id}`}
          target="_blank"
          rel="noreferrer"
          title={montrerTaille(fichier.taille)}
          className="underline underline-offset-4"
        >
          {fichier.nom}
        </a>
      )}
    </span>
  );
}

/**
 * Trombone, caché aux lecteurs d'écran.
 *
 * @returns Le dessin.
 */
function Trombone() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
      className="inline size-4"
    >
      <path d="M17 7v9a5 5 0 0 1-10 0V6a3.5 3.5 0 0 1 7 0v9.5a2 2 0 0 1-4 0V8" />
    </svg>
  );
}

/**
 * Met dans la liste les fichiers qu'un formulaire a gardés. La page ne peut pas reprendre seule
 * ceux qui n'étaient pas partis : le navigateur ne les lui redonne pas.
 *
 * @param texte - Ce que {@link ecrireFichiers} a écrit.
 * @returns Leurs lignes.
 */
function enLignes(texte: string): Ligne[] {
  return lireFichiers(texte).map(({ id, nom, taille }) => ({
    cle: nouvelleLigne(),
    nom,
    taille,
    ...(id ? { id } : { raison: "Pas envoyé : retirez-le, puis choisissez-le de nouveau." }),
  }));
}

/** Nombre de lignes déjà faites. */
let faites = 0;

/**
 * Donne à une ligne ce qui la distingue des autres.
 *
 * @returns Un texte qui ne resservira pas.
 */
function nouvelleLigne(): string {
  faites += 1;
  return String(faites);
}

/**
 * Dit ce qui empêche d'enregistrer. Sans cela, un fichier encore en route serait perdu en silence.
 *
 * @param lignes - La liste.
 * @returns La raison, ou un texte vide.
 */
function empecher(lignes: readonly Ligne[]): string {
  if (lignes.some(({ raison }) => raison !== undefined)) {
    return PAS_PARTI;
  }
  return lignes.every(({ id }) => id !== undefined)
    ? ""
    : "Attendez la fin de l'envoi des fichiers.";
}

/** Genres que la page réunit sous un seul mot, quand le champ les accepte tous. */
const FAMILLES: readonly [nom: string, mimes: readonly string[]][] = [
  ["photo", ["image/jpeg", "image/png", "image/webp"]],
  [
    "Word",
    [
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "application/vnd.oasis.opendocument.text",
    ],
  ],
  [
    "Excel",
    [
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "application/vnd.oasis.opendocument.spreadsheet",
    ],
  ],
  ["texte", ["text/plain", "text/csv"]],
];

/**
 * Dit ce qu'un champ accepte. `ReglesDeFichier`, dans internal/module/reglesfichier.go, écrit la
 * même phrase pour la page « Aide ».
 *
 * @param regles - Ses limites.
 * @returns Par exemple « PDF ou photo, 5 Mo au plus par fichier, 2 fichiers au plus. »
 */
function dire(regles: ReglesDeFichier): string {
  const mimes = regles.genres.map(({ mime }) => mime);
  const entieres = FAMILLES.filter(([, siens]) => siens.every((mime) => mimes.includes(mime)));
  const noms = new Set(
    regles.genres.map(
      ({ nom, mime }) => entieres.find(([, siens]) => siens.includes(mime))?.[0] ?? nom,
    ),
  );
  const genres = new Intl.ListFormat("fr", { type: "disjunction" }).format(noms);
  const debut = `${genres.charAt(0).toUpperCase()}${genres.slice(1)}, ${montrerTaille(regles.taille)} au plus`;
  return regles.nombre > 1
    ? `${debut} par fichier, ${montrerNombre(regles.nombre)} au plus.`
    : `${debut}.`;
}

/**
 * Écrit un nombre de fichiers.
 *
 * @param nombre - Combien.
 * @returns Par exemple « 3 fichiers ».
 */
function montrerNombre(nombre: number): string {
  return `${String(nombre)} fichier${nombre > 1 ? "s" : ""}`;
}
