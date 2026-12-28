"use client";

import { useId, useRef, useState } from "react";

import { Etiquette } from "@/components/fichiers";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import type { ControleDImport, ImportFait, RefusDImport } from "@/contrats/commun";
import { envoyerFichier, ErreurApi, nouvelleCle, telecharger } from "@/lib/api";
import { montrerEntier } from "@/lib/champs";

/** Le fichier choisi, et ce que l'API en dit. */
interface Choisi {
  fichier: File;
  /** Numéro de l'ajout : le même fichier, renvoyé après une coupure, ne s'ajoute qu'une fois. */
  cle: string;
  controle: ControleDImport;
}

/**
 * Fenêtre qui ajoute à une liste ce que contient un fichier Excel.
 *
 * Le fichier est d'abord contrôlé, sans rien enregistrer : la fenêtre dit combien d'éléments sont
 * prêts, et montre chaque case à corriger. Rien n'est ajouté avant que la personne ne dise oui, et
 * tout l'est alors, ou rien.
 *
 * L'API a pour cela trois adresses : `POST adresse/modele`, `POST adresse/controle` et `POST adresse`.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.adresse - Adresse de l'import, comme « /api/seances/import ».
 * @param props.titre - Nom de la liste.
 * @param props.fermer - Retire la fenêtre. Elle reçoit la phrase qui dit ce qui a été ajouté.
 * @returns La fenêtre.
 * @example
 * ```tsx
 * {ouverte?.genre === "import" && (
 *   <FenetreDImport adresse="/api/seances/import" titre="Séances" fermer={fermer} />
 * )}
 * ```
 */
export function FenetreDImport({
  adresse,
  titre,
  fermer,
}: {
  adresse: string;
  titre: string;
  fermer: (annonce?: string) => void;
}) {
  const id = useId();
  const modele = useGeste();
  const geste = useGeste();
  const [choisi, setChoisi] = useState<Choisi>();
  const [ajout, setAjout] = useState(false);
  const [survole, setSurvole] = useState(false);
  const lecture = useRef<AbortController>(null);
  const pret = choisi !== undefined && choisi.controle.refus_en_tout === 0;

  /**
   * Fait contrôler un fichier.
   *
   * @param source - Le fichier choisi.
   */
  async function controler(source: File) {
    setChoisi(undefined);
    let fichier: File;
    try {
      // Lu une fois pour toutes : ce qui sera ajouté est ce qui a été contrôlé, même si la personne
      // l'enregistre de nouveau dans son tableur entre les deux.
      fichier = new File([await source.arrayBuffer()], source.name, { type: source.type });
    } catch (cause) {
      const raison = "Ce fichier ne s'ouvre pas. Fermez-le dans votre tableur, puis recommencez.";
      throw new ErreurApi(raison, undefined, { cause });
    }
    lecture.current = new AbortController();
    const { signal } = lecture.current;
    const controle = await envoyerFichier<ControleDImport>(`${adresse}/controle`, fichier, {
      signal,
    });
    setChoisi({ fichier, cle: nouvelleCle(), controle });
  }

  /**
   * Lance le contrôle d'un fichier, s'il y en a un.
   *
   * @param source - Le fichier choisi.
   */
  function prendre(source: File | undefined) {
    if (!source) return;
    geste.faire(() => controler(source));
  }

  /**
   * Ajoute ce que contient le fichier.
   *
   * @param pris - Le fichier contrôlé.
   */
  async function ajouter({ fichier, cle }: Choisi) {
    setAjout(true);
    try {
      const { ajoutes } = await envoyerFichier<ImportFait>(adresse, fichier, { cle });
      fermer(ajoutes > 1 ? `${montrerEntier(ajoutes)} éléments ajoutés.` : "1 élément ajouté.");
    } finally {
      setAjout(false);
    }
  }

  /** Ferme la fenêtre, sauf pendant l'ajout : la personne ne saurait pas s'il a réussi. */
  function renoncer() {
    if (ajout) return;
    lecture.current?.abort();
    fermer();
  }

  return (
    <Fenetre titre={`Importer dans « ${titre} »`} large fermer={renoncer}>
      <div className="flex flex-col items-start gap-2 text-sm">
        <p>
          Partez du modèle : il a les bonnes colonnes et dit quoi y écrire. Un fichier que vous avez
          déjà convient aussi, s&apos;il porte les mêmes titres.
        </p>
        <Button
          variant="outline"
          aria-disabled={modele.occupe}
          onClick={() => {
            modele.faire(() => telecharger(`${adresse}/modele`, {}, `${titre} à remplir.xlsx`));
          }}
        >
          Télécharger le modèle
        </Button>
        {modele.erreur && <Alerte genre="erreur">{modele.erreur}</Alerte>}
      </div>
      <div
        className={`flex flex-col gap-1.5 rounded-md ${survole ? "ring-[3px] ring-ring/50" : ""}`}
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
          prendre(evenement.dataTransfer.files[0]);
        }}
      >
        <label htmlFor={id} className="text-sm font-medium">
          Fichier rempli
        </label>
        <span>
          <input
            id={id}
            type="file"
            className="peer sr-only"
            accept=".xlsx"
            aria-describedby={`${id}-aide`}
            aria-disabled={geste.occupe}
            onClick={(evenement) => {
              if (geste.occupe) evenement.preventDefault();
            }}
            onChange={(evenement) => {
              prendre(evenement.target.files?.[0]);
              // Sinon, choisir de nouveau le même fichier, une fois corrigé, ne dirait rien.
              evenement.target.value = "";
            }}
          />
          <Etiquette pour={id} active={!geste.occupe}>
            Choisir un fichier
          </Etiquette>
        </span>
        <p id={`${id}-aide`} className="text-sm text-muted-foreground">
          Excel « .xlsx », 5 Mo au plus. Rien n&apos;est ajouté avant votre accord.
        </p>
      </div>
      <div role="status" className="flex flex-col gap-3 text-sm">
        {geste.occupe && (
          <p>
            {ajout
              ? "Ajout en cours. Un gros fichier peut demander quelques minutes : gardez cette page ouverte."
              : "Lecture du fichier…"}
          </p>
        )}
        {choisi && !ajout && <Resultat nom={choisi.fichier.name} controle={choisi.controle} />}
      </div>
      {geste.erreur && <Alerte genre="erreur">{geste.erreur}</Alerte>}
      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="outline" aria-disabled={ajout} onClick={renoncer}>
          Annuler
        </Button>
        {pret && (
          <Button
            aria-disabled={geste.occupe}
            onClick={() => {
              geste.faire(() => ajouter(choisi));
            }}
          >
            {choisi.controle.prets > 1
              ? `Ajouter les ${montrerEntier(choisi.controle.prets)} éléments`
              : "Ajouter cet élément"}
          </Button>
        )}
      </div>
    </Fenetre>
  );
}

/**
 * Ce que l'API dit d'un fichier.
 *
 * @param props - Propriétés du résultat.
 * @param props.nom - Nom du fichier.
 * @param props.controle - Le contrôle.
 * @returns Combien d'éléments sont prêts, ce qu'il faut corriger, et ce qu'il vaut mieux savoir.
 */
function Resultat({ nom, controle }: { nom: string; controle: ControleDImport }) {
  const { prets, a_corriger, refus, refus_en_tout, remarques } = controle;
  const reste = refus_en_tout - refus.length;
  return (
    <>
      <p className="font-medium wrap-anywhere">
        {nom} : {accorder(prets, "élément prêt", "éléments prêts")}
        {a_corriger > 0 && `, ${montrerEntier(a_corriger)} à corriger`}.
      </p>
      {refus.length > 0 && (
        <>
          <p>Corrigez votre fichier, enregistrez-le, puis choisissez-le de nouveau.</p>
          <ul
            // Le clavier doit pouvoir faire défiler une longue liste.
            tabIndex={0}
            aria-label="À corriger"
            className="flex max-h-72 flex-col divide-y overflow-y-auto rounded-md border"
          >
            {refus.map((faute, rang) => (
              <li key={rang} className="flex flex-col gap-0.5 px-3 py-2 wrap-anywhere">
                <span className="font-medium">{situer(faute)}</span>
                <span>{faute.raison}</span>
              </li>
            ))}
          </ul>
          {reste > 0 && <p>Et {accorder(reste, "autre", "autres")}, plus bas dans le fichier.</p>}
        </>
      )}
      {remarques.length > 0 && (
        <ul className="flex list-disc flex-col gap-1 pl-5 text-muted-foreground">
          {remarques.map((remarque) => (
            <li key={remarque} className="wrap-anywhere">
              {remarque}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/**
 * Dit où est une faute, comme le tableur le montre.
 *
 * @param faute - La faute.
 * @returns La feuille, puis la ligne et la colonne s'il y en a.
 */
function situer({ feuille, ligne, colonne }: RefusDImport): string {
  return [
    feuille,
    ligne === null ? null : `ligne ${String(ligne)}`,
    colonne === null ? null : `colonne « ${colonne} »`,
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * Écrit un nombre avec ce qu'il compte.
 *
 * @param nombre - Le nombre.
 * @param singulier - Pour zéro ou un.
 * @param pluriel - À partir de deux.
 * @returns Comme « 48 éléments prêts ».
 */
function accorder(nombre: number, singulier: string, pluriel: string): string {
  return `${montrerEntier(nombre)} ${nombre > 1 ? pluriel : singulier}`;
}
