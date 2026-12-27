"use client";

import { useEffect, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { COMMENT_DEBLOQUER, FenetreDeLaDemande } from "@/components/validation/demande";
import { useLecture } from "@/components/validation/lecture";
import type { Blocages as Lus, DemandeEnAttente } from "@/contrats/validation";
import { montrerMoment } from "@/lib/champs";
import { raconterLeBlocage } from "@/lib/validation";
import { MODULES } from "@/modules/registre";

/** Réglages de {@link Blocages}. */
interface Reglages {
  /** Change après chaque geste de la page : un compte désactivé, un rôle ou un circuit changé. */
  apres?: unknown;
  /** Vrai pour montrer aussi les demandes déjà bloquées, avec de quoi les ouvrir. */
  demandes?: boolean;
}

/**
 * Prévient qu'une étape de validation n'a personne pour décider, en haut de la page où cela se
 * corrige. Ne montre rien si tout va bien, ou si aucun module ne suit un circuit.
 *
 * À placer sous `Connecte`, pour qui règle un circuit ou gère les comptes, les rôles ou les équipes.
 *
 * @param props - Propriétés du composant : voir {@link Reglages}.
 * @returns L'avertissement.
 * @example
 * ```tsx
 * <Blocages apres={lectures} />
 * ```
 */
export function Blocages(props: Reglages) {
  const { secours } = usePersonne();
  // Pendant une panne de la base, l'API ne sait pas qui peut décider.
  if (secours || !MODULES.some(({ circuit }) => circuit)) return null;
  return <Avertissement {...props} />;
}

/**
 * Lit les blocages, et les raconte.
 *
 * @param props - Propriétés du composant.
 * @param props.apres - Voir {@link Reglages}.
 * @param props.demandes - Voir {@link Reglages}.
 * @returns L'avertissement, ou rien.
 */
function Avertissement({ apres, demandes: avecLesDemandes = false }: Reglages) {
  const { lue, panne, relire } = useLecture<Lus>("/api/validation/blocages");
  const [ouverte, setOuverte] = useState<DemandeEnAttente>();
  const [fait, setFait] = useState<string>();
  const vu = useRef(apres);
  useEffect(() => {
    if (vu.current === apres) return;
    vu.current = apres;
    void relire();
  });

  const annonce = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    // La demande débloquée quitte la liste avec son bouton : le curseur va sur l'annonce.
    if (fait) annonce.current?.focus();
  }, [fait]);

  const { etapes, demandes, nombre } = lue ?? { etapes: [], demandes: [], nombre: 0 };
  const enPlus = nombre - demandes.length;
  return (
    <>
      <p
        ref={annonce}
        role="status"
        tabIndex={-1}
        className="text-sm text-muted-foreground empty:hidden"
      >
        {fait}
      </p>
      {/* Toujours là : un lecteur d'écran ne lit que ce qui paraît dans une zone qu'il connaît. */}
      <div aria-live="polite" className="contents">
        {panne && <Alerte>Impossible de dire si une validation est bloquée. {panne}</Alerte>}
        {!panne && (etapes.length > 0 || nombre > 0) && (
          <Alerte className="flex flex-col gap-3 border-destructive">
            {etapes.length > 0 && (
              <div>
                <p className="font-medium">Des demandes de validation resteraient bloquées</p>
                <ul aria-label="Étapes sans personne pour décider" className="list-disc pl-5">
                  {etapes.map((etape, rang) => (
                    <li key={rang} className="wrap-anywhere">
                      {raconterLeBlocage(etape)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {nombre > 0 && (
              <div>
                <p className="font-medium">
                  {nombre === 1
                    ? "1 demande attend, et personne ne peut décider"
                    : `${String(nombre)} demandes attendent, et personne ne peut décider`}
                </p>
                <p>
                  {COMMENT_DEBLOQUER}
                  {!avecLesDemandes && " « Circuits » montre lesquelles."} Changer le circuit ne
                  vaut que pour les prochains envois.
                </p>
              </div>
            )}
            {avecLesDemandes && demandes.length > 0 && (
              <ul aria-label="Demandes bloquées" className="flex flex-col divide-y">
                {demandes.map((demande) => (
                  <li
                    key={demande.id}
                    className="flex flex-wrap items-center justify-between gap-3 py-2"
                  >
                    <span className="flex min-w-0 flex-1 basis-56 flex-col wrap-anywhere">
                      <span className="font-medium">{demande.nom}</span>
                      <span className="text-xs text-muted-foreground">
                        {demande.titre} · étape « {demande.etape} » · envoyée{" "}
                        {montrerMoment(demande.envoyee_le)} par{" "}
                        {demande.envoyee_par ?? "l'application"}
                      </span>
                    </span>
                    <Button
                      variant="outline"
                      size="sm"
                      aria-label={`Examiner ${demande.nom}`}
                      onClick={() => {
                        setFait(undefined);
                        setOuverte(demande);
                      }}
                    >
                      Examiner
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {avecLesDemandes && demandes.length > 0 && enPlus > 0 && (
              <p>Et {enPlus === 1 ? "1 autre" : `${String(enPlus)} autres`}.</p>
            )}
          </Alerte>
        )}
      </div>
      {ouverte && (
        <FenetreDeLaDemande
          id={ouverte.id}
          nom={ouverte.nom}
          bloquee
          fermer={(annonce) => {
            setOuverte(undefined);
            setFait(annonce);
            void relire();
          }}
        />
      )}
    </>
  );
}
