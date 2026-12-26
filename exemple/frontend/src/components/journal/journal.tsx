"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { TABLES } from "@/components/journal/tables";
import { ChampLien } from "@/components/lien";
import { Ligne } from "@/components/liste";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Champ, Choix, Formulaire } from "@/components/ui/formulaire";
import type { LigneDuJournal, PageDuJournal, PersonneDuJournal } from "@/contrats/journal";
import { ErreurApi, lire } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";
import { detailler, nommer, raconter } from "@/lib/journal";
import { JOURNAL } from "@/lib/navigation";

/** Gestes à choisir dans le filtre. */
const GESTES = [
  ["ajoute", "Ajouts"],
  ["modifie", "Modifications"],
  ["supprime", "Suppressions"],
  ["remis", "Remises depuis la corbeille"],
  ["efface", "Effacements définitifs"],
  ["fait", "Autres faits, comme une connexion"],
] as const;

/** Modules à choisir dans le filtre. */
const TITRES = [...new Set(TABLES.map(({ titre }) => titre))].map(
  (titre) => [titre, titre] as const,
);

/** Ce que la page a lu jusqu'ici. */
interface Lue {
  demande: string;
  lignes: LigneDuJournal[];
  suite: string | null;
}

/**
 * Trouve les mots d'une table.
 *
 * @param source - Son nom dans la base.
 * @returns Les mots, ou rien si son module n'en donne pas.
 */
const trouver = (source: string | null) => TABLES.find(({ table }) => table === source);

/**
 * Donne le début d'un jour, à l'heure de ce poste.
 *
 * @param jour - Le jour, comme « 2026-12-25 ».
 * @param plus - Nombre de jours à ajouter.
 * @returns Le moment, tel que l'API l'attend.
 */
function minuit(jour: string, plus = 0): string {
  const [annee = 0, mois = 1, date = 1] = jour.split("-").map(Number);
  const moment = new Date(annee, mois - 1, date + plus);
  // « new Date(99, …) » serait en 1999.
  moment.setFullYear(annee, mois - 1, date + plus);
  return moment.toISOString();
}

/**
 * Écrit ce que la personne a choisi comme l'API l'attend.
 *
 * @param valeurs - Les champs du filtre.
 * @returns La fin de l'adresse, sans « ? ».
 */
function demander(valeurs: Record<string, string>): string {
  const demande = new URLSearchParams();
  const { personne, module, geste, depuis, jusque } = valeurs;
  if (personne) demande.set("personne", personne);
  for (const { table, titre } of TABLES) if (titre === module) demande.append("source", table);
  if (geste) demande.set("geste", geste);
  if (depuis) demande.set("depuis", minuit(depuis));
  // Le dernier jour est compris.
  if (jusque) demande.set("jusqu_a", minuit(jusque, 1));
  return demande.toString();
}

/**
 * Journal d'audit : qui a fait quoi, quand, avant et après.
 *
 * Avec « ?fiche=… » dans l'adresse, seulement l'histoire de cet élément. À placer sous `Connecte`,
 * pour qui a le droit « journal.lire ».
 *
 * @returns Le filtre et les lignes.
 */
export function Journal() {
  const { secours } = usePersonne();
  // Relue à chaque changement : « Journal », dans le menu, sort de l'histoire d'une fiche.
  const fiche = useSearchParams().get("fiche");
  const [choix, setChoix] = useState("");
  const [formulaire, setFormulaire] = useState(0);
  const [lue, setLue] = useState<Lue>();
  const [panne, setPanne] = useState<string>();
  const [essais, setEssais] = useState(0);
  const [occupe, setOccupe] = useState(false);
  const etat = useRef<HTMLParagraphElement>(null);
  // Le formulaire quitte l'écran avec ce qu'il contenait : le filtre part avec lui.
  if (fiche && choix) setChoix("");
  const demande = fiche ? new URLSearchParams({ element: fiche }).toString() : choix;

  useEffect(() => {
    const abandon = new AbortController();
    /** Demande les lignes les plus récentes. */
    async function commencer() {
      try {
        const page = await lire<PageDuJournal>(
          `/api/journal${demande && `?${demande}`}`,
          abandon.signal,
        );
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        setLue({ demande, lignes: page.elements, suite: page.suite });
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (abandon.signal.aborted) return;
        setPanne(refus.message);
        // Les lignes d'un autre filtre feraient croire qu'elles répondent à celui-ci.
        setLue((ancienne) => (ancienne?.demande === demande ? ancienne : undefined));
      }
    }
    void commencer();
    return () => {
      abandon.abort();
    };
    // « secours » : le journal revient seul avec la base.
  }, [demande, essais, secours]);

  /**
   * Ajoute les lignes suivantes sous celles déjà lues.
   *
   * @param depart - Ce qui est à l'écran.
   * @param suite - Dernière ligne lue.
   */
  async function continuer(depart: Lue, suite: string) {
    if (occupe) return;
    setOccupe(true);
    try {
      const adresse = new URLSearchParams(depart.demande);
      adresse.set("apres", suite);
      const page = await lire<PageDuJournal>(`/api/journal?${adresse.toString()}`);
      setPanne(undefined);
      // La personne a pu changer de filtre entre-temps.
      setLue((actuelle) =>
        actuelle === depart
          ? { ...depart, lignes: [...depart.lignes, ...page.elements], suite: page.suite }
          : actuelle,
      );
      // Le bouton s'en va avec la dernière page.
      if (page.suite === null) etat.current?.focus();
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setPanne(refus.message);
    } finally {
      setOccupe(false);
    }
  }

  /** Revient à tout le journal, filtre vide. */
  function toutMontrer() {
    history.replaceState(null, "", JOURNAL);
    setChoix("");
    setFormulaire((nombre) => nombre + 1);
    etat.current?.focus();
  }

  const nombre = lue?.lignes.length ?? 0;
  const nommee = lue?.lignes.find((ligne) => ligne.nom && ligne.fiche === null);
  const nom = nommee?.nom && nommer(nommee.nom, trouver(nommee.source));
  return (
    <div className="flex flex-col gap-4">
      {fiche ? (
        <h2 className="text-lg font-semibold wrap-anywhere">
          {nom ? `Histoire de « ${nom} »` : "Histoire d'une fiche"}
        </h2>
      ) : (
        <details className="rounded-xl border bg-card px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">Filtrer</summary>
          <div className="pt-4">
            <Formulaire
              key={formulaire}
              bouton="Filtrer"
              envoyer={(valeurs) => {
                setChoix(demander(valeurs));
                setEssais((nombre) => nombre + 1);
                return Promise.resolve();
              }}
            >
              <ChampLien<PersonneDuJournal>
                nom="personne"
                libelle="Personne"
                adresse="/api/journal/personnes"
                droit="journal.lire"
                titre="Utilisateurs"
                nommer={(personne) => personne.nom}
                preciser={(personne) => personne.email}
              />
              <Choix nom="module" libelle="Module" invite="Tous" options={TITRES} />
              <Choix nom="geste" libelle="Geste" invite="Tous" options={[...GESTES]} />
              <Champ nom="depuis" libelle="Depuis le" type="date" />
              <Champ nom="jusque" libelle="Jusqu'au" type="date" />
            </Formulaire>
          </div>
        </details>
      )}
      {demande && (
        <Button variant="outline" size="sm" className="self-start" onClick={toutMontrer}>
          Voir tout le journal
        </Button>
      )}
      <p
        ref={etat}
        tabIndex={-1}
        role="status"
        className="text-sm text-muted-foreground outline-none"
      >
        {!lue && !panne && "Chargement…"}
        {lue &&
          (nombre === 0
            ? "Rien n'a été noté ici."
            : lue.suite
              ? `Les ${String(nombre)} lignes les plus récentes.`
              : `${String(nombre)} ligne${nombre > 1 ? "s" : ""}, du plus récent au plus ancien.`)}
      </p>
      {lue && nombre > 0 && (
        <ul aria-label="Journal" className="flex flex-col divide-y rounded-xl border bg-card">
          {lue.lignes.map((ligne) => {
            const table = trouver(ligne.source);
            return (
              <Ligne
                key={ligne.id}
                nom={raconter(ligne, table, trouver(ligne.source_de_la_fiche))}
                details={detailler(ligne, table)}
                note={`${table?.titre ?? ligne.source}, ${montrerMoment(ligne.le)}`}
              />
            );
          })}
        </ul>
      )}
      {panne && (
        <div className="flex flex-col items-start gap-3">
          <Alerte genre="erreur">{panne}</Alerte>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setEssais(essais + 1);
              etat.current?.focus();
            }}
          >
            Réessayer
          </Button>
        </div>
      )}
      {lue?.suite && (
        <Button
          variant="outline"
          className="self-start"
          aria-disabled={occupe}
          onClick={() => {
            if (lue.suite) void continuer(lue, lue.suite);
          }}
        >
          Voir la suite
        </Button>
      )}
    </div>
  );
}
