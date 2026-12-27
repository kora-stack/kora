"use client";

import { useEffect, useRef, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { ChampLien } from "@/components/lien";
import { Button } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { Cases, Champ, Choix, Coche, Formulaire } from "@/components/ui/formulaire";
import { EssaiDuCircuit } from "@/components/validation/essai";
import { EtapesDuCircuit } from "@/components/validation/resume";
import type {
  CircuitDuModule,
  Circuits,
  Decideur,
  Etape,
  Personne,
  Tranche,
} from "@/contrats/validation";
import { envoyer, ErreurApi, lire, MODIFIE } from "@/lib/api";
import { montrerArgent } from "@/lib/champs";
import {
  CHAMPS_D_UNE_ETAPE,
  ETAPE_VIDE,
  lireLesTranches,
  placeDe,
  SA_SAISIE,
  titrerLaPartie,
} from "@/lib/validation";

/** Longueur d'un nom d'étape, la même que dans l'API. */
const NOM_MAXIMAL = 200;

/** Une étape à l'écran. Sa clé la suit quand une autre est retirée, avec ce qui y est écrit. */
interface EtapeMontree {
  cle: number;
  depart: Etape;
}

/** Une partie du circuit à l'écran : une limite, ou un choix, et ses étapes. */
interface TrancheMontree {
  cle: number;
  depart: Pick<Tranche, "jusqu_a" | "valeur">;
  etapes: EtapeMontree[];
}

/** Dernière clé donnée. */
let cles = 0;

/**
 * Prépare une étape pour l'écran.
 *
 * @param depart - Ce qu'elle contient au départ.
 * @returns L'étape, avec sa clé.
 */
const montrerEtape = (depart: Etape = ETAPE_VIDE): EtapeMontree => ({ cle: ++cles, depart });

/**
 * Prépare une partie du circuit pour l'écran.
 *
 * @param tranche - Ce qu'elle contient au départ. Absente : une partie à remplir.
 * @returns La partie, avec sa clé et celles de ses étapes.
 */
function montrerTranche(tranche?: Tranche): TrancheMontree {
  const { jusqu_a = null, valeur = null, etapes = [ETAPE_VIDE] } = tranche ?? {};
  return { cle: ++cles, depart: { jusqu_a, valeur }, etapes: etapes.map(montrerEtape) };
}

/**
 * Lit tout ce que le réglage contient, pour savoir s'il a changé.
 *
 * @param cadre - Ce qui entoure le formulaire.
 * @returns Un texte à comparer.
 */
function photographier(cadre: HTMLElement | null): string {
  return JSON.stringify([...new FormData(cadre?.querySelector("form") ?? undefined)]);
}

/**
 * Fenêtre où l'on dit qui valide, et où l'on essaie avant d'enregistrer.
 *
 * À placer sous `Preuve` : l'API redemande le mot de passe.
 *
 * @param props - Propriétés du composant.
 * @param props.circuit - Le circuit, tel que la page l'a lu.
 * @param props.depart - Les règles montrées au départ : celles du circuit, ou d'une version d'avant.
 * @param props.roles - Tous les rôles du client.
 * @param props.fermer - Retire la fenêtre. Reçoit ce qui vient d'être fait, s'il y a lieu.
 * @returns La fenêtre.
 */
export function FenetreDeReglage({
  circuit,
  depart,
  roles,
  fermer,
}: {
  circuit: CircuitDuModule;
  depart: Pick<CircuitDuModule, "tranches" | "noms">;
  roles: Decideur[];
  fermer: (annonce?: string) => void;
}) {
  const avecPreuve = usePreuve();
  const montant = circuit.choix === null;
  const [tranches, setTranches] = useState(() =>
    depart.tranches.length > 0 ? depart.tranches.map(montrerTranche) : [montrerTranche()],
  );
  const cadre = useRef<HTMLDivElement>(null);
  const ajouter = useRef<HTMLButtonElement>(null);
  /** Le circuit que l'on va remplacer : celui d'un collègue, s'il a enregistré entre-temps. */
  const [enPlace, setEnPlace] = useState(circuit);
  /** Change à chaque geste : le résultat d'un essai ne vaut que pour ce qui était à l'écran. */
  const [revision, setRevision] = useState(0);
  const changer = () => {
    setRevision((avant) => avant + 1);
  };
  /** Numéro de la question « Abandonner ? » à l'écran. 0 : aucune. */
  const [question, setQuestion] = useState(0);
  const questions = useRef(0);
  const auDepart = useRef("");
  useEffect(() => {
    auDepart.current = photographier(cadre.current);
  }, []);
  /** Clé de ce qui vient d'être ajouté : le curseur y va. */
  const [ajoutee, setAjoutee] = useState<number>();
  useEffect(() => {
    if (ajoutee === undefined) return;
    cadre.current
      ?.querySelector<HTMLElement>(`[data-cle="${String(ajoutee)}"] :is(input, select)`)
      ?.focus();
  }, [ajoutee]);

  /** Ajoute une partie : avant la dernière d'un montant, qui vaut pour tout ce qui dépasse. */
  function ajouterUneTranche() {
    const nouvelle = montrerTranche();
    setTranches((avant) => avant.toSpliced(montant ? -1 : avant.length, 0, nouvelle));
    setAjoutee(nouvelle.cle);
    changer();
  }

  /** Ferme la fenêtre, après une question si quelque chose a été changé. */
  function quitter() {
    if (photographier(cadre.current) === auDepart.current) fermer();
    // Une neuve à chaque fois : Échap frappé vite ferme les deux fenêtres, et celle-ci, rouverte la
    // dernière, cacherait la question.
    else setQuestion(++questions.current);
  }

  /**
   * Enregistre le réglage. Si un collègue a enregistré le sien entre-temps, rien n'est perdu : on
   * montre le sien, et un second envoi le remplace.
   *
   * @param voulues - Les règles à l'écran.
   */
  async function enregistrer(voulues: Tranche[]) {
    try {
      await avecPreuve(() =>
        envoyer("PUT", `/api/validation/circuits/${circuit.module}`, {
          version: enPlace.version,
          tranches: voulues,
        }),
      );
    } catch (refus) {
      if (!(refus instanceof ErreurApi) || refus.probleme?.type !== MODIFIE) throw refus;
      const { circuits } = await lire<Circuits>("/api/validation/circuits");
      const sien = circuits.find(({ module }) => module === circuit.module);
      if (!sien) throw refus;
      setEnPlace(sien);
      throw new ErreurApi(
        `Une autre personne vient d'enregistrer la version ${String(sien.version)} de ce circuit. ` +
          "Votre réglage est toujours à l'écran : enregistrez de nouveau pour le mettre à sa place. " +
          "Le sien restera dans « Versions ».",
      );
    }
    fermer("Circuit enregistré.");
  }

  /**
   * Change les étapes d'une partie.
   *
   * @param cle - Clé de la partie.
   * @param refaire - Reçoit ses étapes, et rend les nouvelles.
   */
  function changerLesEtapes(cle: number, refaire: (etapes: EtapeMontree[]) => EtapeMontree[]) {
    setTranches((avant) =>
      avant.map((tranche) =>
        tranche.cle === cle ? { ...tranche, etapes: refaire(tranche.etapes) } : tranche,
      ),
    );
    changer();
  }

  return (
    <>
      <Fenetre large titre={`Qui valide : ${circuit.titre}`} fermer={quitter}>
        <p className="text-sm text-muted-foreground">
          {circuit.version > 0
            ? "Ce qui est déjà envoyé garde ses étapes. Le changement vaut pour les prochains envois."
            : "Rien ne peut être envoyé tant que ce circuit n'est pas enregistré."}
        </p>
        {enPlace !== circuit && (
          <section
            aria-label="Enregistré entre-temps"
            className="flex flex-col gap-1 rounded-lg border p-4 text-sm"
          >
            <p className="font-medium">Enregistré entre-temps, version {enPlace.version}</p>
            <EtapesDuCircuit circuit={enPlace} />
          </section>
        )}
        <div ref={cadre} onChange={changer}>
          <Formulaire
            bouton="Enregistrer"
            envoyer={(_, donnees) => enregistrer(lireLesTranches(donnees, montant))}
          >
            {tranches.map(({ cle, depart: limite, etapes }, rang) => {
              const derniere = rang === tranches.length - 1;
              const nom = `tranches.${String(rang)}`;
              return (
                <fieldset
                  key={cle}
                  data-cle={cle}
                  className="flex min-w-0 flex-col gap-4 rounded-lg border p-4"
                >
                  <legend className="px-1 text-sm font-semibold">
                    {titrerLaPartie(montant, rang, tranches.length)}
                  </legend>
                  {montant && !derniere && (
                    <Champ
                      nom={`${nom}.jusqu_a`}
                      libelle={`${circuit.champ} jusqu'à`}
                      aide="Ce montant compris."
                      inputMode="decimal"
                      autoComplete="off"
                      defaultValue={limite.jusqu_a === null ? "" : montrerArgent(limite.jusqu_a)}
                      required
                    />
                  )}
                  {circuit.choix && (
                    <Choix
                      nom={`${nom}.valeur`}
                      libelle={circuit.champ}
                      invite="Choisissez dans la liste"
                      options={circuit.choix.map(({ valeur, nom: texte }) => [valeur, texte])}
                      defaultValue={limite.valeur ?? ""}
                      required
                    />
                  )}
                  {etapes.map((etape, numero) => (
                    <ReglageDeLEtape
                      key={etape.cle}
                      cle={etape.cle}
                      place={placeDe(rang, numero)}
                      numero={numero + 1}
                      depart={etape.depart}
                      noms={depart.noms}
                      roles={roles}
                      montant={montant}
                      documents={circuit.documents}
                      changer={changer}
                      retirer={
                        etapes.length > 1
                          ? () => {
                              // Avant que le bouton cliqué parte avec son étape.
                              cadre.current
                                ?.querySelector<HTMLElement>(`[data-ajouter="${String(cle)}"]`)
                                ?.focus();
                              changerLesEtapes(cle, (avant) => avant.filter((e) => e !== etape));
                            }
                          : undefined
                      }
                    />
                  ))}
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      data-ajouter={cle}
                      onClick={() => {
                        const nouvelle = montrerEtape();
                        changerLesEtapes(cle, (avant) => [...avant, nouvelle]);
                        setAjoutee(nouvelle.cle);
                      }}
                    >
                      Ajouter une étape
                    </Button>
                    {tranches.length > 1 && !(montant && derniere) && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          ajouter.current?.focus();
                          setTranches((avant) => avant.filter((tranche) => tranche.cle !== cle));
                          changer();
                        }}
                      >
                        {montant ? "Retirer cette limite" : "Retirer ce cas"}
                      </Button>
                    )}
                  </div>
                </fieldset>
              );
            })}
            <Button
              ref={ajouter}
              variant="outline"
              size="sm"
              className="self-start"
              onClick={ajouterUneTranche}
            >
              {montant ? "Ajouter une limite" : "Ajouter un cas"}
            </Button>
          </Formulaire>
        </div>
        <EssaiDuCircuit
          circuit={circuit}
          parties={tranches.length}
          revision={revision}
          lire={() => {
            const formulaire = cadre.current?.querySelector("form");
            return lireLesTranches(new FormData(formulaire ?? undefined), montant);
          }}
        />
        <Button variant="outline" onClick={quitter}>
          Annuler
        </Button>
      </Fenetre>
      {question > 0 && (
        <Confirmation
          key={question}
          titre="Abandonner vos changements ?"
          bouton="Abandonner"
          confirmer={() => {
            fermer();
            return Promise.resolve();
          }}
          fermer={() => {
            setQuestion(0);
          }}
        >
          Ce que vous avez changé dans ce circuit n&apos;est pas enregistré.
        </Confirmation>
      )}
    </>
  );
}

/**
 * Réglage d'une étape : son nom, qui décide, le document exigé, et la règle sur sa propre saisie.
 *
 * @param props - Propriétés du composant.
 * @param props.cle - Sa clé, pour y placer le curseur.
 * @param props.place - Sa place dans la saisie : « tranches.0.etapes.1 ».
 * @param props.numero - Son numéro, à partir de 1.
 * @param props.depart - Ce qu'elle contient au départ.
 * @param props.noms - Nom des rôles et des personnes déjà cités.
 * @param props.roles - Tous les rôles du client.
 * @param props.montant - Vrai si le circuit suit un montant : il peut alors y avoir un plafond.
 * @param props.documents - Documents que l'étape peut exiger. Vide : le module n'en reçoit pas.
 * @param props.changer - À appeler après un changement que le formulaire ne voit pas.
 * @param props.retirer - Retire l'étape. Absente : c'est la seule.
 * @returns Les champs.
 */
function ReglageDeLEtape({
  cle,
  place,
  numero,
  depart,
  noms,
  roles,
  montant,
  documents,
  changer,
  retirer,
}: {
  cle: number;
  place: string;
  numero: number;
  depart: Etape;
  noms: Decideur[];
  roles: Decideur[];
  montant: boolean;
  documents: CircuitDuModule["documents"];
  changer: () => void;
  retirer: (() => void) | undefined;
}) {
  const [regle, setRegle] = useState<string>(depart.sa_saisie);
  const perdus = depart.roles.filter((role) => !roles.some(({ id }) => id === role));
  const perdu = !documents.some(({ valeur }) => valeur === depart.document) && depart.document;
  return (
    <fieldset data-cle={cle} className="flex min-w-0 flex-col gap-3 border-l-2 pl-3">
      <legend className="mb-2 text-sm font-medium">Étape {numero}</legend>
      <Champ
        nom={`${place}.nom`}
        libelle={CHAMPS_D_UNE_ETAPE.nom}
        placeholder="Comptabilité"
        autoComplete="off"
        maxLength={NOM_MAXIMAL}
        defaultValue={depart.nom}
        required
      />
      <Cases
        nom={`${place}.roles`}
        libelle={CHAMPS_D_UNE_ETAPE.roles}
        aide={
          perdus.length > 0
            ? "Un rôle choisi ici n'existe plus : dites qui le remplace."
            : "Un seul accord suffit."
        }
        cochees={depart.roles}
        options={roles.map(({ id, nom }) => ({ valeur: id, texte: nom }))}
      />
      <Coche
        nom={`${place}.meme_equipe`}
        libelle="Ces rôles ne décident que pour leur équipe"
        cochee={depart.meme_equipe}
      />
      <PersonnesDeLEtape
        nom={`${place}.comptes`}
        changer={changer}
        depart={depart.comptes.map((id) => ({
          id,
          nom: noms.find((connu) => connu.id === id)?.nom ?? "(inconnu)",
        }))}
      />
      {(documents.length > 0 || perdu) && (
        <Choix
          nom={`${place}.document`}
          libelle={CHAMPS_D_UNE_ETAPE.document}
          aide={
            perdu
              ? "Ce document n'existe plus : choisissez-en un autre, ou « Aucun » pour ne plus en exiger."
              : "À joindre avant l'envoi : ensuite, rien ne change plus."
          }
          invite="Aucun"
          options={[
            // Il reste choisi, et l'enregistrement le refuse : l'exigence ne part pas sans un choix.
            ...(perdu ? [[perdu, `${perdu} (n'existe plus)`] as const] : []),
            ...documents.map(({ valeur, nom }) => [valeur, nom] as const),
          ]}
          defaultValue={depart.document ?? ""}
        />
      )}
      <Choix
        nom={`${place}.sa_saisie`}
        libelle={CHAMPS_D_UNE_ETAPE.sa_saisie}
        options={Object.entries(SA_SAISIE).filter(([valeur]) => montant || valeur !== "plafond")}
        defaultValue={depart.sa_saisie}
        onChange={(evenement) => {
          setRegle(evenement.target.value);
        }}
      />
      {regle === "plafond" && (
        <Champ
          nom={`${place}.plafond`}
          libelle={CHAMPS_D_UNE_ETAPE.plafond}
          inputMode="decimal"
          autoComplete="off"
          defaultValue={depart.plafond === null ? "" : montrerArgent(depart.plafond)}
          required
        />
      )}
      {retirer && (
        <Button variant="outline" size="sm" className="self-start" onClick={retirer}>
          Retirer l&apos;étape {numero}
        </Button>
      )}
    </fieldset>
  );
}

/**
 * Personnes qui décident à une étape, en plus des rôles.
 *
 * @param props - Propriétés du composant.
 * @param props.nom - Nom du champ : sa place dans la saisie.
 * @param props.depart - Les personnes au départ.
 * @param props.changer - À appeler quand la liste change.
 * @returns La liste, et de quoi en ajouter une.
 */
function PersonnesDeLEtape({
  nom,
  depart,
  changer,
}: {
  nom: string;
  depart: Decideur[];
  changer: () => void;
}) {
  const [personnes, setPersonnes] = useState(depart);
  /** Ce qui vient de changer, pour qui ne voit pas la liste. */
  const [fait, setFait] = useState<string>();
  const cadre = useRef<HTMLDivElement>(null);
  return (
    <div ref={cadre} className="flex flex-col gap-2">
      <ChampLien<Personne>
        // Le même nom que les personnes choisies : ce que l'API leur reproche se montre ici.
        nom={nom}
        libelle={CHAMPS_D_UNE_ETAPE.comptes}
        adresse="/api/validation/decideurs"
        titre="Utilisateurs"
        nommer={(personne) => personne.nom || personne.email}
        preciser={(personne) => personne.nom && personne.email}
        choisir={(personne) => {
          const choisie = { id: personne.id, nom: personne.nom || personne.email };
          const deja = personnes.some(({ id }) => id === personne.id);
          setFait(`${deja ? "Déjà dans la liste" : "Ajouté"} : ${choisie.nom}.`);
          if (deja) return;
          setPersonnes([...personnes, choisie]);
          changer();
        }}
      />
      <p role="status" className="sr-only">
        {fait}
      </p>
      {personnes.length > 0 && (
        <ul aria-label="Personnes qui décident" className="flex flex-wrap gap-2">
          {personnes.map((personne) => (
            <li
              key={personne.id}
              className="flex items-center gap-2 rounded-md border py-1 pr-1 pl-3 text-sm wrap-anywhere"
            >
              <input type="hidden" name={nom} value={personne.id} />
              {personne.nom}
              <Button
                variant="outline"
                size="sm"
                aria-label={`Retirer ${personne.nom}`}
                onClick={() => {
                  // Avant que le bouton cliqué parte avec sa ligne.
                  cadre.current?.querySelector<HTMLElement>("[role=combobox]")?.focus();
                  setPersonnes(personnes.filter(({ id }) => id !== personne.id));
                  setFait(`Retiré : ${personne.nom}.`);
                  changer();
                }}
              >
                ×
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
