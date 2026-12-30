"use client";

import { useEffect, useState } from "react";

import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Fenetre } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import type { Limite } from "@/contrats/commun";
import type { ModuleDeDroits, RoleDuClient, VersionDuRole } from "@/contrats/roles";
import { ErreurApi, lire } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";
import { nommerLaPortee, porteeDe } from "@/lib/portees";

/** Ce qui se compare d'un rôle. */
type Compare = Pick<VersionDuRole, "nom" | "droits" | "limites">;

/** Nombre de versions que l'API rend au plus. */
const MONTREES = 50;

/**
 * Dit ce qu'une version a changé, ou ce qu'une proposition changerait.
 *
 * @param version - La version.
 * @param avant - Celle d'avant. Absente : c'est la première, ou la plus ancienne montrée.
 * @param nommer - Donne la phrase d'un droit.
 * @returns Une phrase par changement.
 */
export function comparer(
  version: Compare,
  avant: Compare | undefined,
  nommer: (droit: string) => string,
): string[] {
  const portee = ({ limites }: Compare, droit: string) =>
    nommerLaPortee(porteeDe(limites, droit)).toLowerCase();
  const complet = (droit: string) =>
    version.limites.some((limite) => limite.droit === droit)
      ? `${nommer(droit)}, ${portee(version, droit)}`
      : nommer(droit);
  if (!avant) return version.droits.length > 0 ? version.droits.map(complet) : ["Aucun droit"];
  const gardes = version.droits.filter((droit) => avant.droits.includes(droit));
  return [
    ...(version.nom === avant.nom ? [] : [`Nom : ${version.nom}, au lieu de ${avant.nom}`]),
    ...version.droits.filter((d) => !avant.droits.includes(d)).map((d) => `Ajouté : ${complet(d)}`),
    ...avant.droits.filter((d) => !version.droits.includes(d)).map((d) => `Retiré : ${nommer(d)}`),
    ...gardes
      .filter((d) => porteeDe(version.limites, d) !== porteeDe(avant.limites, d))
      .map((d) => `${nommer(d)} : ${portee(version, d)}, au lieu de ${portee(avant, d)}`),
  ];
}

/**
 * Fenêtre des versions d'un rôle, avec de quoi revenir à l'une d'elles.
 *
 * @param props - Propriétés du composant.
 * @param props.role - Le rôle.
 * @param props.modules - Tous les droits de l'application, par module.
 * @param props.revenir - Donne au rôle un ancien nom, d'anciens droits et leurs limites. Il reçoit aussi le
 *   numéro de la dernière version montrée ici. Un refus s'affiche sous le bouton.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
export function Versions({
  role,
  modules,
  revenir,
  fermer,
}: {
  role: RoleDuClient;
  modules: ModuleDeDroits[];
  revenir: (
    voulu: { nom: string; droits: string[]; limites: Limite[] },
    version: number,
  ) => Promise<void>;
  fermer: () => void;
}) {
  const [versions, setVersions] = useState<VersionDuRole[]>();
  const [panne, setPanne] = useState<string>();
  const { faire, erreur, occupe } = useGeste();
  /** Version à laquelle la personne a demandé de revenir : le refus se lit à côté. */
  const [voulue, setVoulue] = useState<number>();
  useEffect(() => {
    const controle = new AbortController();
    lire<VersionDuRole[]>(`/api/roles/${role.cle}/versions`, controle.signal).then(
      setVersions,
      (refus: unknown) => {
        if (controle.signal.aborted) return;
        if (!(refus instanceof ErreurApi)) throw refus;
        setPanne(refus.message);
      },
    );
    return () => {
      controle.abort();
    };
  }, [role.cle]);

  const connus = new Map(modules.flatMap(({ droits }) => droits.map((d) => [d.nom, d.phrase])));
  const reglables = new Set(
    modules.flatMap(({ droits }) => droits.filter((d) => d.portee !== "fixe").map((d) => d.nom)),
  );
  const derniere = versions?.[0];
  const nommer = (droit: string) =>
    connus.get(droit) ?? `${droit} (n'existe plus dans l'application)`;
  // Un droit disparu de l'application ne se donne plus, et un droit qui ne se limite plus vaut
  // pour tous les éléments.
  const possibles = ({ nom, droits, limites }: VersionDuRole) => ({
    nom,
    droits: droits.filter((droit) => connus.has(droit)),
    limites: limites.filter(({ droit }) => reglables.has(droit)),
  });
  const pareille = (une: VersionDuRole, autre: VersionDuRole) =>
    JSON.stringify(possibles(une)) === JSON.stringify(possibles(autre));
  return (
    <Fenetre titre={`Versions du rôle ${role.nom}`} fermer={fermer}>
      {!versions && !panne && <p role="status">Chargement…</p>}
      {panne && <Alerte genre="erreur">{panne}</Alerte>}
      {versions && derniere && (
        <ol aria-label="Versions" className="flex flex-col divide-y text-sm">
          {versions.map((version, rang) => (
            <li key={version.numero} className="flex flex-col gap-2 py-3">
              <p className="font-medium wrap-anywhere">
                Version {version.numero}
                {rang === 0 && ", celle d'aujourd'hui"}
              </p>
              <p className="wrap-anywhere text-muted-foreground">
                {version.le
                  ? `Enregistrée ${montrerMoment(version.le)} par ${version.auteur ?? "l'application"}`
                  : "Déjà là quand les versions ont commencé à être gardées"}
              </p>
              <ul className="list-disc pl-5">
                {comparer(version, versions[rang + 1], nommer).map((changement) => (
                  <li key={changement} className="wrap-anywhere">
                    {changement}
                  </li>
                ))}
              </ul>
              {rang > 0 && pareille(version, derniere) && (
                <p className="text-muted-foreground">Identique à celle d&apos;aujourd&apos;hui.</p>
              )}
              {rang > 0 && !pareille(version, derniere) && (
                <Button
                  variant="outline"
                  size="sm"
                  className="self-start"
                  aria-disabled={occupe}
                  onClick={() => {
                    setVoulue(version.numero);
                    faire(() => revenir(possibles(version), derniere.numero));
                  }}
                >
                  Revenir à la version {version.numero}
                </Button>
              )}
              {erreur && voulue === version.numero && <Alerte genre="erreur">{erreur}</Alerte>}
            </li>
          ))}
        </ol>
      )}
      {versions?.length === MONTREES && (
        <p className="text-sm text-muted-foreground">
          Les {MONTREES} plus récentes. Les autres changements sont dans la page « Journal ».
        </p>
      )}
      <Button variant="outline" onClick={fermer}>
        Fermer
      </Button>
    </Fenetre>
  );
}
