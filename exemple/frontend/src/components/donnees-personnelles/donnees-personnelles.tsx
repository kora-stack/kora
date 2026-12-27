"use client";

import { memo, useCallback, useRef, useState } from "react";

import { Preuve, usePreuve } from "@/components/compte/preuve";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import type { FichePersonnelle, FichesTrouvees } from "@/contrats/donnees_personnelles";
import { envoyer, ErreurApi, telecharger } from "@/lib/api";

/** Le plus de fiches que l'API met dans un dossier. */
const AU_PLUS = 200;

/**
 * Donne de quoi reconnaître une fiche parmi celles de tous les modules.
 *
 * @param fiche - La fiche.
 * @returns Sa table et son identifiant.
 */
const cleDe = ({ source, id }: FichePersonnelle) => `${source}/${id}`;

/**
 * Compte des fiches.
 *
 * @param nombre - Combien.
 * @returns « 1 fiche », « 3 fiches ».
 */
const compter = (nombre: number) => `${String(nombre)} fiche${nombre > 1 ? "s" : ""}`;

/**
 * Dit ce que la recherche a donné.
 *
 * @param nombre - Combien de fiches.
 * @returns La phrase.
 */
const annoncer = (nombre: number) =>
  nombre === 0
    ? "Aucune fiche trouvée."
    : `${compter(nombre)} trouvée${nombre > 1 ? "s" : ""}. Cochez celles de la personne : une autre porte peut-être le même nom.`;

/**
 * Trouve ce que l'application sait d'une personne, et le réunit dans un dossier à lui remettre.
 *
 * À placer sous `Connecte`, pour qui a le droit « donnees-personnelles.chercher ».
 *
 * @returns La recherche, puis les fiches trouvées.
 */
export function DonneesPersonnelles() {
  const [trouvees, setTrouvees] = useState<FichesTrouvees>();
  return (
    <div className="flex flex-col gap-6">
      <p className="text-sm text-muted-foreground">
        Une personne demande ce que vous savez d&apos;elle ? Cherchez-la dans tous les modules à la
        fois, corbeille comprise, puis téléchargez ses données pour les lui remettre.
      </p>
      <Formulaire
        bouton="Chercher la personne"
        envoyer={async ({ recherche }) => {
          // Les fiches d'une autre personne ne restent pas sous un nouveau nom.
          setTrouvees(undefined);
          setTrouvees(await envoyer("POST", "/api/donnees-personnelles/recherche", { recherche }));
        }}
      >
        <Champ
          nom="recherche"
          libelle="Nom, téléphone ou e-mail"
          minLength={2}
          maxLength={200}
          autoComplete="off"
          required
        />
      </Formulaire>
      {/* Toujours là : un lecteur d'écran n'annonce que ce qui change dans une zone déjà présente. */}
      <p role="status" className="text-sm text-muted-foreground empty:hidden">
        {trouvees && annoncer(trouvees.fiches.length)}
      </p>
      {trouvees && (
        <Preuve>
          <Fiches {...trouvees} />
        </Preuve>
      )}
    </div>
  );
}

/**
 * Fiches trouvées, à cocher avant de les télécharger.
 *
 * Aucune n'est cochée d'avance : deux personnes portent parfois le même nom, et le dossier de l'une
 * ne doit pas contenir les données de l'autre.
 *
 * @param props - Ce que l'API a rendu.
 * @param props.fiches - Les fiches.
 * @param props.suites - Modules qui en ont d'autres.
 * @param props.absents - Modules qui n'ont pas pu répondre.
 * @param props.reserves - Champs que la personne n'a pas le droit de voir.
 * @returns Les fiches, ce qui manque, et le bouton.
 */
function Fiches({ fiches, suites, absents, reserves }: FichesTrouvees) {
  const avecPreuve = usePreuve();
  const enCours = useRef(false);
  const [cochees, setCochees] = useState<ReadonlySet<string>>(new Set());
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string>();
  const [fait, setFait] = useState<string>();
  const nombre = cochees.size;

  /**
   * Coche ou décoche une fiche.
   *
   * @param cle - La fiche.
   * @param cochee - Vrai pour la prendre.
   */
  const choisir = useCallback((cle: string, cochee: boolean) => {
    setCochees((avant) => {
      const suivantes = new Set(avant);
      if (cochee) suivantes.add(cle);
      else suivantes.delete(cle);
      return suivantes;
    });
    setFait(undefined);
    setErreur(undefined);
  }, []);

  /** Télécharge le dossier des fiches cochées. */
  async function prendre() {
    if (enCours.current) return;
    if (nombre === 0 || nombre > AU_PLUS) {
      setErreur(
        nombre === 0
          ? "Cochez d'abord les fiches de cette personne."
          : `${String(AU_PLUS)} fiches au plus dans un dossier. Faites-en plusieurs.`,
      );
      return;
    }
    enCours.current = true;
    setOccupe(true);
    setErreur(undefined);
    setFait(undefined);
    try {
      const choisies = fiches
        .filter((fiche) => cochees.has(cleDe(fiche)))
        .map(({ source, id }) => ({ source, id }));
      await avecPreuve(() =>
        telecharger(
          "/api/donnees-personnelles/dossier",
          { fiches: choisies },
          "donnees-personnelles.zip",
        ),
      );
      setFait(`Dossier téléchargé : ${compter(nombre)}.`);
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setErreur(refus.message);
    } finally {
      enCours.current = false;
      setOccupe(false);
    }
  }

  return (
    <section aria-label="Fiches trouvées" className="flex flex-col gap-4">
      {absents.length > 0 && (
        <Alerte genre="erreur">
          Pas de réponse de : {absents.join(", ")}. La personne y est peut-être. Cherchez de nouveau
          dans un moment. Si rien ne change, prévenez votre administrateur.
        </Alerte>
      )}
      {suites.length > 0 && (
        <Alerte>
          D&apos;autres fiches existent dans : {suites.join(", ")}. Ajoutez un prénom ou un
          téléphone pour les voir.
        </Alerte>
      )}
      {reserves.length > 0 && (
        <Alerte>
          Vous n&apos;avez pas le droit de voir : {reserves.join(", ")}. Rien n&apos;y a été
          cherché, et le dossier le dira.
        </Alerte>
      )}
      {fiches.length > 0 && (
        <>
          <ul aria-label="Fiches" className="flex flex-col divide-y rounded-xl border bg-card">
            {fiches.map((fiche) => (
              <Fiche key={cleDe(fiche)} fiche={fiche} choisir={choisir} />
            ))}
          </ul>
          {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
          <Button aria-disabled={occupe} onClick={() => void prendre()}>
            {occupe
              ? "Préparation du dossier…"
              : nombre > 0
                ? `Télécharger ${compter(nombre)}`
                : "Télécharger"}
          </Button>
          <p role="status" className="text-sm text-muted-foreground">
            {fait}
          </p>
        </>
      )}
    </section>
  );
}

/**
 * Une fiche, avec sa case. Gardée telle quelle quand on en coche une autre : il y en a parfois des
 * centaines.
 *
 * @param props - Propriétés de la fiche.
 * @param props.fiche - Ce que l'API en dit.
 * @param props.choisir - Reçoit la fiche, et le nouvel état de sa case.
 * @returns La ligne.
 */
const Fiche = memo(function Fiche({
  fiche,
  choisir,
}: {
  fiche: FichePersonnelle;
  choisir: (cle: string, cochee: boolean) => void;
}) {
  const { module, nom, supprimee, champs, fichiers } = fiche;
  const details = [
    ...champs.map(({ libelle, valeur }) => [libelle, valeur] as const),
    ...fichiers.map((fichier) => [fichier.libelle, fichier.nom] as const),
  ];
  return (
    <li>
      <label className="flex cursor-pointer items-start gap-3 px-4 py-3 text-sm">
        <input
          type="checkbox"
          onChange={(evenement) => {
            choisir(cleDe(fiche), evenement.target.checked);
          }}
          className="mt-0.5 size-4 shrink-0 accent-primary"
        />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="font-medium wrap-anywhere">{nom ?? "Nom réservé"}</span>
          <span className="text-xs text-muted-foreground">
            {module}
            {supprimee && ", dans la corbeille"}
          </span>
          {details.map(([libelle, valeur], rang) => (
            // Un champ peut garder plusieurs fichiers : son nom ne suffit pas.
            <span key={rang} className="wrap-anywhere text-muted-foreground">
              {libelle} : <span className="whitespace-pre-line text-foreground">{valeur}</span>
            </span>
          ))}
        </span>
      </label>
    </li>
  );
});
