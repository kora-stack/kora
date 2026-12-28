"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { useProche } from "@/components/ui/proche";
import { ErreurApi, lire } from "@/lib/api";
import { montrerEntier } from "@/lib/champs";
import type { EntreeDeMenu } from "@/lib/menu";
import { AJOUTER, type TuileDuModule } from "@/lib/tuile";
import { MODULES, TUILES } from "@/modules/registre";

/** Nombre d'éléments qu'une tuile montre. */
const DERNIERS = 3;

/** Début de la liste d'un module, telle que l'API le rend. */
interface Debut {
  total: number;
  elements: never[];
}

/**
 * Une tuile par module que la personne peut ouvrir : combien d'éléments, les derniers ajoutés, et de
 * quoi en ajouter un.
 *
 * Pour la page d'accueil. À placer sous `Connecte`. Chaque module décrit la sienne dans son fichier
 * tuile.ts. Une tuile ne demande rien à l'API tant qu'elle est loin de l'écran, et sa panne reste
 * chez elle.
 *
 * @param props - Propriétés des tuiles.
 * @param props.seulement - Noms des modules à montrer, dans cet ordre, comme dans l'adresse de leur
 * page : « bons-de-commande ». Absent : tous, par ordre alphabétique.
 * @returns Les tuiles, ou rien si la personne n'ouvre aucun de ces modules.
 * @example
 * ```tsx
 * <Connecte>
 *   <Tuiles seulement={["factures", "clients"]} />
 * </Connecte>
 * ```
 */
export function Tuiles({ seulement }: { seulement?: readonly string[] }) {
  const { peut } = usePersonne();
  const choisis = seulement
    ? seulement.flatMap((nom) => MODULES.filter(({ adresse }) => adresse === `/${nom}/`))
    : MODULES;
  const ouverts = choisis.filter(({ droit }) => peut(droit));
  if (ouverts.length === 0) return null;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {ouverts.map((menu) => (
        <Tuile
          key={menu.adresse}
          menu={menu}
          tuile={TUILES.find(({ adresse }) => adresse === menu.adresse)}
        />
      ))}
    </div>
  );
}

/**
 * Tuile d'un module.
 *
 * @param props - Propriétés de la tuile.
 * @param props.menu - Le module, tel que le menu le montre.
 * @param props.tuile - Ce que la tuile en dit. Absent : un module créé avant les tuiles n'a que son
 * titre et son lien.
 * @returns La tuile.
 */
function Tuile({ menu, tuile }: { menu: EntreeDeMenu; tuile: TuileDuModule<never> | undefined }) {
  const { peut, secours } = usePersonne();
  const titre = useId();
  const cadre = useRef<HTMLElement>(null);
  const proche = useProche(cadre);
  const [lu, setLu] = useState<Debut>();
  // Avec la panne, si la base était arrêtée : dès qu'elle repart, la tuile se relit sans alarme.
  const [panne, setPanne] = useState<{ message: string; secours: boolean }>();
  // Changer ce nombre relance la lecture.
  const [essai, setEssai] = useState(0);
  const api = tuile?.api;

  useEffect(() => {
    if (!proche || !api) return;
    const abandon = new AbortController();
    /** Demande combien d'éléments il y a, et les derniers. */
    async function demander() {
      try {
        const rendu = await lire<Debut>(`${api ?? ""}?nombre=${String(DERNIERS)}`, abandon.signal);
        if (abandon.signal.aborted) return;
        setPanne(undefined);
        setLu(rendu);
      } catch (refus) {
        if (!(refus instanceof ErreurApi)) throw refus;
        if (!abandon.signal.aborted) setPanne({ message: refus.message, secours });
      }
    }
    void demander();
    return () => {
      abandon.abort();
    };
    // « secours » : la tuile revient seule avec la base.
  }, [proche, api, essai, secours]);

  const revient = panne?.secours === true && !secours;

  return (
    <section
      ref={cadre}
      aria-labelledby={titre}
      tabIndex={-1}
      // La hauteur est gardée : les tuiles du dessous ne sautent pas quand celle-ci se remplit.
      className="flex min-h-48 min-w-0 flex-col gap-3 rounded-xl border bg-card p-5 text-sm text-card-foreground outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h2 id={titre} className="text-base font-semibold wrap-anywhere">
          {menu.titre}
        </h2>
        {lu && !panne && lu.total > 0 && (
          <p className="text-muted-foreground">
            {montrerEntier(lu.total)} {lu.total > 1 ? "éléments" : "élément"}
          </p>
        )}
      </div>
      {tuile && (
        <div className="grow">
          {panne && secours && (
            <p className="text-muted-foreground">Indisponible tant que la base est arrêtée.</p>
          )}
          {panne && !secours && !revient && (
            <div className="flex flex-col items-start gap-2">
              <Alerte genre="erreur">{panne.message}</Alerte>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setEssai(essai + 1);
                  // Le bouton disparaît si l'essai réussit : le curseur reste sur la tuile.
                  cadre.current?.focus({ preventScroll: true });
                }}
              >
                Réessayer
              </Button>
            </div>
          )}
          {(revient || (!panne && !lu)) && <p className="text-muted-foreground">Chargement…</p>}
          {!panne && lu?.total === 0 && <p className="text-muted-foreground">{tuile.vide}</p>}
          {!panne && lu && lu.elements.length > 0 && (
            <ul aria-label={`Derniers ajouts : ${menu.titre}`} className="flex flex-col gap-1">
              {/* Une route écrite avant « nombre » rend toute sa page. */}
              {lu.elements.slice(0, DERNIERS).map((element, rang) => (
                <li key={rang} className="truncate">
                  {tuile.nommer(element)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div className="mt-auto flex flex-wrap items-center justify-between gap-3">
        {/* Le titre du module est décrit, et non dans le texte : le menu a déjà un lien de ce nom. */}
        <Link
          href={menu.adresse}
          aria-describedby={titre}
          className="py-1 underline underline-offset-4"
        >
          Tout voir
        </Link>
        {tuile?.ajouter && peut(tuile.ajouter.droit) && (
          <Link
            href={`${menu.adresse}?${AJOUTER}`}
            className="rounded-md border bg-background px-3 py-1.5 font-medium outline-none hover:bg-accent hover:text-accent-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
          >
            {tuile.ajouter.texte}
          </Link>
        )}
      </div>
    </section>
  );
}
