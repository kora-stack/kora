"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useId, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { RechercheRapide } from "@/components/recherche-rapide";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { useNombreAValider } from "@/components/validation/nombre";
import { ancreDe } from "@/lib/aide";
import { envoyer, ErreurApi } from "@/lib/api";
import { effacerLesBrouillons } from "@/lib/brouillons";
import { type EntreeDeMenu, ranger } from "@/lib/menu";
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
  TRAVAUX,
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
  { adresse: TRAVAUX, titre: "Travaux", droit: "travaux.suivre" },
];

/** Lien de la barre. */
type Page = Pick<EntreeDeMenu, "adresse" | "titre">;

/**
 * Donne les pages de Kora qui suivent celles des modules : « À valider » si l'un d'eux suit un circuit,
 * puis la gestion.
 *
 * @param peut - Dit si la personne a un droit.
 * @returns Les pages qu'elle peut ouvrir, dans l'ordre.
 */
function lesPagesDeKora(peut: (droit: string) => boolean): Page[] {
  return [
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
 * Liens de la barre, sur une ligne si la place suffit.
 *
 * @param props - Propriétés des liens.
 * @param props.pages - Les pages où ils mènent.
 * @param props.ici - Adresse de la page ouverte.
 * @param props.aValider - Nombre de demandes qui attendent la personne.
 * @returns Les liens.
 */
function Liens({ pages, ici, aValider }: { pages: Page[]; ici: string; aValider: number }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-2">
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
    </div>
  );
}

/**
 * Pages que la personne peut ouvrir, rangées par rubrique, aide, recherche rapide, lien vers son compte et bouton pour se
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
  const modules = protectionManquante ? [] : MODULES.filter(({ droit }) => peut(droit));
  const deKora = protectionManquante ? [] : lesPagesDeKora(peut);
  const aValider = useNombreAValider(deKora.some(({ adresse }) => adresse === VALIDATION));
  const permises = [...modules, ...deKora];
  const accueil = { adresse: "/", titre: "Accueil" };
  const pages = permises.length > 0 ? [accueil, ...permises] : [];
  const rubriques = ranger(modules);
  const seuls = rubriques.find(({ titre }) => !titre)?.pages ?? [];
  const groupes = rubriques.filter(({ titre }) => titre);
  const id = useId();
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
        <nav aria-label="Pages" className="flex flex-col gap-2 text-sm">
          {groupes.length === 0 ? (
            <Liens pages={pages} ici={ici} aValider={aValider} />
          ) : (
            <>
              <Liens pages={[accueil, ...seuls]} ici={ici} aValider={aValider} />
              {/* Une ligne par rubrique, et leurs noms l'un sous l'autre. */}
              <div className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
                {groupes.map(({ titre, pages }, rang) => (
                  <div
                    key={titre}
                    role="group"
                    aria-labelledby={`${id}-${String(rang)}`}
                    className="col-span-2 grid grid-cols-subgrid"
                  >
                    <span
                      id={`${id}-${String(rang)}`}
                      className="max-w-40 wrap-anywhere text-muted-foreground"
                    >
                      {titre}
                    </span>
                    <Liens pages={pages} ici={ici} aValider={aValider} />
                  </div>
                ))}
              </div>
              {deKora.length > 0 && <Liens pages={deKora} ici={ici} aValider={aValider} />}
            </>
          )}
        </nav>
      )}
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
    </div>
  );
}
