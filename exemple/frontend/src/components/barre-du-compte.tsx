"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Attente, type Lien, MenuDuBas } from "@/components/menu-du-bas";
import { RechercheRapide } from "@/components/recherche-rapide";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { useNombreAValider } from "@/components/validation/nombre";
import { ancreDe } from "@/lib/aide";
import { envoyer, ErreurApi } from "@/lib/api";
import { effacerLesBrouillons } from "@/lib/brouillons";
import { useTelephone } from "@/lib/ecran";
import { choisirLesMenus, type EntreeDeMenu, ranger } from "@/lib/menu";
import {
  AIDE,
  aller,
  APPLICATION,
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
  { adresse: APPLICATION, titre: "Application", droit: "installable.regler" },
];

/** Pages de la barre qui dépendent d'un circuit de validation. */
const DE_VALIDATION: Lien[] = [
  { adresse: VALIDATION, titre: "À valider" },
  { adresse: CIRCUITS, titre: "Circuits" },
];

/**
 * Donne les pages de Kora qui suivent celles des modules : « À valider » si l'un d'eux suit un circuit,
 * puis la gestion.
 *
 * @param peut - Dit si la personne a un droit.
 * @param installable - Faux si l'application ne s'installe pas : la page de son icône ne sert à rien.
 * @returns Les pages qu'elle peut ouvrir, dans l'ordre.
 */
function lesPagesDeKora(peut: (droit: string) => boolean, installable: boolean): Lien[] {
  return [
    ...(SUIVIS.some(({ droit }) => peut(droit))
      ? [{ adresse: VALIDATION, titre: "À valider" }]
      : []),
    ...GESTION.filter(
      ({ adresse, droit }) => peut(droit) && (installable || adresse !== APPLICATION),
    ),
    ...(SUIVIS.some(({ circuit }) => circuit && peut(circuit.regler))
      ? [{ adresse: CIRCUITS, titre: "Circuits" }]
      : []),
    // Un projet d'avant a peut-être un module à cette adresse : c'est sa page qui s'ouvre.
  ].filter(({ adresse }) => !MODULES.some((module) => module.adresse === adresse));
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
function Liens({ pages, ici, aValider }: { pages: Lien[]; ici: string; aValider: number }) {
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
          {adresse === VALIDATION && <Attente nombre={aValider} />}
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
  const { compte, peut, protectionManquante, telephone } = usePersonne();
  // Un seul des deux menus à la fois : en bas sur un téléphone, ici sinon.
  const enBas = useTelephone() && telephone.installable;
  // Nul hors de Next, dans un test.
  const ici = (usePathname() as string | null) ?? location.pathname;
  // Sans la protection demandée, ces pages ramèneraient aussitôt à « Mon compte ».
  const modules = protectionManquante ? [] : MODULES.filter(({ droit }) => peut(droit));
  const deKora = protectionManquante ? [] : lesPagesDeKora(peut, telephone.installable);
  const aValider = useNombreAValider(deKora.some(({ adresse }) => adresse === VALIDATION));
  const rubriques = ranger(modules);
  // Dans l'ordre où le menu les montre : un téléphone en met les quatre premières en bas.
  const permises = [...rubriques.flatMap((rubrique) => rubrique.pages), ...deKora];
  const accueil: Lien = { adresse: "/", titre: "Accueil" };
  const pages = permises.length > 0 ? [accueil, ...permises] : [];
  const seuls = rubriques.find(({ titre }) => !titre)?.pages ?? [];
  const groupes = rubriques.filter(({ titre }) => titre);
  const horsDuMenu: Lien[] = [
    { adresse: COMPTE, titre: "Mon compte" },
    { adresse: AIDE, titre: "Aide" },
  ];
  const { bas, plus } = choisirLesMenus(pages, telephone.menus, horsDuMenu);
  /**
   * Garde les pages qui ne tiennent pas en bas.
   *
   * @param lesquelles - Des pages du menu.
   * @returns Celles que « Plus » montre.
   */
  const restantes = (lesquelles: Lien[]) => lesquelles.filter((page) => plus.includes(page));
  const inconnus = telephone.menus.filter(
    (menu) =>
      ![accueil, ...MODULES, ...GESTION, ...DE_VALIDATION, ...horsDuMenu].some(
        ({ adresse }) => adresse === menu,
      ),
  );
  const faute = inconnus.join(" », « ");
  useEffect(() => {
    if (process.env.NODE_ENV !== "development" || !faute) return;
    // « kora dev » l'écrit aussi dans le terminal. Le client, lui, voit la page suivante à la place.
    console.error(
      `MENUS_DU_TELEPHONE, dans backend/app/projet.py : « ${faute} » n'est l'adresse d'aucune page du menu.`,
    );
  }, [faute]);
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
          {pages.length > 0 && <RechercheRapide pages={[...pages, ...horsDuMenu]} />}
          <Button variant="outline" size="sm" onClick={() => void seDeconnecter()}>
            Se déconnecter
          </Button>
        </div>
      </div>
      {pages.length > 0 && enBas && (
        <MenuDuBas
          bas={bas}
          plus={[
            ...ranger(restantes([accueil, ...modules])),
            { titre: "", pages: restantes(deKora) },
          ].filter(({ pages }) => pages.length > 0)}
          ici={ici}
          nombre={(adresse) => (adresse === VALIDATION ? aValider : 0)}
        />
      )}
      {pages.length > 0 && !enBas && (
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
