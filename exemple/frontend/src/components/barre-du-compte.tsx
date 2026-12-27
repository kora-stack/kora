"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { usePersonne } from "@/components/connecte";
import { RechercheRapide } from "@/components/recherche-rapide";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { useNombreAValider } from "@/components/validation/nombre";
import { ancreDe } from "@/lib/aide";
import { envoyer, ErreurApi } from "@/lib/api";
import { effacerLesBrouillons } from "@/lib/brouillons";
import type { EntreeDeMenu } from "@/lib/menu";
import {
  AIDE,
  aller,
  CIRCUITS,
  COMPTE,
  CONNEXION,
  DONNEES_PERSONNELLES,
  EQUIPES,
  JOURNAL,
  ROLES,
  UTILISATEURS,
  VALIDATION,
} from "@/lib/navigation";
import { MODULES } from "@/modules/registre";

/** Modules qui suivent un circuit de validation. */
const SUIVIS = MODULES.filter(({ circuit }) => circuit);

/** Pages de gestion de la barre, avec le droit que chacune demande. */
const GESTION: EntreeDeMenu[] = [
  { adresse: UTILISATEURS, titre: "Utilisateurs", droit: "comptes.gerer" },
  { adresse: ROLES, titre: "Rôles", droit: "roles.gerer" },
  { adresse: EQUIPES, titre: "Équipes", droit: "equipes.gerer" },
  { adresse: JOURNAL, titre: "Journal", droit: "journal.lire" },
  {
    adresse: DONNEES_PERSONNELLES,
    titre: "Données personnelles",
    droit: "donnees-personnelles.chercher",
  },
];

/**
 * Donne les pages de la barre : celles des modules, « À valider » si l'un d'eux suit un circuit, puis
 * la gestion.
 *
 * @param peut - Dit si la personne a un droit.
 * @returns Les pages qu'elle peut ouvrir, dans l'ordre.
 */
function lesPages(peut: (droit: string) => boolean): Omit<EntreeDeMenu, "droit">[] {
  return [
    ...MODULES.filter(({ droit }) => peut(droit)),
    ...(SUIVIS.some(({ droit }) => peut(droit))
      ? [{ adresse: VALIDATION, titre: "À valider" }]
      : []),
    ...GESTION.filter(({ droit }) => peut(droit)),
    ...(SUIVIS.some(({ circuit }) => circuit && peut(circuit.regler))
      ? [{ adresse: CIRCUITS, titre: "Circuits" }]
      : []),
  ];
}

/**
 * Pages que la personne peut ouvrir, aide, recherche rapide, lien vers son compte et bouton pour se
 * déconnecter.
 *
 * À placer sous `Connecte`.
 *
 * @returns La barre.
 */
export function BarreDuCompte() {
  const { compte, peut, protectionManquante } = usePersonne();
  // Nul hors de Next, dans un test.
  const ici = (usePathname() as string | null) ?? location.pathname;
  // Sans la protection demandée, ces pages ramèneraient aussitôt à « Mon compte ».
  const permises = protectionManquante ? [] : lesPages(peut);
  const aValider = useNombreAValider(permises.some(({ adresse }) => adresse === VALIDATION));
  const pages = permises.length > 0 ? [{ adresse: "/", titre: "Accueil" }, ...permises] : [];
  const [erreur, setErreur] = useState<string>();

  /** Ferme la session, puis mène à la page de connexion. */
  async function seDeconnecter() {
    // Avant tout : même si le serveur ne répond pas, la personne laisse peut-être sa place.
    effacerLesBrouillons();
    try {
      await envoyer("DELETE", "/api/session");
      aller(CONNEXION);
    } catch (refus) {
      if (!(refus instanceof ErreurApi)) throw refus;
      setErreur(refus.message);
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <Link href={COMPTE} className="min-w-0 wrap-anywhere underline underline-offset-4">
          {compte.nom}
        </Link>
        <div className="flex flex-wrap gap-2">
          {!protectionManquante && (
            // Sur la page d'un module, l'aide s'ouvre à ce qu'elle en dit.
            <Link
              href={ici === AIDE ? AIDE : `${AIDE}#${ancreDe(ici)}`}
              aria-current={ici === AIDE ? "page" : undefined}
              className="self-center px-2 underline underline-offset-4"
            >
              Aide
            </Link>
          )}
          {pages.length > 0 && (
            <RechercheRapide
              pages={[
                ...pages,
                { adresse: COMPTE, titre: "Mon compte" },
                { adresse: AIDE, titre: "Aide" },
              ]}
            />
          )}
          <Button variant="outline" size="sm" onClick={() => void seDeconnecter()}>
            Se déconnecter
          </Button>
        </div>
      </div>
      {pages.length > 0 && (
        <nav aria-label="Pages" className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
          {pages.map(({ adresse, titre }) => (
            <Link
              key={adresse}
              href={adresse}
              aria-current={ici === adresse ? "page" : undefined}
              className="underline-offset-4 not-aria-[current=page]:underline aria-[current=page]:font-semibold"
            >
              {titre}
              {adresse === VALIDATION && aValider > 0 && (
                <strong className="font-semibold"> ({aValider > 99 ? "99+" : aValider})</strong>
              )}
            </Link>
          ))}
        </nav>
      )}
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </div>
  );
}
