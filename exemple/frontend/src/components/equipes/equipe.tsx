"use client";

import { useRef, useState } from "react";

import { usePreuve } from "@/components/compte/preuve";
import { ChampLien } from "@/components/lien";
import { Liste } from "@/components/liste";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { Champ, Formulaire } from "@/components/ui/formulaire";
import { useGeste } from "@/components/ui/geste";
import type { Equipe, Membre } from "@/contrats/equipes";
import { envoyer } from "@/lib/api";
import { ecrirePlace, HABITUEL } from "@/lib/place";

/** Longueur d'un nom d'équipe, la même que dans l'API. */
const NOM_MAXIMAL = 60;

/** Nom de la liste des personnes dans l'adresse : celle des équipes est sur la même page. */
const PERSONNES = "personnes";

/**
 * Champ du nom d'une équipe.
 *
 * @param props - Propriétés du champ.
 * @param props.nom - Son nom actuel. Absent pour une nouvelle équipe.
 * @returns Le champ.
 */
export function NomDeLEquipe({ nom = "" }: { nom?: string }) {
  return (
    <Champ
      nom="nom"
      libelle="Nom de l'équipe"
      autoComplete="off"
      defaultValue={nom}
      maxLength={NOM_MAXIMAL}
      required
    />
  );
}

/**
 * Fenêtre d'une équipe : ses personnes, de quoi en ajouter et en retirer, et son nom.
 *
 * Chaque geste est enregistré tout de suite. Deux personnes peuvent composer la même équipe en
 * même temps sans défaire ce que l'autre a fait.
 *
 * @param props - Propriétés du composant.
 * @param props.equipe - L'équipe.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
export function FenetreDeLEquipe({ equipe, fermer }: { equipe: Equipe; fermer: () => void }) {
  const avecPreuve = usePreuve();
  const [nom, setNom] = useState(equipe.nom);
  const [fait, setFait] = useState<string>();
  // Changer ce nombre relit la liste, et vide le champ de recherche.
  const [lectures, setLectures] = useState(0);
  const etat = useRef<HTMLParagraphElement>(null);
  const adresse = `/api/equipes/${equipe.id}`;

  /** Retire la fenêtre. La prochaine équipe s'ouvrira sur sa première page. */
  function quitter() {
    ecrirePlace({ page: 1, nombre: HABITUEL }, PERSONNES);
    fermer();
  }

  /**
   * Fait un geste, puis relit les personnes, même après un refus : il vient souvent de ce que
   * quelqu'un d'autre a changé.
   *
   * @param methode - Méthode HTTP.
   * @param chemin - Suite de l'adresse de l'équipe.
   * @param annonce - Ce qui vient d'être fait.
   * @param corps - Ce qui est envoyé.
   */
  async function agir(methode: "PUT" | "DELETE", chemin: string, annonce: string, corps?: object) {
    setFait(undefined);
    try {
      await avecPreuve(() => envoyer(methode, adresse + chemin, corps));
      setFait(annonce);
    } finally {
      setLectures((nombre) => nombre + 1);
    }
  }

  return (
    <Fenetre titre={`Équipe ${nom}`} fermer={quitter}>
      <Formulaire
        bouton="Ajouter"
        envoyer={({ personne = "" }) => agir("PUT", `/membres/${personne}`, "Personne ajoutée.")}
      >
        <ChampLien<Membre>
          // Refait après chaque ajout : il se vide, et ne propose plus cette personne.
          key={lectures}
          nom="personne"
          libelle="Ajouter une personne"
          adresse={`${adresse}/candidats`}
          droit="equipes.gerer"
          titre="Équipes"
          nommer={(membre) => membre.nom || membre.email}
          preciser={(membre) => membre.nom && membre.email}
          required
        />
      </Formulaire>
      <Liste<Membre>
        adresse={`${adresse}/membres`}
        titre={`Personnes de l'équipe ${nom}`}
        vide="Personne pour l'instant."
        unite={["personne", "personnes"]}
        nom={PERSONNES}
        fait={fait}
        lectures={lectures}
        etat={etat}
      >
        {(membre) => (
          <LigneDuMembre
            key={membre.id}
            membre={membre}
            retirer={async () => {
              await agir("DELETE", `/membres/${membre.id}`, "Personne retirée.");
              // Le bouton part avec la ligne : le curseur ne se perd pas.
              etat.current?.focus();
            }}
          />
        )}
      </Liste>
      <Formulaire
        bouton="Renommer"
        envoyer={async ({ nom: nouveau = "" }) => {
          await agir("PUT", "", "Équipe renommée.", { nom: nouveau });
          setNom(nouveau.trim());
        }}
      >
        <NomDeLEquipe nom={equipe.nom} />
      </Formulaire>
      <Button variant="outline" onClick={quitter}>
        Fermer
      </Button>
    </Fenetre>
  );
}

/**
 * Ligne d'une personne dans une équipe.
 *
 * @param props - Propriétés du composant.
 * @param props.membre - La personne.
 * @param props.retirer - La retire de l'équipe. Un refus de l'API s'affiche sur la ligne.
 * @returns La ligne.
 */
function LigneDuMembre({ membre, retirer }: { membre: Membre; retirer: () => Promise<void> }) {
  const { faire, erreur, occupe } = useGeste();
  const nom = membre.nom || membre.email;
  return (
    <li className="flex flex-col gap-2 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="flex min-w-0 flex-1 flex-col wrap-anywhere">
          <span className="font-medium">{nom}</span>
          <span className="text-muted-foreground">
            {[membre.nom && membre.email, !membre.actif && "compte désactivé"]
              .filter(Boolean)
              .join(" · ")}
          </span>
        </span>
        <Button
          variant="outline"
          size="sm"
          aria-label={`Retirer ${nom}`}
          aria-disabled={occupe}
          onClick={() => {
            faire(retirer);
          }}
        >
          Retirer
        </Button>
      </div>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </li>
  );
}
