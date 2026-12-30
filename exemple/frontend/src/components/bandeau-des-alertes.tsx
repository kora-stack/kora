"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import type { MonCompte } from "@/contrats/comptes";
import {
  type AlerteDuServeur,
  alertesMasquees,
  ecouterLesAlertes,
  lesAlertes,
  masquerLesAlertes,
  suivreLesAlertes,
} from "@/lib/alertes";

const AUCUNE: readonly AlerteDuServeur[] = [];
const enHeureLocale = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });

/**
 * Dit ce qui ne va pas sur le serveur, à l'instant où cela commence, et disparaît quand c'est réglé.
 *
 * `Connecte` le place lui-même, pour qui a le droit « alertes.voir » : une page n'a rien à faire.
 * Une alerte masquée revient si elle change, comme quand un second client a rempli sa place.
 *
 * @param props - Propriétés du composant.
 * @param props.compte - La personne connectée.
 * @returns Le bandeau, ou rien si tout va bien.
 */
export function BandeauDesAlertes({ compte }: { compte: MonCompte }) {
  const alertes = useSyncExternalStore(ecouterLesAlertes, lesAlertes, () => AUCUNE);
  const [masquees, setMasquees] = useState(() => alertesMasquees(compte));
  const cadre = useRef<HTMLDivElement>(null);
  useEffect(suivreLesAlertes, []);
  const aLire = alertes.filter(({ cle }) => !masquees.includes(cle));
  const titre = aLire.length > 1 ? "Le serveur a des problèmes" : "Le serveur a un problème";
  return (
    // Vide, il reste là pour le curseur et le lecteur d'écran, mais ne prend aucune place.
    <div
      ref={cadre}
      tabIndex={-1}
      className={aLire.length > 0 ? "outline-none" : "absolute outline-none"}
    >
      {/* Lu par un lecteur d'écran quand il change, donc toujours là. Les chiffres du bandeau bougent
          chaque minute : il n'en dit que les noms. Sans role="status" : un test de l'équipe qui
          cherche celui de sa page en trouverait deux. */}
      <p aria-live="polite" className="sr-only">
        {aLire.length > 0 && `${titre}\u00a0: ${aLire.map(({ nom }) => nom).join(", ")}.`}
      </p>
      {aLire.length > 0 && (
        <Alerte className="flex items-start justify-between gap-3 border-destructive">
          <div className="min-w-0">
            <p className="font-medium text-destructive">{titre}</p>
            <ul className="mt-1 space-y-1">
              {aLire.map(({ cle, nom, constat, depuis }) => (
                <li key={cle} className="wrap-anywhere">
                  {nom}, depuis le{" "}
                  <time dateTime={depuis}>{enHeureLocale.format(new Date(depuis))}</time>.{" "}
                  <span className="text-muted-foreground">{constat}</span>
                </li>
              ))}
            </ul>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              masquerLesAlertes(compte, alertes);
              setMasquees(alertes.map(({ cle }) => cle));
              // Le bouton part : le curseur reste ici, et non au début de la page.
              cadre.current?.focus();
            }}
          >
            Masquer
          </Button>
        </Alerte>
      )}
    </div>
  );
}
