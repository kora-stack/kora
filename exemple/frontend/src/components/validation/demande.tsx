"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { ChampLong, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import { useLecture } from "@/components/validation/lecture";
import type { Demande, Geste } from "@/contrats/validation";
import { envoyer } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";
import { adresseDe } from "@/lib/recherche";
import {
  aLaPlaceDe,
  DEMANDES_CHANGEES,
  enumerer,
  ETATS,
  GESTES_FAITS,
  montrerLaSomme,
  montrerLaValeur,
} from "@/lib/validation";

/** Longueur d'un motif, la même que dans l'API. */
const MOTIF_MAXIMAL = 10_000;

/** Ce qu'un bouton fait d'une demande. */
interface Bouton {
  /** Texte du bouton. */
  texte: string;
  /** Ce qui vient d'être fait, une fois le geste accepté. */
  annonce: string;
  /** Question posée avant d'envoyer. Absente : aucun motif n'est demandé. */
  motif?: string;
}

/** Les boutons, dans l'ordre où ils se montrent. */
const BOUTONS: Readonly<Record<Geste, Bouton>> = {
  valide: { texte: "Valider", annonce: "Demande validée." },
  renvoie: {
    texte: "Renvoyer pour correction",
    annonce: "Demande renvoyée pour correction.",
    motif: "Que faut-il corriger ?",
  },
  refuse: { texte: "Refuser", annonce: "Demande refusée.", motif: "Pourquoi la refuser ?" },
  reprend: { texte: "Reprendre ma demande", annonce: "Demande reprise." },
  rouvre: { texte: "Rouvrir", annonce: "Demande rouverte.", motif: "Pourquoi la rouvrir ?" },
};

/** Ce que peut faire une personne qui règle les circuits, devant une demande bloquée. */
export const COMMENT_DEBLOQUER =
  "Réactivez la personne que l'étape nomme, donnez le rôle de l'étape à une autre, ou rouvrez la demande.";

/**
 * Fait un geste sur une demande.
 *
 * @param demande - La demande, telle que la page l'a lue : son état et le numéro de l'étape partent
 * avec la réponse, pour ne jamais valider ni rouvrir ce que la personne n'a pas vu.
 * @param geste - Le geste.
 * @param motif - Pourquoi. `null` s'il n'est pas demandé.
 */
async function faireLeGeste({ id, etat, etape }: Demande, geste: Geste, motif: string | null) {
  const adresse = `/api/validation/demandes/${id}`;
  if (geste === "reprend") await envoyer("POST", `${adresse}/reprise`);
  else if (geste === "rouvre")
    await envoyer("POST", `${adresse}/reouverture`, { etat, etape, motif });
  else await envoyer("POST", `${adresse}/decision`, { geste, etape, motif });
}

/**
 * Ce que l'on sait d'une demande : ses étapes, qui doit décider, et ce qui a été décidé.
 *
 * @param props - Propriétés du composant.
 * @param props.demande - La demande.
 * @returns Son contenu, sans aucun bouton.
 */
export function ContenuDeLaDemande({ demande }: { demande: Demande }) {
  const { etat, etape, etapes, attend, nombre, decisions, gestes } = demande;
  const enCours = etat === "a_valider";
  return (
    <div className="flex flex-col gap-3 text-sm">
      <dl className="flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground">
        {[
          [demande.champ, montrerLaValeur(demande)],
          ...(demande.somme?.valeur ? [[demande.somme.champ, montrerLaSomme(demande.somme)]] : []),
          ["État", ETATS[etat]],
          [
            "Envoyée",
            `${montrerMoment(demande.envoyee_le)} par ${demande.envoyee_par ?? "l'application"}`,
          ],
        ].map(([libelle, valeur]) => (
          <div key={libelle} className="min-w-0 wrap-anywhere">
            <dt className="inline">{libelle} :</dt>{" "}
            <dd className="inline text-foreground">{valeur}</dd>
          </div>
        ))}
      </dl>
      <ol aria-label="Étapes" className="flex list-decimal flex-col gap-1 pl-5">
        {etapes.map((nom, rang) => (
          <li
            key={rang}
            aria-current={enCours && rang + 1 === etape ? "step" : undefined}
            className="wrap-anywhere aria-[current=step]:font-medium"
          >
            {nom}
            {enCours && rang + 1 === etape && nombre > 0 && (
              <span className="font-normal"> : attend {enumerer(attend, nombre)}</span>
            )}
          </li>
        ))}
      </ol>
      {enCours && nombre === 0 && (
        <Alerte>
          Personne ne peut décider à cette étape : la demande est bloquée.{" "}
          {gestes.includes("rouvre")
            ? COMMENT_DEBLOQUER
            : "Prévenez la personne qui règle les circuits."}
        </Alerte>
      )}
      {decisions.length > 0 && (
        <ul aria-label="Décisions" className="flex flex-col gap-2">
          {decisions.map(({ geste, le, par, a_la_place_de, motif, etape: ou }, rang) => (
            <li key={rang} className="flex flex-col gap-1 border-l-2 pl-3 wrap-anywhere">
              <span>
                {par ?? "L'application"}
                {a_la_place_de && `, ${aLaPlaceDe(a_la_place_de)},`} {GESTES_FAITS[geste]}
                {etapes.length > 1 && geste === "valide" && ` l'étape ${String(ou)}`}
                <span className="text-muted-foreground">, {montrerMoment(le)}</span>
              </span>
              {motif && <span className="whitespace-pre-wrap">« {motif} »</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * Une demande, et les boutons de ce que la personne peut en faire.
 *
 * L'API dit quels gestes sont permis : la page n'en propose pas d'autre.
 *
 * @param props - Propriétés du composant.
 * @param props.demande - La demande.
 * @param props.fait - Appelée une fois un geste accepté, avec ce qui vient d'être fait.
 * @param props.relire - Relit la demande après un refus : quelqu'un d'autre a pu décider.
 * @returns La demande et ses boutons.
 */
export function DemandeADecider({
  demande,
  fait,
  relire,
}: {
  demande: Demande;
  fait: (annonce: string) => void;
  relire: () => Promise<void>;
}) {
  const { faire, erreur, occupe } = useGeste();
  /** Geste dont on écrit le motif. */
  const [motive, setMotive] = useState<Geste>();
  const permis = (Object.keys(BOUTONS) as Geste[]).filter((geste) =>
    demande.gestes.includes(geste),
  );
  // Quelqu'un a décidé pendant que la personne écrivait : son motif n'a plus où aller.
  const ecrit = motive && permis.includes(motive) ? motive : undefined;

  const cadre = useRef<HTMLDivElement>(null);
  /** Dernier geste dont le motif a été demandé : « Revenir » ramène à son bouton. */
  const quitte = useRef<Geste>(undefined);
  const affichee = useRef(demande);
  useEffect(() => {
    if (ecrit) quitte.current = ecrit;
    // À l'ouverture, le curseur a déjà sa place.
    const change = quitte.current !== undefined || affichee.current !== demande;
    affichee.current = demande;
    if (!change || (document.activeElement ?? document.body) !== document.body) return;
    // Le bouton qui avait le curseur est parti.
    const bouton = cadre.current?.querySelector<HTMLElement>(
      `[data-geste="${String(quitte.current)}"]`,
    );
    (bouton ?? cadre.current)?.focus();
  }, [demande, ecrit]);

  /**
   * Fait un geste, puis l'annonce.
   *
   * @param geste - Le geste.
   * @param motif - Pourquoi.
   */
  async function agir(geste: Geste, motif: string | null) {
    try {
      await faireLeGeste(demande, geste, motif);
    } catch (refus) {
      await relire();
      throw refus;
    } finally {
      // Après un refus aussi : quelqu'un d'autre a pu décider, et le nombre du menu change.
      window.dispatchEvent(new Event(DEMANDES_CHANGEES));
    }
    fait(BOUTONS[geste].annonce);
  }

  return (
    <div ref={cadre} tabIndex={-1} className="flex flex-col gap-4 outline-none">
      <ContenuDeLaDemande demande={demande} />
      {demande.refus && <p className="text-sm text-muted-foreground">{demande.refus}</p>}
      {demande.remplace && (
        <p className="text-sm">
          Vous décidez {aLaPlaceDe(demande.remplace)}. Votre nom sera écrit aussi.
        </p>
      )}
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      {ecrit ? (
        <Formulaire
          key={ecrit}
          bouton={BOUTONS[ecrit].texte}
          envoyer={({ motif = "" }) => agir(ecrit, motif)}
        >
          <ChampLong
            nom="motif"
            libelle={BOUTONS[ecrit].motif ?? ""}
            aide="Tous ceux qui suivent cette demande le liront."
            maxLength={MOTIF_MAXIMAL}
            required
            autoFocus
          />
          <Button
            variant="outline"
            onClick={() => {
              setMotive(undefined);
            }}
          >
            Revenir
          </Button>
        </Formulaire>
      ) : (
        permis.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {permis.map((geste, rang) => (
              <Button
                key={geste}
                data-geste={geste}
                variant={rang === 0 ? "default" : "outline"}
                aria-disabled={occupe}
                onClick={() => {
                  if (BOUTONS[geste].motif) setMotive(geste);
                  else faire(() => agir(geste, null));
                }}
              >
                {BOUTONS[geste].texte}
              </Button>
            ))}
          </div>
        )
      )}
    </div>
  );
}

/**
 * Fenêtre d'une demande, depuis la page « À valider », ou « Circuits » si elle est bloquée.
 *
 * @param props - Propriétés du composant.
 * @param props.id - Identifiant de la demande.
 * @param props.nom - Nom de l'élément, montré en titre.
 * @param props.bloquee - Vrai si elle n'attend pas la personne : sinon, la fermer dirait qu'elle ne
 * l'attend plus.
 * @param props.fermer - Retire la fenêtre. Reçoit ce qui vient d'être fait, s'il y a lieu.
 * @returns La fenêtre.
 */
export function FenetreDeLaDemande({
  id,
  nom,
  bloquee = false,
  fermer,
}: {
  id: string;
  nom: string;
  bloquee?: boolean;
  fermer: (annonce?: string) => void;
}) {
  const { lue: demande, panne, relire } = useLecture<Demande>(`/api/validation/demandes/${id}`);

  /** Ferme la fenêtre. Si quelqu'un d'autre a décidé, la ligne va partir de la liste : on le dit. */
  function quitter() {
    const partie = !bloquee && demande && !demande.gestes.includes("valide");
    fermer(partie ? "Cette demande n'attend plus votre décision." : undefined);
  }

  return (
    <Fenetre titre={nom} fermer={quitter}>
      {!demande && !panne && <p role="status">Chargement…</p>}
      {panne && <Alerte genre="erreur">{panne}</Alerte>}
      {demande && (
        <>
          <DemandeADecider demande={demande} fait={fermer} relire={relire} />
          <Link
            href={adresseDe(demande.adresse, demande.element)}
            className="text-sm wrap-anywhere underline underline-offset-4"
          >
            Tout voir dans « {demande.titre} »
          </Link>
        </>
      )}
      <Button variant="outline" onClick={quitter}>
        Fermer
      </Button>
    </Fenetre>
  );
}
