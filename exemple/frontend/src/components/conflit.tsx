"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Formulaire, useRefus, useRefusDesLignes } from "@/components/ui/formulaire";
import type { Suivi } from "@/contrats/commun";
import { envoyer, ErreurApi, lire, MODIFIE } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";

/**
 * Un champ prêt à lire : son nom dans le contrat, son libellé et sa valeur. `cle` est à comparer à
 * la place du texte, quand deux valeurs différentes se lisent pareil : deux clients de même nom.
 */
export type ChampMontre<Saisie> = readonly [
  nom: keyof Saisie & string,
  libelle: string,
  texte: string,
  cle?: string,
];

/** Un élément enregistré : ses champs, son identifiant, sa version, et qui l'a changé si on le sait. */
type Enregistre<Saisie> = Saisie & { id: string; version: number; suivi?: Suivi };

/** Les trois versions d'un élément quand deux personnes l'ont changé. */
interface Conflit<Saisie> {
  /** Ce que la personne avait sous les yeux en commençant. */
  depart: Enregistre<Saisie>;
  /** Ce qu'elle veut enregistrer. */
  mienne: Saisie;
  /** Ce qui a été enregistré entre-temps. */
  actuelle: Enregistre<Saisie>;
}

/**
 * Enregistre un élément modifié, sans jamais effacer en silence le travail d'un autre.
 *
 * L'API refuse d'écrire si l'élément a changé depuis qu'il a été lu. La fenêtre montre alors
 * chaque champ différent, et la personne choisit ce qu'il faut garder.
 *
 * @typeParam Saisie - Ce que l'API reçoit, d'après le contrat.
 * @param props - Réglages.
 * @param props.adresse - Route des éléments, comme « /api/factures ».
 * @param props.element - L'élément à modifier, tel qu'il a été lu. Absent pour un ajout.
 * @param props.montrer - Donne les champs d'une saisie, prêts à lire.
 * @param props.fini - Appelée quand tout est enregistré.
 * @param props.reprendre - Change une valeur enregistrée en valeur à envoyer, si leur forme n'est
 * pas la même : les lignes d'un élément portent le nom de ce qu'elles désignent, et l'API n'en veut
 * pas. Absent : elle s'envoie telle quelle.
 * @returns `modifier`, à appeler avec la saisie ; `conflit`, à montrer à la place du
 * formulaire, ou `undefined` s'il n'y en a pas.
 * @example
 * ```tsx
 * const { modifier, conflit } = useModification<FactureSaisie>({
 *   adresse: "/api/factures",
 *   element,
 *   montrer: (facture) => [["numero", "Numéro", facture.numero]],
 *   fini: () => fermer("C'est enregistré."),
 * });
 * return conflit ?? <Formulaire …/>;
 * ```
 */
export function useModification<Saisie extends object>({
  adresse,
  element,
  montrer,
  fini,
  reprendre = (enregistre) => enregistre,
}: {
  adresse: string;
  element: Enregistre<Saisie> | undefined;
  montrer: (valeurs: Saisie) => ChampMontre<Saisie>[];
  fini: () => void;
  reprendre?: (enregistre: Enregistre<Saisie>) => Saisie;
}): { modifier: (saisie: Saisie) => Promise<void>; conflit: ReactNode } {
  const [conflit, setConflit] = useState<Conflit<Saisie>>();

  /**
   * Enregistre une saisie faite à partir d'une version de l'élément.
   *
   * @param depart - La version que la personne avait sous les yeux.
   * @param mienne - Sa saisie.
   */
  async function enregistrer(depart: Enregistre<Saisie>, mienne: Saisie) {
    const chemin = `${adresse}/${depart.id}`;
    try {
      await envoyer("PUT", `${chemin}?version=${String(depart.version)}`, mienne);
    } catch (refus) {
      if (!(refus instanceof ErreurApi) || refus.probleme?.type !== MODIFIE) throw refus;
      const actuelle = await lire<Enregistre<Saisie>>(chemin);
      // Les mêmes valeurs : c'est notre propre envoi, dont la réponse s'était perdue.
      if (differents(montrer, mienne, actuelle).length > 0) {
        setConflit({ depart, mienne, actuelle });
        return;
      }
    }
    fini();
  }

  return {
    modifier: async (saisie) => {
      if (element) await enregistrer(element, saisie);
    },
    conflit: conflit && (
      <ChoixDuConflit
        // Un autre conflit peut suivre le premier : ses choix repartent de zéro.
        key={conflit.actuelle.version}
        {...conflit}
        montrer={montrer}
        reprendre={reprendre}
        enregistrer={(choisie) => enregistrer(conflit.actuelle, choisie)}
      />
    ),
  };
}

/**
 * Trouve les champs qui ne se lisent pas pareil dans deux saisies.
 *
 * @param montrer - Donne les champs, prêts à lire. Comparer ce qui se lit évite de voir une
 * différence entre « 12.5 » et « 12.50 ».
 * @param une - Une saisie.
 * @param autre - Une autre.
 * @returns Les noms des champs.
 */
function differents<Saisie>(
  montrer: (valeurs: Saisie) => ChampMontre<Saisie>[],
  une: Saisie,
  autre: Saisie,
): (keyof Saisie & string)[] {
  const textes = new Map(montrer(autre).map(([nom, , texte, cle]) => [nom, cle ?? texte]));
  return montrer(une)
    .filter(([nom, , texte, cle]) => textes.get(nom) !== (cle ?? texte))
    .map(([nom]) => nom);
}

/**
 * Dit qui a changé l'élément entre-temps.
 *
 * @param suivi - Ce que la base a noté. Absent : la table ne suit pas ses changements.
 * @param avant - Ce qu'elle avait noté quand la personne a ouvert l'élément. Le même moment :
 * le changement vient d'une migration, et le dernier auteur n'y est pour rien.
 * @returns Le début d'une phrase.
 */
function dire(suivi: Suivi | undefined, avant: Suivi | undefined): string {
  if (!suivi?.modifie_le || suivi.modifie_le === avant?.modifie_le) {
    return "Quelqu'un a modifié cet élément";
  }
  const moment = montrerMoment(suivi.modifie_le);
  return `${suivi.modifie_par ?? "L'application"} a modifié cet élément ${moment},`;
}

/**
 * Demande, pour chaque champ différent, quelle valeur garder.
 *
 * Un champ que la personne n'a pas touché propose la valeur de l'autre ; les autres, la
 * sienne.
 *
 * @param props - Les trois versions, et :
 * @param props.montrer - Donne les champs, prêts à lire.
 * @param props.reprendre - Change l'élément enregistré en saisie à envoyer.
 * @param props.enregistrer - Enregistre la saisie choisie.
 * @returns Les choix, dans un formulaire.
 */
function ChoixDuConflit<Saisie extends object>({
  depart,
  mienne,
  actuelle,
  montrer,
  reprendre,
  enregistrer,
}: {
  depart: Enregistre<Saisie>;
  mienne: Saisie;
  actuelle: Enregistre<Saisie>;
  montrer: (valeurs: Saisie) => ChampMontre<Saisie>[];
  reprendre: (enregistre: Enregistre<Saisie>) => Saisie;
  enregistrer: (choisie: Saisie) => Promise<void>;
}) {
  const choix = useRef<HTMLDivElement>(null);
  const aChoisir = differents(montrer, mienne, actuelle);
  const touches = differents(montrer, mienne, depart);
  const autres = new Map(montrer(actuelle).map(([nom, , texte]) => [nom, texte]));

  // Le formulaire où était le curseur vient de disparaître.
  useEffect(() => {
    choix.current?.querySelector<HTMLElement>("input:checked")?.focus();
  }, []);

  return (
    <div ref={choix} className="flex flex-col gap-4">
      <Alerte genre="erreur">
        {dire(actuelle.suivi, depart.suivi)} pendant que vous l&apos;écriviez. Rien n&apos;est
        encore enregistré : choisissez ce qu&apos;il faut garder.
      </Alerte>
      <Formulaire
        bouton="Enregistrer ces choix"
        envoyer={(valeurs) => {
          const choisie = { ...mienne };
          const reprise = reprendre(actuelle);
          for (const nom of aChoisir) {
            if (valeurs[nom] === "actuelle") choisie[nom] = reprise[nom];
          }
          return enregistrer(choisie);
        }}
      >
        {montrer(mienne)
          .filter(([nom]) => aChoisir.includes(nom))
          .map(([nom, libelle, texte]) => (
            <Choix
              key={nom}
              nom={nom}
              libelle={libelle}
              mienne={texte}
              actuelle={autres.get(nom) ?? ""}
              garderMienne={touches.includes(nom)}
            />
          ))}
      </Formulaire>
    </div>
  );
}

/**
 * Les deux valeurs d'un champ, dont une seule sera gardée.
 *
 * @param props - Propriétés du choix.
 * @param props.nom - Nom du champ dans le contrat.
 * @param props.libelle - Son libellé.
 * @param props.mienne - Ce que la personne a écrit.
 * @param props.actuelle - Ce qui a été enregistré entre-temps.
 * @param props.garderMienne - Propose d'abord la valeur de la personne.
 * @returns Les deux valeurs, à cocher.
 */
function Choix({
  nom,
  libelle,
  mienne,
  actuelle,
  garderMienne,
}: {
  nom: string;
  libelle: string;
  mienne: string;
  actuelle: string;
  garderMienne: boolean;
}) {
  // Deux valeurs acceptées chacune de son côté peuvent être refusées ensemble.
  const refus = useRefus(nom);
  const lignes = useRefusDesLignes(nom);
  const options = [
    ["mienne", "Votre valeur", mienne, garderMienne],
    ["actuelle", "Enregistré entre-temps", actuelle, !garderMienne],
  ] as const;
  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-2 text-sm font-medium wrap-anywhere">{libelle}</legend>
      {options.map(([valeur, origine, texte, proposee]) => (
        <label key={valeur} className="flex items-start gap-2 text-sm">
          <input
            type="radio"
            name={nom}
            value={valeur}
            defaultChecked={proposee}
            className="mt-0.5 size-4 shrink-0 accent-primary"
          />
          <span className="min-w-0 wrap-anywhere">
            <span className="block text-muted-foreground">{origine}</span>
            {/* Deux textes longs peuvent ne différer que par leurs lignes. */}
            <span className="block whitespace-pre-wrap">{texte}</span>
          </span>
        </label>
      ))}
      {refus && <p className="text-sm text-destructive">{refus.message}</p>}
      {lignes.map(({ rang, message }) => (
        <p key={`${String(rang)} ${message}`} className="text-sm text-destructive">
          Ligne {rang} : {message}
        </p>
      ))}
    </fieldset>
  );
}
